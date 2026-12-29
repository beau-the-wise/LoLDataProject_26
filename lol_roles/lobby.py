"""Lobby rubric: data-driven bans, picks and pivots for your champion pool (built around Senna).

    python -m lol_roles.draft_data          # once, and after each new collect: all 10 picks + bans per game
    python -m lol_roles.lobby               # rubric for --label me, written next to your dashboard
    python -m lol_roles.lobby --tier-patches 2 --label brother

Inputs:  data/silver/draft_picks.parquet, draft_bans.parquet   (draft_data.py; Silver-Diamond NA ladder games)
         data/silver/players/<label>/my_games.parquet          (my_comps --label; your own record, optional)
         lol_roles/lobby_pool.csv                              your pool per role, with target play shares
         lol_roles/tier_overrides.csv                          hand-set tiers on top of the data (optional)
Outputs: data/gold/players/<label>/lobby/tiers.csv, bans.csv, pool.csv, synergy.csv, matchups.csv
         data/gold/players/<label>/<label>_lobby_rubric.html   one file, works offline: open it in champ select

Every number is a win rate in percentage points, and every small sample is shrunk towards a sensible prior
(empirical Bayes: (wins + k * prior) / (games + k)), so a 4-0 record never tops the list:
  base       the champion's win rate in that role on the last --tier-patches patches, shrunk towards its
             whole-window win rate.
  matchup    the champion's win rate when enemy champion E is in the game, minus its overall win rate.
             Prior: E's own overall strength (a strong champion hurts you whatever you play).
  synergy    the same with your lane partner (ADC for a support, support for an ADC).
  comp fit   the champion's win rate when your team has / lacks a frontline, or the enemy has heavy
             engage, dive or poke; prior: the same effect for every champion of that archetype in the role.
  personal   your own record on the champion in that role against the ladder's on the patches you played, older
             games counting less, shrunk hard (k=25): personal_edge.py.
  ban value  how many win-rate points a ban saves you on average: P(E is on the enemy team) x the loss
             when it is. Ranked per pool champion, so Senna support and Senna ADC get their own lists.
  blind risk the average of the three worst bot-lane matchups: what you risk by first-picking it.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import pandas as pd

from .champ_map import current_patch, season_window
from .my_comps import GOLD, SILVER, load_ddragon
from .personal_edge import edge, record, with_expected

HERE = Path(__file__).resolve().parent
POOL_CSV, OVERRIDES_CSV, TEMPLATE = HERE / "lobby_pool.csv", HERE / "tier_overrides.csv", HERE / "lobby_template.html"
ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
PARTNER = {"UTILITY": "BOTTOM", "BOTTOM": "UTILITY"}
TIERS = ["S", "A", "B", "C", "D"]
TIER_CUTS = [0.10, 0.30, 0.70, 0.90]  # percentile cut points of shrunk win rate -> S / A / B / C / D
K_BASE, K_MATCH, K_SYN, K_CTX = 150, 80, 60, 80
MIN_PICK_RATE = 0.005  # tier list: champions picked in at least 0.5% of games in that role
CONTEXTS = {  # name -> (label, side, test on archetype counts excluding the champion itself)
    "no_frontline": ("Your team has no tank", "ally", lambda c: c["Tank"] == 0),
    "frontline":    ("Your team has a tank", "ally", lambda c: c["Tank"] >= 1),
    "enemy_engage": ("Enemy has 2+ tanks (engage)", "enemy", lambda c: c["Tank"] >= 2),
    "enemy_dive":   ("Enemy has 3+ fighters/assassins (dive)", "enemy", lambda c: c["Fighter"] + c["Assassin"] >= 3),
    "enemy_poke":   ("Enemy has 3+ mages/marksmen (poke)", "enemy", lambda c: c["Mage"] + c["Marksman"] >= 3),
}


def shrink(wins, games, prior, k):
    return (wins + k * prior) / (games + k)


def load_picks():
    picks = pd.read_parquet(SILVER / "draft_picks.parquet")
    bans = pd.read_parquet(SILVER / "draft_bans.parquet")
    dd = load_ddragon()
    picks["name"] = picks["champion_id"].map(lambda i: dd.get(i, {}).get("name")).fillna(picks["champion"])
    picks["arch"] = picks["champion_id"].map(lambda i: dd.get(i, {}).get("archetype", "Unknown"))
    bans["name"] = bans["champion_id"].map(lambda i: dd.get(i, {}).get("name"))
    # Keep the main collection window: the newest 9 patches (stray old patches come from my_history games).
    window, _ = season_window(picks, 9, current_patch())   # never mixes seasons
    picks = picks[picks["patch"].isin(window)].copy()
    bans = bans[bans["patch"].isin(window) & bans["name"].notna()].copy()
    picks = picks[picks["position"].isin(ROLES)]
    return picks, bans, window


def add_team_counts(picks: pd.DataFrame) -> pd.DataFrame:
    counts = pd.crosstab([picks["match_id"], picks["team_id"]], picks["arch"])
    for a in ["Tank", "Fighter", "Assassin", "Mage", "Marksman", "Support"]:
        if a not in counts:
            counts[a] = 0
    counts = counts.add_prefix("n_").reset_index()
    return picks.merge(counts, on=["match_id", "team_id"])


def tier_list(picks, bans, recent, overrides) -> pd.DataFrame:
    full = picks.groupby(["position", "name"])["win"].agg(n_full="size", w_full="sum")
    rp = picks[picks["patch"].isin(recent)]
    games = rp["match_id"].nunique()
    rec = rp.groupby(["position", "name"])["win"].agg(games="size", wins="sum")
    t = rec.join(full).reset_index()
    t["pick_rate"] = t["games"] / games
    banned = bans[bans["patch"].isin(recent)].drop_duplicates(["match_id", "name"]).groupby("name").size() / games
    t["ban_rate"] = t["name"].map(banned).fillna(0)
    t["win_rate"] = t["wins"] / t["games"]
    prior = shrink(t["w_full"], t["n_full"], 0.5, K_BASE)
    t["wr_adj"] = shrink(t["wins"], t["games"], prior, K_BASE)
    t = t[t["pick_rate"] >= MIN_PICK_RATE].copy()
    t["pct"] = t.groupby("position")["wr_adj"].rank(pct=True, ascending=False)
    t["data_tier"] = pd.cut(t["pct"], [0, *TIER_CUTS, 1.0001], labels=TIERS).astype(str)
    ov = {(r.role, r.champion.lower()): r.tier for r in overrides.itertuples()}
    t["override"] = [ov.get((p, n.lower()), "") for p, n in zip(t["position"], t["name"])]
    t["tier"] = t["override"].where(t["override"] != "", t["data_tier"])
    t = t.drop(columns=["n_full", "w_full", "pct"]).sort_values(["position", "wr_adj"], ascending=[True, False])
    return t.round({"pick_rate": 4, "ban_rate": 4, "win_rate": 4, "wr_adj": 4})


def champ_tables(picks, bans, role, champ, recent):
    """All per-champion numbers for one pool champion in one role."""
    me = picks[(picks["name"] == champ) & (picks["position"] == role)]
    n, w = len(me), int(me["win"].sum())
    wr_full = shrink(w, n, 0.5, K_BASE)
    rec = me[me["patch"].isin(recent)]
    base = shrink(rec["win"].sum(), len(rec), wr_full, K_BASE)
    games = picks["match_id"].nunique()

    # Overall strength of every champion (any role) and in the partner role, for priors.
    overall = picks.groupby("name")["win"].agg(["size", "sum"])
    overall_wr = shrink(overall["sum"], overall["size"], 0.5, K_BASE)
    banned_games = bans.drop_duplicates(["match_id", "name"]).groupby("name").size()
    in_game = overall["size"] / (games - banned_games.reindex(overall.index).fillna(0))
    main_pos = picks.groupby("name")["position"].agg(lambda s: s.value_counts().index[0])

    others = picks[picks["match_id"].isin(me["match_id"])].merge(
        me[["match_id", "team_id", "win"]].rename(columns={"team_id": "my_team", "win": "my_win"}), on="match_id")
    enemies = others[others["team_id"] != others["my_team"]]
    allies = others[(others["team_id"] == others["my_team"]) & (others["name"] != champ)]

    m = enemies.groupby("name")["my_win"].agg(games="size", wins="sum").reset_index()
    m["prior"] = wr_full + (0.5 - m["name"].map(overall_wr))
    m["delta"] = shrink(m["wins"], m["games"], m["prior"], K_MATCH) - wr_full
    m["raw_wr"] = m["wins"] / m["games"]
    m["in_game"] = m["name"].map(in_game).clip(upper=1)
    m["main_pos"] = m["name"].map(main_pos)
    # A ban removes E from the enemy side; P(E on the enemy team) ~ half its in-game rate.
    m["ban_value"] = 0.5 * m["in_game"] * (-m["delta"]).clip(lower=0)
    m = m.sort_values("ban_value", ascending=False)

    syn = pd.DataFrame()
    if role in PARTNER:
        pr = PARTNER[role]
        partner_wr = picks[picks["position"] == pr].groupby("name")["win"].agg(["size", "sum"])
        partner_wr = shrink(partner_wr["sum"], partner_wr["size"], 0.5, K_BASE)
        a = allies[allies["position"] == pr]
        syn = a.groupby("name")["my_win"].agg(games="size", wins="sum").reset_index()
        syn["prior"] = wr_full + (syn["name"].map(partner_wr).fillna(0.5) - 0.5)
        syn["delta"] = shrink(syn["wins"], syn["games"], syn["prior"], K_SYN) - wr_full
        syn = syn.sort_values("delta", ascending=False)

    bot_threats = m[m["main_pos"].isin(["BOTTOM", "UTILITY"]) & (m["in_game"] >= 0.02)]
    blind_risk = float(bot_threats["delta"].nsmallest(3).mean()) if len(bot_threats) else 0.0
    return dict(games=n, wins=w, wr_full=wr_full, base=base, recent_games=len(rec),
                matchups=m, synergy=syn, blind_risk=blind_risk)


def context_deltas(picks, role, pool_champs):
    """Comp-fit effects: champion WR in a team context minus its overall WR, shrunk to its archetype."""
    r = picks[picks["position"] == role].copy()
    enemy = picks.drop_duplicates(["match_id", "team_id"])[["match_id", "team_id"] + [c for c in picks if c.startswith("n_")]]
    enemy = enemy.rename(columns={c: "e" + c for c in enemy if c.startswith("n_")}).rename(columns={"team_id": "enemy_team"})
    r = r.merge(enemy, on="match_id")
    r = r[r["enemy_team"] != r["team_id"]]
    ally_counts = {a: r[f"n_{a}"] - (r["arch"] == a) for a in ["Tank", "Fighter", "Assassin", "Mage", "Marksman", "Support"]}
    enemy_counts = {a: r[f"en_{a}"] for a in ally_counts}
    out = {}
    arch_overall = r.groupby("arch")["win"].mean()
    champ_overall = r.groupby("name")["win"].agg(["size", "sum"])
    for key, (_label, side, test) in CONTEXTS.items():
        mask = test(ally_counts if side == "ally" else enemy_counts)
        sub = r[mask]
        arch_delta = sub.groupby("arch")["win"].mean() - arch_overall
        for champ in pool_champs:
            cs = sub[sub["name"] == champ]
            if champ not in champ_overall.index:
                continue
            arch = r.loc[r["name"] == champ, "arch"].iloc[0]
            wr_c = shrink(champ_overall.loc[champ, "sum"], champ_overall.loc[champ, "size"], 0.5, K_BASE)
            prior = wr_c + arch_delta.get(arch, 0.0)
            out.setdefault(champ, {})[key] = round(float(shrink(cs["win"].sum(), len(cs), prior, K_CTX) - wr_c), 4)
    return out


def personal(label: str | None):
    path = SILVER / "players" / label / "my_games.parquet" if label else SILVER / "my_games.parquet"
    if not path.exists():
        print(f"(no personal games at {path}; personal and variety terms are left out)")
        return pd.DataFrame(columns=["game_date", "position", "champion", "win", "expected", "weight"])
    return with_expected(pd.read_parquet(path))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me", help="player label from my_history/my_comps (default: me)")
    ap.add_argument("--tier-patches", type=int, default=3, help="newest patches used for tiers and base WR")
    ap.add_argument("--recent-games", type=int, default=40, help="your last N games per role for play shares")
    ap.add_argument("--spotlight", default="Senna", help="champion the page is built around")
    args = ap.parse_args()

    pool = pd.read_csv(POOL_CSV, comment="#")
    overrides = pd.read_csv(OVERRIDES_CSV, comment="#") if OVERRIDES_CSV.exists() else pd.DataFrame(
        columns=["role", "champion", "tier"])
    picks, bans, window = load_picks()
    picks = add_team_counts(picks)
    recent = window[-args.tier_patches:]
    names = set(picks["name"])
    unknown = sorted(set(pool["champion"]) - names)
    if unknown:
        raise SystemExit(f"{POOL_CSV.name}: not found in the match data: {unknown} (use client display names)")
    print(f"{picks.match_id.nunique():,} games, patches {window[0]}-{window[-1]}; tiers from {', '.join(recent)}")

    tiers = tier_list(picks, bans, recent, overrides)
    mine = personal(args.label)
    out_dir = GOLD / "players" / args.label / "lobby" if args.label else GOLD / "lobby"
    out_dir.mkdir(parents=True, exist_ok=True)

    data = {"built": date.today().isoformat(), "patches": window, "recent": recent,
            "games": int(picks.match_id.nunique()), "spotlight": args.spotlight,
            "champions": sorted(names), "contexts": {k: v[0] for k, v in CONTEXTS.items()},
            "tiers": {}, "pool": {}, "main_pos": {}}
    data["main_pos"] = picks.groupby("name")["position"].agg(lambda s: s.value_counts().index[0]).to_dict()
    data["archetype"] = picks.drop_duplicates("name").set_index("name")["arch"].to_dict()
    for role in ["BOTTOM", "UTILITY"]:
        data["tiers"][role] = tiers[tiers.position == role][
            ["name", "tier", "data_tier", "override", "games", "win_rate", "wr_adj", "pick_rate", "ban_rate"]
        ].to_dict("records")

    rows, ban_rows, syn_rows, match_rows = [], [], [], []
    for role, grp in pool.groupby("role"):
        ctx = context_deltas(picks, role, list(grp["champion"]))
        mrole = mine[mine["position"] == role].sort_values("game_date")
        last = mrole.tail(args.recent_games)
        role_tiers = tiers[tiers.position == role].set_index("name")
        entries = []
        for r in grp.itertuples():
            c = champ_tables(picks, bans, role, r.champion, recent)
            my = mrole[mrole["champion"] == r.champion]
            my_n, my_w = len(my), int(my["win"].sum())
            my_delta = edge(*record(my)) if my_n else 0.0
            share = float((last["champion"] == r.champion).mean()) if len(last) else 0.0
            tier = role_tiers["tier"].get(r.champion, "-")
            data_tier = role_tiers["data_tier"].get(r.champion, "-")
            m, s = c["matchups"], c["synergy"]
            entries.append({
                "champion": r.champion, "style": r.style, "target_share": float(r.target_share),
                "recent_share": round(share, 3), "tier": tier, "data_tier": data_tier,
                "games": c["games"], "recent_games": c["recent_games"], "base": round(c["base"], 4),
                "my_games": my_n, "my_wins": my_w, "my_delta": round(my_delta, 4),
                "blind_risk": round(c["blind_risk"], 4), "context": ctx.get(r.champion, {}),
                "matchup": {k: round(v, 4) for k, v in zip(m["name"], m["delta"]) if abs(v) >= 0.002},
                "synergy": {k: round(v, 4) for k, v in zip(s["name"], s["delta"]) if abs(v) >= 0.002} if len(s) else {},
                "bans": m.head(15)[["name", "games", "raw_wr", "delta", "in_game", "ban_value", "main_pos"]]
                .round(4).to_dict("records"),
            })
            rows.append({"role": role, **{k: v for k, v in entries[-1].items()
                                          if k not in ("context", "matchup", "synergy", "bans")}})
            ban_rows += [{"role": role, "pool_champion": r.champion, **b} for b in entries[-1]["bans"]]
            syn_rows += [{"role": role, "pool_champion": r.champion, **x}
                         for x in s.round(4).to_dict("records")] if len(s) else []
            match_rows += [{"role": role, "pool_champion": r.champion, **x}
                           for x in m.drop(columns=["prior"]).round(4).to_dict("records")]
        data["pool"][role] = entries

    tiers.to_csv(out_dir / "tiers.csv", index=False)
    pd.DataFrame(rows).to_csv(out_dir / "pool.csv", index=False)
    pd.DataFrame(ban_rows).to_csv(out_dir / "bans.csv", index=False)
    pd.DataFrame(syn_rows).to_csv(out_dir / "synergy.csv", index=False)
    pd.DataFrame(match_rows).to_csv(out_dir / "matchups.csv", index=False)

    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data, separators=(",", ":")))
    page = out_dir.parent / f"{args.label or 'my'}_lobby_rubric.html"
    page.write_text(html, encoding="utf-8")

    for role, label in [("UTILITY", "Support"), ("BOTTOM", "ADC")]:
        e = next((x for x in data["pool"].get(role, []) if x["champion"] == args.spotlight), None)
        if not e:
            continue
        print(f"\n{args.spotlight} {label}: base {e['base']:.1%} ({e['games']} games, tier {e['tier']}), "
              f"blind risk {e['blind_risk'] * 100:+.1f} pts, you {e['my_wins']}/{e['my_games']}")
        print("  bans (pts saved/game):", ", ".join(f"{b['name']} {b['ban_value'] * 100:.2f}" for b in e["bans"][:6]))
    print(f"\n-> {page}\n-> {out_dir}\\*.csv")


if __name__ == "__main__":
    main()
