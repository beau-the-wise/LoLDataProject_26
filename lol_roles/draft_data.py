"""Flatten every downloaded match into draft-level tables (all 10 champions + bans), for lobby.py.

    python -m lol_roles.draft_data

Reads data/bronze/matches/*.json (the ~30k ladder games from collect.py, plus any my_history games).
Writes data/silver/draft_picks.parquet  one row per (match, champion): side, position, win, patch
       data/silver/draft_bans.parquet   one row per (match, ban)
Ranked solo/flex only (queues 420/440), remakes dropped. Re-running rebuilds from scratch (~1-2 minutes).
"""
from __future__ import annotations

import argparse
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
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rebuild", action="store_true", help="re-parse all match files from scratch")
    a = ap.parse_args()

    picks_path, bans_path = SILVER / "draft_picks.parquet", SILVER / "draft_bans.parquet"
    files = sorted((BRONZE / "matches").glob("*.json"))
    existing_picks = pd.DataFrame()
    existing_bans = pd.DataFrame()
    seen: set[str] = set()
    if not a.rebuild and picks_path.exists() and bans_path.exists():
        existing_picks = pd.read_parquet(picks_path)
        existing_bans = pd.read_parquet(bans_path)
        seen = set(existing_picks["match_id"].unique()) | set(existing_bans["match_id"].unique())

    todo = [f for f in files if f.stem not in seen]
    if not todo and len(existing_picks):
        print(f"draft_picks/bans already up to date ({existing_picks.match_id.nunique():,} games).")
        return

    print(f"reading {len(todo):,} new match files ({len(seen):,} already cached) ...")
    picks, bans = [], []
    with ProcessPoolExecutor(JOBS) as pool:
        for p, b in pool.map(_read, todo, chunksize=200):
            picks += p
            bans += b

    if picks:
        new_dp = pd.DataFrame(picks)
        new_dp["game_start"] = pd.to_datetime(new_dp["game_start"], unit="ms")
        dp = pd.concat([existing_picks, new_dp], ignore_index=True) if len(existing_picks) else new_dp
    else:
        dp = existing_picks

    id_to_name = dp.drop_duplicates("champion_id").set_index("champion_id")["champion"]
    if bans:
        new_db = pd.DataFrame(bans)
        new_db["champion"] = new_db["champion_id"].map(id_to_name)
        new_db = new_db.dropna(subset=["champion"])
        db = pd.concat([existing_bans, new_db], ignore_index=True) if len(existing_bans) else new_db
    else:
        db = existing_bans

    SILVER.mkdir(parents=True, exist_ok=True)
    dp.to_parquet(picks_path, index=False)
    db.to_parquet(bans_path, index=False)
    patches = sorted(dp["patch"].unique(), key=lambda p: tuple(int(x) for x in p.split(".")[:2]))
    print(f"{dp.match_id.nunique():,} games, {len(dp):,} picks, {len(db):,} bans "
          f"(patches {patches[0]}-{patches[-1]}) -> data/silver/draft_*.parquet")


if __name__ == "__main__":
    main()
