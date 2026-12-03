"""Project 2, steps 2-3: classify team comps and compute my win rates by champion and enemy comp.

    python -m lol_roles.my_comps                # uses the newest file in data/bronze/my_history/na1/
    python -m lol_roles.my_comps --min-games 5  # hide champions / cells with fewer games in the printout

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
    ("Balanced",          "anything else",                                        lambda c: True),
]
COMP_ORDER = [name for name, _, _ in COMP_RULES]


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


def classify(team: list[int], champs: dict[int, dict]) -> tuple[str, str, Counter]:
    counts = Counter({a: 0 for a in ARCHETYPES})
    for cid in team:
        counts[champs.get(cid, {}).get("archetype", "Unknown")] += 1
    comp = next(name for name, _, rule in COMP_RULES if rule(counts))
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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", default="na1")
    ap.add_argument("--history", type=Path, help="a my_history JSON file (default: newest for the platform)")
    ap.add_argument("--min-games", type=int, default=5, help="minimum games to show a row in the printout")
    args = ap.parse_args()

    hist_path = args.history or max((BRONZE / "my_history" / args.platform).glob("*.json"),
                                    key=lambda p: p.stat().st_mtime, default=None)
    if not hist_path:
        raise SystemExit("No history file - run python -m lol_roles.my_history first")
    hist = json.loads(hist_path.read_text(encoding="utf-8"))
    puuid = hist["puuid"]
    champs = load_ddragon()

    rows, missing = [], 0
    for mid in dict.fromkeys(hist["match_ids"]):
        f = BRONZE / "matches" / f"{mid}.json"
        if not f.exists():
            missing += 1
            continue
        info = json.loads(f.read_text(encoding="utf-8"))["info"]
        parts = info["participants"]
        me = next((p for p in parts if p["puuid"] == puuid), None)
        if me is None or info["gameDuration"] < 300 or me.get("gameEndedInEarlySurrender"):
            continue
        mine = [p["championId"] for p in parts if p["teamId"] == me["teamId"]]
        theirs = [p["championId"] for p in parts if p["teamId"] != me["teamId"]]
        my_comp, my_dmg, _ = classify(mine, champs)
        en_comp, en_dmg, en_counts = classify(theirs, champs)
        rows.append({
            "match_id": mid,
            "game_date": pd.to_datetime(info["gameCreation"], unit="ms").date(),
            "queue": {420: "Solo/Duo", 440: "Flex"}.get(info["queueId"], str(info["queueId"])),
            "patch": ".".join(info["gameVersion"].split(".")[:2]),
            "duration_min": round(info["gameDuration"] / 60, 1),
            "champion": champs.get(me["championId"], {}).get("name", me["championName"]),
            "my_archetype": champs.get(me["championId"], {}).get("archetype", "Unknown"),
            "position": me["teamPosition"] or "UNKNOWN",
            "win": bool(me["win"]),
            "my_comp": my_comp, "my_damage": my_dmg,
            "enemy_comp": en_comp, "enemy_damage": en_dmg,
            **{f"enemy_n_{a.lower()}": en_counts[a] for a in ARCHETYPES},
            "my_team": ", ".join(champs.get(c, {}).get("name", str(c)) for c in mine),
            "enemy_team": ", ".join(champs.get(c, {}).get("name", str(c)) for c in theirs),
        })
    if not rows:
        raise SystemExit("No usable games found.")
    df = pd.DataFrame(rows).sort_values("game_date")
    for col in ("my_comp", "enemy_comp"):
        df[col] = pd.Categorical(df[col], COMP_ORDER, ordered=True)

    SILVER.mkdir(parents=True, exist_ok=True)
    (GOLD / "powerbi").mkdir(parents=True, exist_ok=True)
    df.to_parquet(SILVER / "my_games.parquet", index=False)

    tables = {
        "my_champ_winrates": summarise(df, ["champion"]),
        "my_wr_by_enemy_comp": summarise(df, ["enemy_comp"]).sort_values("enemy_comp"),
        "my_wr_by_my_comp": summarise(df, ["my_comp"]).sort_values("my_comp"),
        "my_champ_vs_enemy_comp": summarise(df, ["champion", "enemy_comp"]),
    }
    for name, t in tables.items():
        t.round(4).to_csv(GOLD / f"{name}.csv", index=False)
    df.drop(columns=["my_team", "enemy_team"]).assign(win=df["win"].astype(int)).to_csv(
        GOLD / "powerbi" / "fact_my_game.csv", index=False)

    pct = lambda t: t.assign(**{c: (t[c] * 100).round(1) for c in ("win_rate", "wr_lo", "wr_hi")})
    print(f"{len(df)} games ({df['game_date'].min()} to {df['game_date'].max()}), "
          f"overall win rate {df['win'].mean():.1%}; {missing} match files not downloaded yet\n")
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
    print(f"\nTables written to {GOLD}")


if __name__ == "__main__":
    main()
