"""Project 2, step 1: download ranked match history for champion / team-comp analysis.

Your own history (unchanged behaviour, feeds LoL_dash_v1.pbix):

    python -m lol_roles.my_history --riot-id "Name#TAG" --platform na1

Someone else, with one or more accounts, kept separate from your files:

    python -m lol_roles.my_history --label brother --riot-id "Account One#NA1" "Account Three#NA1"

With --label, each account's match-id list goes to data/bronze/players/<label>/<platform>/<hashed puuid>.json
and nothing under data/bronze/my_history/ is touched. An account that can't be found is reported and
skipped, so the run also works as a check that every Riot ID is spelled right.

Riot keeps roughly the last two years of match history, so this reaches back about two seasons.
Matches go into the shared bronze folder (already-downloaded ones are skipped).

Queues: 420 = ranked solo/duo, 440 = ranked flex. Pass --queues 420 to keep solo only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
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


def split_riot_id(riot_id: str) -> tuple[str, str]:
    """'Account One #na1' -> ('Account One', 'na1'). Spaces around '#' are ignored."""
    name, _, tag = riot_id.partition("#")
    return name.strip(), tag.strip()


def safe_label(label: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", label):
        raise SystemExit("--label may only use letters, digits, '-' and '_'")
    return label


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--riot-id", required=True, nargs="+",
                    help='one or more Riot IDs, e.g. "Name#NA1" (several only with --label)')
    ap.add_argument("--label", help="store under data/bronze/players/<label>/ instead of your own history")
    ap.add_argument("--platform", default="na1")
    ap.add_argument("--queues", type=int, nargs="+", default=[420, 440])
    args = ap.parse_args()

    label = safe_label(args.label) if args.label else None
    if not label and len(args.riot_id) > 1:
        raise SystemExit("Several Riot IDs need --label, so they stay out of your own history.")
    hist_dir = (BRONZE / "players" / label / args.platform) if label else (BRONZE / "my_history" / args.platform)

    load_dotenv()
    client = RiotClient(os.getenv("RIOT_API_KEY", ""), args.platform)

    all_ids: list[str] = []
    found, missing = [], []
    for riot_id in args.riot_id:
        name, tag = split_riot_id(riot_id)
        if not name or not tag:
            print(f'! {riot_id!r}: needs a name and a tag, e.g. "Name#NA1" - skipped')
            missing.append(riot_id)
            continue
        account = client.account_by_riot_id(name, tag)
        if not account:
            print(f"! {name}#{tag}: no account found - check the spelling and tag")
            missing.append(riot_id)
            continue
        puuid = account["puuid"]
        # Riot returns the official capitalisation; use it so labels look right in the dashboard.
        display = f'{account.get("gameName", name)}#{account.get("tagLine", tag)}'

        ids: list[str] = []
        for q in args.queues:
            q_ids = all_match_ids(client, puuid, q)
            print(f"{display}  queue {q}: {len(q_ids)} matches")
            ids += q_ids

        out = hist_dir / f"{hashlib.sha1(puuid.encode()).hexdigest()[:16]}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"riot_id": display, "puuid": puuid, "match_ids": ids}, indent=1),
                       encoding="utf-8")
        found.append(display)
        all_ids += ids

    if not found:
        raise SystemExit("No accounts found - nothing to download.")

    match_dir = BRONZE / "matches"
    match_dir.mkdir(parents=True, exist_ok=True)
    unique = list(dict.fromkeys(all_ids))
    todo = [m for m in unique if not (match_dir / f"{m}.json").exists()]
    print(f"{len(unique)} matches total, {len(todo)} to download "
          f"(~{len(todo) * 1.2 / 60:.0f} min on a dev key)")
    for i, mid in enumerate(todo, 1):
        data = client.match(mid)
        if data:
            (match_dir / f"{mid}.json").write_text(json.dumps(data), encoding="utf-8")
        if i % 50 == 0:
            print(f"  {i}/{len(todo)}")

    print(f"Done. Accounts: {', '.join(found)}")
    if missing:
        print(f"Not found (fix and re-run; finished downloads are kept): {', '.join(missing)}")


if __name__ == "__main__":
    main()
