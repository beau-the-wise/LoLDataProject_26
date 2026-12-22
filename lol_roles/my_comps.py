"""Project 2, steps 2-3: classify team comps and compute my win rates by champion and enemy comp.

    python -m lol_roles.my_comps                # uses the newest file in data/bronze/my_history/na1/
    python -m lol_roles.my_comps --min-games 5  # hide champions / cells with fewer games in the printout
    python -m lol_roles.my_comps --label brother  # someone stored with my_history --label, all accounts combined

Inputs:  data/bronze/my_history/<platform>/*.json (from my_history.py) and data/bronze/matches/.
         Data Dragon champion data, downloaded once to data/bronze/ddragon/<version>/champion.json.
Outputs: data/silver/my_games.parquet          one row per game I played
         data/gold/my_champ_winrates.csv         win rate by my champion
         data/gold/my_wr_by_enemy_comp.csv       win rate by enemy comp class
         data/gold/my_wr_by_my_comp.csv          win rate by my own team's comp class
         data/gold/my_champ_vs_enemy_comp.csv    my champion x enemy comp class
         data/gold/powerbi/fact_my_game.csv      flat game table for Power BI
All win rates carry 95% Wilson intervals, which work for small samples.

How a comp is classified
------------------------
1. Each champion gets an archetype: its first Data Dragon tag (Tank, Fighter, Assassin, Mage, Marksman,
   Support). To change a champion, add a row to lol_roles/archetype_overrides.csv (champion_name, archetype).
2. A team's archetype counts are run through COMP_RULES below, in order; the first rule that matches
   gives the class. Edit the rules to suit your own idea of each comp type.
   Teams that match none of them (the old "Balanced" catch-all) are split by who plays support
   (BALANCED_SPLIT): Tank support, Mage support, or Other balanced.
3. Separately, each team gets a damage profile (AP-heavy / Mixed / AD-heavy) from Data Dragon's
   attack vs. magic ratings, averaged over the five champions.
Remakes (early surrender or under 5 minutes) are dropped.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
BRONZE, SILVER, GOLD = ROOT / "data" / "bronze", ROOT / "data" / "silver", ROOT / "data" / "gold"
OVERRIDES = Path(__file__).resolve().parent / "archetype_overrides.csv"

ARCHETYPES = ["Tank", "Fighter", "Assassin", "Mage", "Marksman", "Support"]

# (class, description, rule on archetype counts). First match wins; order matters.
COMP_RULES = [
    ("Engage",            "2+ tanks",                                             lambda c: c["Tank"] >= 2),
    ("Skirmish",          "3+ fighters",                                          lambda c: c["Fighter"] >= 3),
    ("Dive",              "2+ assassins, or 3+ assassins/fighters with <=1 tank",
     lambda c: c["Assassin"] >= 2 or (c["Assassin"] + c["Fighter"] >= 3 and c["Tank"] <= 1)),
    ("Poke",              "3+ mages/marksmen and no tank",
     lambda c: c["Mage"] + c["Marksman"] >= 3 and c["Tank"] == 0),
    ("Protect the carry", "a marksman plus a Support-tagged champion",
     lambda c: c["Marksman"] >= 1 and c["Support"] >= 1),
    ("Balanced",          "anything else (split below by the support's archetype)", lambda c: True),
]
# "Balanced" is a leftover, not a plan, so it is split by the archetype of the team's UTILITY player.
# Tank support: a lone engage support (Leona, Nautilus...) with no second tank, since 2+ tanks is Engage.
# Mage support: Lux, Brand, Swain... with no Support-tagged enchanter, so no peel for a marksman.
BALANCED_SPLIT = {"Tank": "Tank support", "Mage": "Mage support"}
BALANCED_OTHER = "Other balanced"
COMP_ORDER = ([name for name, _, _ in COMP_RULES if name != "Balanced"]
              + list(BALANCED_SPLIT.values()) + [BALANCED_OTHER])


def load_ddragon() -> dict[int, dict]:
    """championId -> {name, archetype, ap_share}. Downloads Data Dragon once and caches it."""
    cached = sorted((BRONZE / "ddragon").glob("*/champion.json"))
    if cached:
        path = cached[-1]
    else:
        version = requests.get("https://ddragon.leagueoflegends.com/api/versions.json", timeout=30).json()[0]
        data = requests.get(f"https://ddragon.leagueoflegends.com/cdn/{version}/data/en_US/champion.json",
                            timeout=30).json()
        path = BRONZE / "ddragon" / version / "champion.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    raw = json.loads(path.read_text(encoding="utf-8"))["data"]

    overrides = {}
    if OVERRIDES.exists():
        ov = pd.read_csv(OVERRIDES, comment="#")
        bad = set(ov["archetype"]) - set(ARCHETYPES)
        if bad:
            raise SystemExit(f"{OVERRIDES.name}: unknown archetype(s) {bad}; use one of {ARCHETYPES}")
        overrides = dict(zip(ov["champion_name"].str.lower(), ov["archetype"]))

    out = {}
    for c in raw.values():
        atk, mag = c["info"]["attack"], c["info"]["magic"]
        archetype = overrides.get(c["name"].lower()) or overrides.get(c["id"].lower()) or c["tags"][0]
        out[int(c["key"])] = {"name": c["name"], "archetype": archetype,
                              "ap_share": mag / (atk + mag) if atk + mag else 0.5}
    return out


def classify(team: list[int], champs: dict[int, dict],
             support: int | None = None) -> tuple[str, str, Counter]:
    """support: championId of the team's UTILITY player, used only to split "Balanced"."""
    counts = Counter({a: 0 for a in ARCHETYPES})
    for cid in team:
        counts[champs.get(cid, {}).get("archetype", "Unknown")] += 1
    comp = next(name for name, _, rule in COMP_RULES if rule(counts))
    if comp == "Balanced":
        sup_arch = champs.get(support, {}).get("archetype") if support is not None else None
        comp = BALANCED_SPLIT.get(sup_arch, BALANCED_OTHER)
    ap = sum(champs.get(cid, {}).get("ap_share", 0.5) for cid in team) / len(team)
    dmg = "AP-heavy" if ap >= 0.55 else "AD-heavy" if ap <= 0.40 else "Mixed"
    return comp, dmg, counts


def wilson(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = wins / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


def summarise(df: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    g = df.groupby(by, observed=True)["win"].agg(games="size", wins="sum").reset_index()
    g["win_rate"] = g["wins"] / g["games"]
    g[["wr_lo", "wr_hi"]] = [wilson(w, n) for w, n in zip(g["wins"], g["games"])]
    return g.sort_values(by[:-1] + ["games"] if len(by) > 1 else ["games"],
                         ascending=[True] * (len(by) - 1) + [False])


EXTRA_COLS = ["account", "kills", "deaths", "assists", "cs", "cs_per_min", "damage_per_min",
              "gold_per_min", "vision_score", "lane_opponent", "kda", "gold_earned", "kill_participation",
              "damage_share", "gold_share", "grade"]
EOG = BRONZE / "eog"   # end-of-game screens saved by live_lobby (the client's grade lives only there)


def find_grade(block) -> str:
    """The game grade (S+, A-, ...) from a saved end-of-game block: the first short text under a key with
    'grade' in its name. The client's field name isn't documented, so this searches rather than assumes.
    live_lobby stores the mastery notification's `playerGrade` at the top; that one wins (the notification
    also lists premades' grades under `memberGrades`)."""
    if isinstance(block, dict) and isinstance(block.get("playerGrade"), str) and block["playerGrade"]:
        return block["playerGrade"]
    stack = [block]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            for k, v in x.items():
                if "grade" in k.lower() and isinstance(v, str) and 0 < len(v) <= 3:
                    return v
                stack.append(v)
        elif isinstance(x, list):
            stack.extend(x)
    return ""


def write_recent(df: pd.DataFrame, out: Path, n: int = 40) -> None:
    """A plain page of your newest games with the per-game numbers (KDA, gold, team shares, grade)."""
    import html as h
    r = df.sort_values("match_id").tail(n).iloc[::-1]
    pc = lambda x: f"{x * 100:.0f}%"
    rows = "".join(
        f"<tr class='{'w' if g.win else 'l'}'><td>{g.game_date}</td><td>{h.escape(g.queue)}</td><td><b>{h.escape(g.champion)}</b></td>"
        f"<td>{h.escape(str(g.position).title())}</td><td>{'Win' if g.win else 'Loss'}</td><td>{g.kills}/{g.deaths}/{g.assists}</td>"
        f"<td>{g.kda:.1f}</td><td>{g.gold_earned:,}</td><td>{g.gold_per_min:.0f}</td><td>{g.cs_per_min:.1f}</td>"
        f"<td>{pc(g.kill_participation)}</td><td>{pc(g.damage_share)}</td><td>{pc(g.gold_share)}</td>"
        f"<td>{g.vision_score}</td><td>{h.escape(g.grade) or '–'}</td><td>{g.duration_min:.0f}m</td></tr>" for g in r.itertuples())
    by = df.groupby(df["win"].astype(int))[["kda", "kill_participation", "damage_share", "gold_per_min"]].mean()
    avg = lambda w: (f"KDA {by.loc[w, 'kda']:.1f} · kill part. {pc(by.loc[w, 'kill_participation'])} · "
                     f"damage share {pc(by.loc[w, 'damage_share'])} · gold/min {by.loc[w, 'gold_per_min']:.0f}")
    out.write_text(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Your recent games</title>
<style>body{{font:14px/1.4 "Segoe UI",system-ui,sans-serif;margin:24px;background:#fbfbf2;color:#13242e}}
@media (prefers-color-scheme:dark){{body{{background:#0d1c24;color:#e3eef2}} td,th{{border-color:#24414f!important}}}}
table{{border-collapse:collapse}}th,td{{padding:4px 9px;border-bottom:1px solid #d9d6c3;text-align:right}}
th:nth-child(-n+5),td:nth-child(-n+5){{text-align:left}}tr.w td:nth-child(5){{color:#1d7a4c}}tr.l td:nth-child(5){{color:#b8322f}}
p{{color:#5b6b72;max-width:900px}}</style></head><body><h1>Your recent games</h1>
<p>Your {len(df)} games on average. Wins: {avg(1)}. Losses: {avg(0)}.<br>Shares are of your own team's total.
Grade comes from the client's end-of-game screen, saved while live_lobby is running (games before that show –).</p>
<table><tr><th>Date</th><th>Queue</th><th>Champion</th><th>Role</th><th>Result</th><th>K/D/A</th><th>KDA</th><th>Gold</th>
<th>Gold/min</th><th>CS/min</th><th>Kill part.</th><th>Dmg share</th><th>Gold share</th><th>Vision</th><th>Grade</th><th>Length</th></tr>
{rows}</table></body></html>""", encoding="utf-8")


def eog_grades() -> dict[str, str]:
    """match_id (e.g. NA1_5701759518) -> grade, from the end-of-game blocks live_lobby saved."""
    out = {}
    for f in EOG.glob("*.json"):
        try:
            b = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        g = find_grade(b)
        if g and b.get("gameId"):
            out[f"{b.get('platformId', 'NA1')}_{b['gameId']}"] = g
    return out
POSITION_LABELS = {"TOP": "Top", "JUNGLE": "Jungle", "MIDDLE": "Mid", "BOTTOM": "ADC",
                   "UTILITY": "Support", "UNKNOWN": "Unknown"}


def load_histories(args) -> list[dict]:
    """Each history file is one account: {riot_id, puuid, match_ids}."""
    if args.label:
        folder = BRONZE / "players" / args.label / args.platform
        files = sorted(folder.glob("*.json"))
        if not files:
            raise SystemExit(f"No history in {folder} - run my_history --label {args.label} first")
    else:
        newest = args.history or max((BRONZE / "my_history" / args.platform).glob("*.json"),
                                     key=lambda p: p.stat().st_mtime, default=None)
        if not newest:
            raise SystemExit("No history file - run python -m lol_roles.my_history first")
        files = [newest]
    return [json.loads(f.read_text(encoding="utf-8")) for f in files]


def game_row(mid: str, info: dict, me: dict, champs: dict, account: str) -> dict:
    parts = info["participants"]
    mine = [p["championId"] for p in parts if p["teamId"] == me["teamId"]]
    theirs = [p["championId"] for p in parts if p["teamId"] != me["teamId"]]
    support = lambda mine_side: next((p["championId"] for p in parts if p["teamPosition"] == "UTILITY"
                                      and (p["teamId"] == me["teamId"]) == mine_side), None)
    my_comp, my_dmg, _ = classify(mine, champs, support(True))
    en_comp, en_dmg, en_counts = classify(theirs, champs, support(False))
    minutes = info["gameDuration"] / 60
    position = me["teamPosition"] or "UNKNOWN"
    opp = next((p for p in parts if p["teamId"] != me["teamId"] and p["teamPosition"] == position
                and position != "UNKNOWN"), None)
    name = lambda cid, fallback="": champs.get(cid, {}).get("name", fallback or str(cid))
    team_sum = lambda k: sum(p.get(k, 0) for p in parts if p["teamId"] == me["teamId"])
    return {
        "match_id": mid,
        "game_date": pd.to_datetime(info["gameCreation"], unit="ms").date(),
        "queue": {420: "Solo/Duo", 440: "Flex"}.get(info["queueId"], str(info["queueId"])),
        "patch": ".".join(info["gameVersion"].split(".")[:2]),
        "duration_min": round(minutes, 1),
        "champion": name(me["championId"], me["championName"]),
        "my_archetype": champs.get(me["championId"], {}).get("archetype", "Unknown"),
        "position": position,
        "win": bool(me["win"]),
        "my_comp": my_comp, "my_damage": my_dmg,
        "enemy_comp": en_comp, "enemy_damage": en_dmg,
        **{f"enemy_n_{a.lower()}": en_counts[a] for a in ARCHETYPES},
        "my_team": ", ".join(name(c) for c in mine),
        "enemy_team": ", ".join(name(c) for c in theirs),
        # Extra detail, used only for labelled players (your own outputs keep their old columns).
        "account": account,
        "kills": me.get("kills", 0), "deaths": me.get("deaths", 0), "assists": me.get("assists", 0),
        "cs": me.get("totalMinionsKilled", 0) + me.get("neutralMinionsKilled", 0),
        "cs_per_min": round((me.get("totalMinionsKilled", 0) + me.get("neutralMinionsKilled", 0)) / minutes, 2),
        "damage_per_min": round(me.get("totalDamageDealtToChampions", 0) / minutes, 1),
        "gold_per_min": round(me.get("goldEarned", 0) / minutes, 1),
        "vision_score": me.get("visionScore", 0),
        "lane_opponent": name(opp["championId"], opp["championName"]) if opp else "",
        # your share of the team: high numbers in a loss point at the rest of the game, not at you
        "kda": round((me.get("kills", 0) + me.get("assists", 0)) / max(1, me.get("deaths", 0)), 2),
        "gold_earned": me.get("goldEarned", 0),
        "kill_participation": round((me.get("kills", 0) + me.get("assists", 0)) / max(1, team_sum("kills")), 3),
        "damage_share": round(me.get("totalDamageDealtToChampions", 0) / max(1, team_sum("totalDamageDealtToChampions")), 3),
        "gold_share": round(me.get("goldEarned", 0) / max(1, team_sum("goldEarned")), 3),
        "grade": "",
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", default="na1")
    ap.add_argument("--history", type=Path, help="a my_history JSON file (default: newest for the platform)")
    ap.add_argument("--label", help="a player stored with my_history --label; combines all their accounts "
                                    "and writes to data/{silver,gold}/players/<label>/")
    ap.add_argument("--min-games", type=int, default=5, help="minimum games to show a row in the printout")
    args = ap.parse_args()

    histories = load_histories(args)
    champs = load_ddragon()

    rows, missing, seen = [], 0, set()
    for hist in histories:
        puuid, account = hist["puuid"], hist.get("riot_id", "")
        for mid in dict.fromkeys(hist["match_ids"]):
            if (mid, puuid) in seen:
                continue
            seen.add((mid, puuid))
            f = BRONZE / "matches" / f"{mid}.json"
            if not f.exists():
                missing += 1
                continue
            info = json.loads(f.read_text(encoding="utf-8"))["info"]
            me = next((p for p in info["participants"] if p["puuid"] == puuid), None)
            if me is None or info["gameDuration"] < 300 or me.get("gameEndedInEarlySurrender"):
                continue
            rows.append(game_row(mid, info, me, champs, account))
    if not rows:
        raise SystemExit("No usable games found.")
    df = pd.DataFrame(rows).sort_values("game_date")
    df["grade"] = df["match_id"].map(eog_grades()).fillna("")
    for col in ("my_comp", "enemy_comp"):
        df[col] = pd.Categorical(df[col], COMP_ORDER, ordered=True)

    if args.label:
        silver, gold = SILVER / "players" / args.label, GOLD / "players" / args.label
    else:
        silver, gold = SILVER, GOLD
        df = df.drop(columns=EXTRA_COLS)  # keep your own files exactly as LoL_dash_v1.pbix expects
    silver.mkdir(parents=True, exist_ok=True)
    (gold / "powerbi").mkdir(parents=True, exist_ok=True)
    df.to_parquet(silver / "my_games.parquet", index=False)

    tables = {
        "my_champ_winrates": summarise(df, ["champion"]),
        "my_wr_by_enemy_comp": summarise(df, ["enemy_comp"]).sort_values("enemy_comp"),
        "my_wr_by_my_comp": summarise(df, ["my_comp"]).sort_values("my_comp"),
        "my_champ_vs_enemy_comp": summarise(df, ["champion", "enemy_comp"]),
    }
    if args.label:
        tables |= {
            "wr_by_account": summarise(df, ["account"]),
            "wr_by_position": summarise(df, ["position"]),
            "champ_by_position": summarise(df, ["champion", "position"]),
            "account_champ_position": summarise(df, ["account", "champion", "position"]),
        }
    for name, t in tables.items():
        t.round(4).to_csv(gold / f"{name}.csv", index=False)
    # Base columns first, in their original order, so a copy of LoL_dash_v1.pbix can read the file;
    # labelled players get the extra columns appended at the end.
    df.drop(columns=["my_team", "enemy_team"]).assign(win=df["win"].astype(int)).to_csv(
        gold / "powerbi" / "fact_my_game.csv", index=False)

    if args.label:
        write_recent(df, gold / "recent_games.html")
    pct = lambda t: t.assign(**{c: (t[c] * 100).round(1) for c in ("win_rate", "wr_lo", "wr_hi")})
    print(f"{len(df)} games ({df['game_date'].min()} to {df['game_date'].max()}), "
          f"overall win rate {df['win'].mean():.1%}; {missing} match files not downloaded yet\n")
    if args.label:
        print("By account (top champions show which account is which):")
        for acct, g in df.groupby("account"):
            top = ", ".join(f"{c} {n}" for c, n in g["champion"].value_counts().head(3).items())
            print(f"  {acct}: {len(g)} games, {g['win'].mean():.1%} - {top}")
        print()
        print("By position:")
        print(pct(tables["wr_by_position"]).to_string(index=False), "\n")
    print("Enemy comp classes (rules in COMP_RULES):")
    print(pct(tables["my_wr_by_enemy_comp"]).to_string(index=False), "\n")
    print("My own comp class:")
    print(pct(tables["my_wr_by_my_comp"]).to_string(index=False), "\n")
    champ = tables["my_champ_winrates"]
    print(f"Champions with >= {args.min_games} games:")
    print(pct(champ[champ["games"] >= args.min_games]).to_string(index=False), "\n")
    cell = tables["my_champ_vs_enemy_comp"]
    print(f"Champion x enemy comp cells with >= {args.min_games} games:")
    print(pct(cell[cell["games"] >= args.min_games]).to_string(index=False))
    print(f"\nTables written to {gold}")
    if args.label:
        print(f"Next: python -m lol_roles.player_dash --label {args.label}")


if __name__ == "__main__":
    main()
