"""Project 2, step 1: download your own ranked match history for champion / team-comp analysis.

    python -m lol_roles.my_history --riot-id "Name#TAG" --platform na1

Riot keeps roughly the last two years of match history, so this reaches back about two seasons.
Matches go into the same bronze folder as the role study (already-downloaded ones are skipped),
and the list of your match ids goes to data/bronze/my_history/<platform>/<hashed puuid>.json.

Queues: 420 = ranked solo/duo, 440 = ranked flex. Pass --queues 420 to keep solo only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

from dotenv import load_dotenv

from .riot_client import RiotClient

BRONZE = Path(__file__).resolve().parent.parent / "data" / "bronze"


def all_match_ids(client: RiotClient, puuid: str, queue: int) -> list[str]:
    ids, start = [], 0
    while True:
        page = client.match_ids(puuid, count=100, queue=queue, start=start)
        ids += page
        if len(page) < 100:
            return ids
        start += 100


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--riot-id", required=True, help='your Riot ID, e.g. "Name#NA1"')
    ap.add_argument("--platform", default="na1")
    ap.add_argument("--queues", type=int, nargs="+", default=[420, 440])
    args = ap.parse_args()

    load_dotenv()
    client = RiotClient(os.getenv("RIOT_API_KEY", ""), args.platform)
    name, _, tag = args.riot_id.partition("#")
    if not tag:
        raise SystemExit('Riot ID needs a tag, e.g. "Name#NA1"')
    account = client.account_by_riot_id(name, tag)
    if not account:
        raise SystemExit(f"No account found for {args.riot_id}")
    puuid = account["puuid"]

    ids: list[str] = []
    for q in args.queues:
        q_ids = all_match_ids(client, puuid, q)
        print(f"queue {q}: {len(q_ids)} matches")
        ids += q_ids

    out = BRONZE / "my_history" / args.platform / f"{hashlib.sha1(puuid.encode()).hexdigest()[:16]}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"riot_id": args.riot_id, "puuid": puuid, "match_ids": ids}, indent=1),
                   encoding="utf-8")

    match_dir = BRONZE / "matches"
    match_dir.mkdir(parents=True, exist_ok=True)
    todo = [m for m in ids if not (match_dir / f"{m}.json").exists()]
    print(f"{len(ids)} matches total, {len(todo)} to download "
          f"(~{len(todo) * 1.2 / 60:.0f} min on a dev key)")
    for i, mid in enumerate(todo, 1):
        data = client.match(mid)
        if data:
            (match_dir / f"{mid}.json").write_text(json.dumps(data), encoding="utf-8")
        if i % 50 == 0:
            print(f"  {i}/{len(todo)}")
    print("Done.")


if __name__ == "__main__":
    main()
