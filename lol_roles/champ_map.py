"""Champion map: every champion in every role on one chart per patch, SkillCapped's tier list as the source of truth.

    python -m lol_roles.champ_map                       # map for --label me
    python -m lol_roles.champ_map --label brother --patches 3

Inputs:  lol_roles/skillcapped_tiers.csv            SkillCapped tiers for the newest patch listed (source of truth)
         data/silver/draft_picks.parquet            all 10 picks of every crawled game (draft_data.py)
         data/silver/players/<label>/my_games.parquet   your own record (my_comps --label), optional
         lol_roles/lobby_pool.csv                   your planned pool (bot/support), optional
Outputs: data/gold/players/<label>/champ_map/champions.csv, situations.csv
         data/gold/players/<label>/<label>_champ_map.html   one file, works offline

Each champion in a role gets:
  tier        SkillCapped's tier when they list it, otherwise a data tier from the crawl (marked "data").
  strength    the champion's win rate in that role on the newest --patches patches, shrunk towards 50%.
  blind       blind-pick safety: 1 - the share of its games in lane matchups it wins under 45% of the time
              (each matchup shrunk towards the champion's own win rate). High = safe to pick first.
  situations  win-rate change when the game looks a certain way (enemy has 3+ melee, your team has no tank,
              enemy is AP-heavy, ...), shrunk hard towards 0 so only real effects survive.
  you         your games and wins with it in that role, your edge over the ladder on the patches you played, older games
              counting less (personal_edge.py), and whether it is in your pool.
Also in live.json: the team-mix model (team_mix) that live_lobby uses for AP/AD balance and frontline.
Patch numbers: Riot's API reports 16.x for the 2026 patches the client calls 26.x; the map shows the client's.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .my_comps import BRONZE, GOLD, SILVER, load_ddragon
from .pool_art import Art

HERE = Path(__file__).resolve().parent
SC_CSV, POOL_CSV, TEMPLATE = HERE / "skillcapped_tiers.csv", HERE / "lobby_pool.csv", HERE / "champ_map_template.html"
ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
TIERS = ["OP", "S", "A", "B", "C", "D"]
# Points between one tier and the next, in every tool that scores a champion for you. A judgement call (3 until
# 2026-12-28): on the ladder a step was worth 0.4 to 1.5 win-rate points (weight_test).
TIER_STEP = 1.5
DATA_CUTS = [(0.10, "S"), (0.35, "A"), (0.70, "B"), (0.90, "C")]  # strength percentile -> tier; OP is SkillCapped's only
K_BASE, K_BLIND, K_MU, K_SYN, K_SIT = 150, 20, 100, 150, 120
SEASON_MIN_GAMES = 3000    # crawl games in a new season before the map drops the old season's patches
SEASON_FULL_GAMES = 10000  # ... and before tiers count in full again (tier_trust = 1)
MIN_TRUST = 0.25           # what tiers count for on day one of a season
MIN_GAMES = 40          # champion needs this many games in a role in the window (or a SkillCapped tier)
TIER_MIN_GAMES = 300    # below this a data tier is capped at B (C if it is losing): small samples can't top the map
BAD_MU = 0.45           # a lane matchup counts as bad below this shrunk win rate
MY_POOL_MIN = 10        # games in a role that put a champion in your pool (or 5+ with a winning record,
MY_POOL_WINNING = 5     # or a row in lobby_pool.csv)
# Damage profile fixes where Data Dragon's attack/magic ratings mislead.
DMG_FIX = {"Kayle": "Mixed", "Kai'Sa": "Mixed", "Corki": "Mixed", "Varus": "Mixed", "Shaco": "Mixed", "Jax": "Mixed",
           "Smolder": "AD", "Bel'Veth": "AD", "Kindred": "AD", "Ezreal": "AD", "Twisted Fate": "AP", "Teemo": "AP",
           "Gwen": "AP", "Mordekaiser": "AP", "Sylas": "AP", "Ekko": "AP", "Diana": "AP", "Akali": "AP",
           "Katarina": "AP", "Fizz": "AP", "Kennen": "AP", "Rumble": "AP", "Singed": "AP", "Lillia": "AP",
           "Elise": "AP", "Nidalee": "AP", "Evelynn": "AP", "Amumu": "AP", "Zac": "AP", "Maokai": "AP",
           "Sejuani": "AP", "Gragas": "AP", "Galio": "AP", "Ornn": "AP", "Malphite": "AP", "Cho'Gath": "AP",
           "Sion": "AD", "Volibear": "Mixed", "Udyr": "Mixed", "Yunara": "AD", "Ambessa": "AD", "Mel": "AP",
           "Aurora": "AP", "Zaahen": "AD", "Fiddlesticks": "AP", "Akshan": "AD", "Dr. Mundo": "AD", "Vex": "AP", "Hwei": "AP"}


def client_patch(p: str) -> str:
    a, b = p.split(".")[:2]
    return f"{int(a) + 10}.{int(b)}" if int(a) < 20 else f"{int(a)}.{int(b)}"


def patch_key(p: str) -> tuple[int, int]:
    a, b = p.split(".")[:2]
    return int(a), int(b)


def season(p: str) -> int:
    return patch_key(client_patch(p))[0]


def current_patch() -> str:
    """The live patch, from the newest cached Data Dragon version."""
    return max((d.name for d in (BRONZE / "ddragon").iterdir() if (d / "champion.json").exists()), key=patch_key)


def season_window(picks: pd.DataFrame, n_patches: int, current: str) -> tuple[list[str], float]:
    """(crawl patches to use, tier_trust). Seasons aren't mixed: the window stays on the old season until the new one
    has SEASON_MIN_GAMES, then holds only new-season patches. tier_trust grows with new-season games."""
    patches = sorted(picks["patch"].unique(), key=patch_key)
    new = [p for p in patches if season(p) == season(current)]
    n = picks.loc[picks["patch"].isin(new), "match_id"].nunique()
    trust = min(1.0, max(MIN_TRUST, n / SEASON_FULL_GAMES))
    old = [p for p in patches if season(p) < season(current)]
    return (new if n >= SEASON_MIN_GAMES or not old else old)[-n_patches:], round(trust, 3)


def shrink(w, n, prior, k):
    return (w + k * prior) / (n + k)


def champ_info() -> dict[str, dict]:
    """name -> {archetype, tags, dmg, ranged}, from the cached Data Dragon file."""
    path = sorted((BRONZE / "ddragon").glob("*/champion.json"))[-1]
    raw = json.loads(path.read_text(encoding="utf-8"))["data"]
    arch = {v["name"]: v["archetype"] for v in load_ddragon().values()}
    out = {}
    for c in raw.values():
        a, m = c["info"]["attack"], c["info"]["magic"]
        dmg = DMG_FIX.get(c["name"]) or ("AP" if m >= a + 3 else "AD" if a >= m + 3 else "Mixed")
        out[c["name"]] = {"archetype": arch.get(c["name"], c["tags"][0]), "tags": c["tags"], "dmg": dmg,
                          "ranged": c["stats"]["attackrange"] >= 300,
                          # tank = primary class Tank (Ornn, Leona), not every bruiser Riot also tags Tank
                          "tank": arch.get(c["name"], c["tags"][0]) == "Tank" or c["tags"][0] == "Tank"}
    return out


def load_sc() -> tuple[str | None, dict]:
    if not SC_CSV.exists():
        return None, {}
    sc = pd.read_csv(SC_CSV, comment="#", dtype=str).dropna(subset=["patch", "role", "champion", "tier"])
    if sc.empty:
        return None, {}
    bad = set(sc["tier"]) - set(TIERS)
    if bad:
        raise SystemExit(f"{SC_CSV.name}: unknown tier(s) {bad}; use one of {TIERS}")
    newest = max(sc["patch"], key=patch_key)
    sc = sc[sc["patch"] == newest]
    return newest, {(r.role, r.champion): r.tier for r in sc.itertuples()}


def team_features(picks: pd.DataFrame, info: dict) -> pd.DataFrame:
    """Per (match, team): counts of melee, tanks, AP and AD champions, plus archetype counts."""
    f = picks[["match_id", "team_id", "name"]].copy()
    f["melee"] = f["name"].map(lambda n: not info.get(n, {}).get("ranged", True)).astype(int)
    f["tank"] = f["name"].map(lambda n: info.get(n, {}).get("tank", False)).astype(int)
    f["ap"] = f["name"].map(lambda n: info.get(n, {}).get("dmg") == "AP").astype(int)
    f["ad"] = f["name"].map(lambda n: info.get(n, {}).get("dmg") == "AD").astype(int)
    for a in ["Fighter", "Assassin", "Mage", "Marksman"]:
        f[a] = f["name"].map(lambda n, a=a: info.get(n, {}).get("archetype") == a).astype(int)
    return f.groupby(["match_id", "team_id"])[["melee", "tank", "ap", "ad", "Fighter", "Assassin", "Mage",
                                                 "Marksman"]].sum().reset_index()


def is_front(d: dict) -> bool:
    """Frontline: a tank or a fighter (bruiser). Measured, a bruiser fronts as well as a tank does."""
    return bool(d.get("tank")) or d.get("archetype") in ("Tank", "Fighter")


# Team-mix terms: what a finished team's damage mix and frontline do to its win rate, fitted jointly on the
# crawl. Research 2026-12-20 (patches 26.21-26.23, 18,189 games): no AP at all -6 pts, one AP -1.5, 4+ AD -4.3
# (with or without a tank), 0-1 frontline -2.0; "AP-heavy" (3-4 AP), no tank given a frontline, and stealth
# stacking on either team (2+ of Evelynn, Twitch, Shaco, Rengar, ...) measured about 0, so they are not terms.
MIX_TERMS = {"ap0": lambda ap, ad, fr: ap == 0, "ap1": lambda ap, ad, fr: ap == 1,
             "ad4": lambda ap, ad, fr: ad >= 4, "front01": lambda ap, ad, fr: fr <= 1,
             "front0": lambda ap, ad, fr: fr == 0}
# front0 sits on top of front01 (checked 2026-12-21, 16.21-16.23, 36,383 teams): 0 frontline -3.6 pts, 1 frontline
# -1.9, so the first frontliner is worth about +1.7 but only 2% of teams have none (interval +-3.7). With one term
# for 0-1, a lone frontline pick was worth exactly 0 by construction; nested, the data decides (shrunk while noisy).


def team_mix(picks: pd.DataFrame, info: dict) -> dict:
    """Fit the team-mix terms (logistic, joint) and each role's usual damage type and frontline share."""
    g = lambda n, k: info.get(n, {}).get(k)
    p = picks[["match_id", "team_id", "position", "name", "win"]].copy()
    p["dmg"] = p["name"].map(lambda n: g(n, "dmg") or "Mixed")
    p["front"] = p["name"].map(lambda n: is_front(info.get(n, {}))).astype(int)
    t = p.groupby(["match_id", "team_id"]).agg(win=("win", "first"), n=("name", "size"), front=("front", "sum"),
                                               ap=("dmg", lambda s: int((s == "AP").sum())),
                                               ad=("dmg", lambda s: int((s == "AD").sum())))
    t = t[t["n"] == 5]
    X = np.column_stack([np.ones(len(t))] + [[f(a, d, fr) for a, d, fr in zip(t["ap"], t["ad"], t["front"])]
                                             for f in MIX_TERMS.values()]).astype(float)
    y, w = t["win"].to_numpy(float), np.zeros(X.shape[1])
    for _ in range(30):   # Newton steps
        pr = 1 / (1 + np.exp(-X @ w))
        H = X.T @ (X * (pr * (1 - pr))[:, None])
        w += np.linalg.solve(H + 1e-6 * np.eye(len(w)), X.T @ (y - pr))
    se = np.sqrt(np.diag(np.linalg.inv(H)))
    # win-rate points (logit slope near 50% is 1/4); a term whose interval crosses 0 is shrunk by half
    pts = {k: round(float(c * 25 * (1 if abs(c) > 1.96 * s else 0.5)), 2)
           for k, c, s in zip(MIX_TERMS, w[1:], se[1:])}
    prior = {}
    for role, r in p.groupby("position"):
        cells = r.groupby(["dmg", "front"]).size() / len(r)
        prior[role] = [[d, int(f), round(float(v), 4)] for (d, f), v in cells.items()]
    print("team mix (win pts):", pts, f"from {len(t):,} teams")
    return {"pts": pts, "role_prior": prior, "teams": int(len(t))}


# name -> (label, side, test on that team's counts; for "ally" the champion itself is removed first)
SITUATIONS = {
    "vs_melee":   ("Enemy has 3+ melee", "enemy", lambda t: t["melee"] >= 3),
    "vs_ranged":  ("Enemy has 3+ ranged", "enemy", lambda t: t["melee"] <= 2),
    "vs_ap":      ("Enemy is AP-heavy (3+ AP)", "enemy", lambda t: t["ap"] >= 3),
    "vs_ad":      ("Enemy is AD-heavy (4+ AD)", "enemy", lambda t: t["ad"] >= 4),
    "vs_engage":  ("Enemy has 2+ tanks", "enemy", lambda t: t["tank"] >= 2),
    "vs_dive":    ("Enemy has 3+ fighters/assassins", "enemy", lambda t: t["Fighter"] + t["Assassin"] >= 3),
    "vs_poke":    ("Enemy has 3+ mages/marksmen", "enemy", lambda t: t["Mage"] + t["Marksman"] >= 3),
    "no_tank":    ("Your team has no other tank", "ally", lambda t: t["tank"] == 0),
    "ally_ad":    ("Rest of your team is AD-heavy", "ally", lambda t: t["ad"] >= 3),
    "ally_ap":    ("Rest of your team is AP-heavy", "ally", lambda t: t["ap"] >= 3),
}


def build(label: str, n_patches: int) -> dict:
    info = champ_info()
    dd = load_ddragon()
    picks = pd.read_parquet(SILVER / "draft_picks.parquet")
    picks = picks[picks["queue"].eq(420) & picks["position"].isin(ROLES)].copy()
    picks["name"] = picks["champion_id"].map(lambda i: dd.get(i, {}).get("name")).fillna(picks["champion"])
    current = current_patch()
    patches, trust = season_window(picks, n_patches, current)
    picks = picks[picks["patch"].isin(patches)].copy()
    picks["win"] = picks["win"].astype(int)
    print(f"crawl window {client_patch(patches[0])}-{client_patch(patches[-1])}: "
          f"{picks.match_id.nunique():,} games")
    if trust < 1:
        print(f"early season {season(current)}: tiers count {trust:.0%} until the crawl has {SEASON_FULL_GAMES:,} games")

    teams = team_features(picks, info)
    g = picks.merge(teams, on=["match_id", "team_id"])
    g = g.merge(teams, on="match_id", suffixes=("", "_e"))
    g = g[g["team_id"] != g["team_id_e"]].copy()
    # the champion's own contribution is removed from its team's counts ("rest of your team")
    me_info = g["name"].map(lambda n: info.get(n, {}))
    g["melee"] -= me_info.map(lambda d: int(not d.get("ranged", True)))
    g["tank"] -= me_info.map(lambda d: int(d.get("tank", False)))
    g["ap"] -= me_info.map(lambda d: int(d.get("dmg") == "AP"))
    g["ad"] -= me_info.map(lambda d: int(d.get("dmg") == "AD"))
    for key, (_, side, test) in SITUATIONS.items():
        cols = {c: g[c + ("_e" if side == "enemy" else "")] for c in
                ["melee", "tank", "ap", "ad", "Fighter", "Assassin", "Mage", "Marksman"]}
        g[key] = test(cols).astype(int)

    sc_patch, sc = load_sc()
    if sc_patch and season(sc_patch) < season(patches[-1]):
        print(f"SkillCapped tiers for {sc_patch} are from last season: not used.")
        sc_patch, sc = None, {}

    mine = pd.DataFrame()
    my_path = SILVER / "players" / label / "my_games.parquet"
    if my_path.exists():
        mine = pd.read_parquet(my_path)
        from .personal_edge import edge, record, with_expected   # here, not at the top: personal_edge builds on this module
        mine = with_expected(mine, now=current)
        mine["win"] = mine["win"].astype(int)
    planned = set()
    if POOL_CSV.exists():
        lp = pd.read_csv(POOL_CSV, comment="#")
        planned = set(zip(lp["role"], lp["champion"]))

    lane = picks[["match_id", "team_id", "position", "name", "win"]]
    mu_all = lane.merge(lane, on=["match_id", "position"], suffixes=("", "_o"))
    mu_all = mu_all[mu_all["team_id"] != mu_all["team_id_o"]]

    rows, sit_rows = [], []
    for role in ROLES:
        r = g[g["position"] == role]
        n_role = r["match_id"].nunique()
        mu_role = mu_all[mu_all["position"] == role]
        for name, c in r.groupby("name"):
            n, w = len(c), c["win"].sum()
            tier_sc = sc.get((role, name))
            if n < MIN_GAMES and not tier_sc:
                continue
            wr = shrink(w, n, 0.5, K_BASE)
            mm = mu_role[mu_role["name"] == name].groupby("name_o")["win"].agg(["size", "sum"])
            mm["wr"] = shrink(mm["sum"], mm["size"], wr, K_BLIND)
            tot = mm["size"].sum()
            blind = 1 - (mm.loc[mm["wr"] < BAD_MU, "size"].sum() / tot) if tot else 0.85
            spread = float(np.sqrt(np.average((mm["wr"] - wr) ** 2, weights=mm["size"]))) if tot else 0.0
            sig = mm[mm["size"] >= 6]
            worst = [[o, round(x.wr * 100), int(x["size"])] for o, x in sig[sig["wr"] < wr].nsmallest(3, "wr").iterrows()]
            best = [[o, round(x.wr * 100), int(x["size"])] for o, x in sig[sig["wr"] > wr].nlargest(3, "wr").iterrows()]
            sits = {}
            for key in SITUATIONS:
                s = c[c[key] == 1]
                if len(s) < 10:
                    continue
                d = shrink(s["win"].sum(), len(s), wr, K_SIT) - wr
                sits[key] = round(d * 100, 1)
                sit_rows.append({"role": role, "champion": name, "situation": key, "games": len(s),
                                 "delta_pts": round(d * 100, 2)})
            my = mine[(mine["position"] == role) & (mine["champion"] == name)] if len(mine) else mine
            my_n, my_w = (len(my), int(my["win"].sum())) if len(my) else (0, 0)
            my_rec = record(my) if len(my) else (0.0, 0.0, 0.0)
            ci = info.get(name, {"archetype": "?", "tags": [], "dmg": "Mixed", "ranged": True})
            rows.append({"role": role, "champion": name, "games": n, "pick_rate": round(n / max(n_role, 1), 4),
                         "wr_raw": round(w / n, 4), "strength": round(wr, 4), "blind": round(blind, 3),
                         "spread": round(spread, 4), "sc_tier": tier_sc or "", "dmg": ci["dmg"],
                         "ranged": ci["ranged"], "archetype": ci["archetype"], "tags": "/".join(ci["tags"]),
                         "tank": bool(ci.get("tank")), "my_games": my_n, "my_wins": my_w,
                         "my_edge": round(edge(*my_rec) * 100, 3), "my_relevant": round(my_rec[1], 1),
                         "in_pool": bool(my_n >= MY_POOL_MIN or (my_n >= MY_POOL_WINNING and my_w * 2 >= my_n)
                                         or (role, name) in planned),
                         "worst": worst, "best": best, "sits": sits})
    df = pd.DataFrame(rows)

    # data tier by strength percentile within the role; SkillCapped's tier wins when listed
    def data_tier(s):
        pct = s.rank(ascending=False, pct=True)
        return pct.map(lambda p: next((t for cut, t in DATA_CUTS if p <= cut), "D"))
    big = df["games"] >= TIER_MIN_GAMES
    df["data_tier"] = np.where(df["strength"] < 0.49, "C", "B")
    df.loc[big, "data_tier"] = df[big].groupby("role")["strength"].transform(data_tier)
    df["small_sample"] = ~big
    df["tier"] = df["sc_tier"].where(df["sc_tier"] != "", df["data_tier"])
    df["tier_src"] = np.where(df["sc_tier"] != "", "SkillCapped", "data")

    out = GOLD / "players" / label / "champ_map"
    out.mkdir(parents=True, exist_ok=True)
    df.drop(columns=["worst", "best", "sits"]).to_csv(out / "champions.csv", index=False)
    pd.DataFrame(sit_rows).to_csv(out / "situations.csv", index=False)

    # live.json: what live_lobby.py needs to score a draft in real time
    mu = mu_all.groupby(["position", "name", "name_o"])["win"].agg(["size", "sum"]).reset_index()
    base = df.set_index(["role", "champion"])["strength"]
    mu["prior"] = [base.get((p, n), 0.5) for p, n in zip(mu["position"], mu["name"])]
    mu["wr"] = shrink(mu["sum"], mu["size"], mu["prior"], K_MU)
    mu = mu[mu["size"] >= 4]
    matchups = {}
    for (p, n), grp in mu.groupby(["position", "name"]):
        matchups.setdefault(p, {})[n] = {o: [round(w, 4), int(s)] for o, w, s in zip(grp["name_o"], grp["wr"], grp["size"])}

    # Ally bot/support lane synergy for live_lobby.py
    bot = picks[picks["position"].isin(["BOTTOM", "UTILITY"])][["match_id", "team_id", "position", "name", "win"]]
    syn_all = bot.merge(bot, on=["match_id", "team_id"], suffixes=("", "_a"))
    syn_all = syn_all[syn_all["position"] != syn_all["position_a"]]
    syn = syn_all.groupby(["position", "name", "name_a"])["win"].agg(["size", "sum"]).reset_index()
    syn["prior"] = [base.get((p, n), 0.5) for p, n in zip(syn["position"], syn["name"])]
    syn["wr"] = shrink(syn["sum"], syn["size"], syn["prior"], K_SYN)
    syn = syn[syn["size"] >= 4]
    synergy = {}
    for (p, n), grp in syn.groupby(["position", "name"]):
        synergy.setdefault(p, {})[n] = {a: [round(w, 4), int(s)] for a, w, s in zip(grp["name_a"], grp["wr"], grp["size"])}

    shares = picks.groupby(["name", "position"]).size().unstack(fill_value=0)
    role_share = {n: {r: round(float(v), 3) for r, v in (row / row.sum()).items() if v > 0}
                  for n, row in shares.iterrows()}
    live = {"patch": sc_patch or client_patch(patches[-1]), "built": date.today().isoformat(),
            "scoring_version": "v3", "tier_trust": trust, "tier_step": TIER_STEP,
            "ids": {str(k): v["name"] for k, v in dd.items()}, "role_share": role_share,
            "matchups": matchups, "synergy": synergy,
            "situations": {k: v[0] for k, v in SITUATIONS.items()},
            "mix": team_mix(picks, info),
            "info": {n: {"tank": d.get("tank", False), "ranged": d["ranged"], "dmg": d["dmg"], "front": is_front(d)}
                     for n, d in info.items()},
            "champs": df.drop(columns=["worst", "best"]).to_dict(orient="records")}
    (out / "live.json").write_text(json.dumps(live, separators=(",", ":")), encoding="utf-8")

    record = {}
    if len(mine):
        for role in ROLES:
            m = mine[mine["position"] == role]
            record[role] = [len(m), int(m["win"].sum())]
    sc_missing = sorted({f"{r}:{c}" for (r, c) in sc} - set(df["role"] + ":" + df["champion"]))
    if sc_missing:
        print("SkillCapped champions with no crawl games (check spelling):", ", ".join(sc_missing))
    return {
        "label": label, "built": date.today().isoformat(),
        "patch": sc_patch or client_patch(patches[-1]),
        "crawl": [client_patch(patches[0]), client_patch(patches[-1]), int(picks.match_id.nunique())],
        "sc_patch": sc_patch, "sc_count": len(sc), "record": record,
        "situations": {k: v[0] for k, v in SITUATIONS.items()},
        "champs": df.to_dict(orient="records"), "tier_step": TIER_STEP,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me", help="player label (data/silver/players/<label>/)")
    ap.add_argument("--patches", type=int, default=4, help="newest crawl patches to use (default 4)")
    a = ap.parse_args()
    data = build(a.label, a.patches)
    data["icons"] = Art().icons(sorted({c["champion"] for c in data["champs"]}))
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data, separators=(",", ":")))
    path = GOLD / "players" / a.label / f"{a.label}_champ_map.html"
    path.write_text(html, encoding="utf-8")
    n_sc = sum(1 for c in data["champs"] if c["sc_tier"])
    print(f"{len(data['champs'])} champion-roles ({n_sc} with a SkillCapped tier) -> {path}")


if __name__ == "__main__":
    main()
