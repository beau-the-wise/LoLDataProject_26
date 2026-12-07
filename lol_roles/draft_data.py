"""Flatten every downloaded match into draft-level tables (all 10 champions + bans), for lobby.py.

    python -m lol_roles.draft_data

Reads data/bronze/matches/*.json (the ~30k ladder games from collect.py, plus any my_history games).
Writes data/silver/draft_picks.parquet  one row per (match, champion): side, position, win, patch
       data/silver/draft_bans.parquet   one row per (match, ban)
Ranked solo/flex only (queues 420/440), remakes dropped. Re-running rebuilds from scratch (~1-2 minutes).
"""
from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent / "data"
BRONZE, SILVER = ROOT / "bronze", ROOT / "silver"
RANKED_QUEUES = {420, 440}
REMAKE_SECONDS = 300
JOBS = 4  # keep low: see the mixture --jobs note, more workers can exhaust memory


def _read(path: Path):
    try:
        info = json.loads(path.read_text(encoding="utf-8"))["info"]
    except (OSError, ValueError, KeyError):
        return [], []
    if info.get("queueId") not in RANKED_QUEUES or info.get("gameDuration", 0) < REMAKE_SECONDS:
        return [], []
    if any(p.get("gameEndedInEarlySurrender") for p in info["participants"]):
        return [], []
    mid = path.stem
    patch = ".".join(info["gameVersion"].split(".")[:2])
    start = info["gameCreation"]
    picks = [{"match_id": mid, "patch": patch, "game_start": start, "queue": info["queueId"],
              "team_id": p["teamId"], "position": p.get("teamPosition") or "UNKNOWN",
              "champion": p["championName"], "champion_id": p["championId"], "win": p["win"]}
             for p in info["participants"]]
    bans = [{"match_id": mid, "patch": patch, "team_id": t["teamId"], "champion_id": b["championId"]}
            for t in info["teams"] for b in t.get("bans", []) if b.get("championId", -1) > 0]
    return picks, bans


def main() -> None:
    files = sorted((BRONZE / "matches").glob("*.json"))
    print(f"reading {len(files):,} match files ...")
    picks, bans = [], []
    with ProcessPoolExecutor(JOBS) as pool:
        for p, b in pool.map(_read, files, chunksize=200):
            picks += p
            bans += b
    dp = pd.DataFrame(picks)
    dp["game_start"] = pd.to_datetime(dp["game_start"], unit="ms")
    id_to_name = dp.drop_duplicates("champion_id").set_index("champion_id")["champion"]
    db = pd.DataFrame(bans)
    db["champion"] = db["champion_id"].map(id_to_name)
    db = db.dropna(subset=["champion"])
    SILVER.mkdir(parents=True, exist_ok=True)
    dp.to_parquet(SILVER / "draft_picks.parquet", index=False)
    db.to_parquet(SILVER / "draft_bans.parquet", index=False)
    print(f"{dp.match_id.nunique():,} games, {len(dp):,} picks, {len(db):,} bans "
          f"(patches {dp.patch.min()}-{dp.patch.max()}) -> data/silver/draft_*.parquet")


if __name__ == "__main__":
    main()
