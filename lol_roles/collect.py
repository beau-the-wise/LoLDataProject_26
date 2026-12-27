"""Sample ranked players and download their recent solo-queue matches.

Writes raw API responses to data/bronze/ (the same layout a Fabric lakehouse
"Files" area would hold), so the run can be resumed and re-processed later.

    python -m lol_roles.collect --platform na1 --tiers GOLD PLATINUM EMERALD --players-per-tier 40
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import time
from datetime import date
from pathlib import Path

import requests
from dotenv import load_dotenv

from .riot_client import RiotClient

DATA = Path(__file__).resolve().parent.parent / "data" / "bronze"
APEX = {"MASTER", "GRANDMASTER", "CHALLENGER"}
# The 2027 reset puts every visible rank at Iron IV while MMR stays, so for a while "Silver" is empty, then full of
# strong players on their way up. Until ranks settle, sample the players last season's lists had in each tier.
# RANKS_SETTLE is a guess: move it once the ladder looks normal again.
RESET, RANKS_SETTLE = date(2027, 1, 6), date(2027, 2, 15)


def crawl_every() -> int:
    """Days between ladder crawls: more often while a new season's games are still thin."""
    return 3 if RESET <= date.today() < RANKS_SETTLE else 7


MIN_LADDER = 200   # a tier with fewer players than this is treated as empty (a normal page set has about 800)


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")


def sample_players(client: RiotClient, tier: str, n: int, pages: int, rng: random.Random) -> list[dict]:
    path = DATA / "league_entries" / client.platform / f"{tier}.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    divisions = ["I"] if tier in APEX else ["I", "II", "III", "IV"]
    pool: list[dict] = []
    if saved and RESET <= date.today() < RANKS_SETTLE:
        print(f"[{tier}] ranks were just reset: using last season's {tier.title()} players")
        divisions, pool = [], saved
    for division in divisions:
        for page in range(1, pages + 1):
            entries = client.league_entries(tier, division, page)
            if not entries:
                break
            pool.extend(entries)
    if len(saved) >= MIN_LADDER > len(pool):
        print(f"[{tier}] only {len(pool)} players on the ladder: using the last full list instead")
        pool = saved
    write_json(path, pool)
    pool = list({e["puuid"]: e for e in pool if e.get("puuid")}.values())
    rng.shuffle(pool)
    return pool[:n]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--platform", default="na1")
    p.add_argument("--tiers", nargs="+", default=["SILVER", "GOLD", "PLATINUM", "EMERALD", "DIAMOND"])
    p.add_argument("--players-per-tier", type=int, default=30)
    p.add_argument("--matches", type=int, default=20, help="recent solo-queue games per player")
    p.add_argument("--pages", type=int, default=1, help="ladder pages per division (205 players/page)")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--since-days", type=int, default=120,
                   help="only count games from the last N days (0 = no limit)")
    p.add_argument("--refresh-days", type=float, default=3.0,
                   help="re-fetch a player's match IDs if their cache file is older than N days (0 = always)")
    args = p.parse_args()

    load_dotenv()
    client = RiotClient(os.getenv("RIOT_API_KEY", ""), args.platform)
    rng = random.Random(args.seed)
    start_time = int(time.time() - args.since_days * 86400) if args.since_days else None

    for tier in [t.upper() for t in args.tiers]:
        players = sample_players(client, tier, args.players_per_tier, args.pages, rng)
        print(f"[{tier}] sampled {len(players)} players")
        for i, entry in enumerate(players, 1):
            puuid = entry["puuid"]
            # puuids are 78 chars; hash them so paths stay under Windows' 260-char limit
            short = hashlib.sha1(puuid.encode()).hexdigest()[:16]
            ids_path = DATA / "player_matches" / client.platform / f"{short}.json"
            stale = (not ids_path.exists()
                     or (args.refresh_days >= 0
                         and (time.time() - ids_path.stat().st_mtime) > args.refresh_days * 86400))
            if not stale:
                ids = json.loads(ids_path.read_text(encoding="utf-8"))["match_ids"]
            else:
                try:
                    ids = client.match_ids(puuid, count=args.matches, start_time=start_time)
                except requests.HTTPError as e:
                    if e.response is None or e.response.status_code != 400:
                        raise
                    raise SystemExit("Riot can't read the saved player IDs. They only work with the API key that "
                                     "fetched them, so this list needs a crawl on the current key first.") from e
                write_json(ids_path, {"puuid": puuid, "tier": tier, "division": entry.get("rank"),
                                      "lp": entry.get("leaguePoints"), "wins": entry.get("wins"),
                                      "losses": entry.get("losses"), "match_ids": ids})
            new = 0
            for mid in ids:
                m_path = DATA / "matches" / f"{mid}.json"
                if m_path.exists():
                    continue
                match = client.match(mid)
                if match:
                    write_json(m_path, match)
                    new += 1
            print(f"  {i}/{len(players)} {len(ids)} games ({new} new)")

    print("Done. Next: python -m lol_roles.build_tables")


if __name__ == "__main__":
    main()
