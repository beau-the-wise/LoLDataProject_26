"""Download all-time champion mastery for a player's accounts (Riot counts it since early 2016).

    python -m lol_roles.mastery --label me

Reads each account's puuid from data/bronze/players/<label>/<platform>/*.json (written by my_history --label),
sums mastery points across accounts, keeps the most recent play time, and writes
data/silver/players/<label>/mastery.json: {champion name: {points, level, last_play}}.
live_lobby.py turns it into a comfort bonus for your pool champions that fades with time since you last played.
"""
from __future__ import annotations

import argparse
import json
import os
import time

from dotenv import load_dotenv

from .my_comps import BRONZE, SILVER, load_ddragon
from .riot_client import RiotClient


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me")
    ap.add_argument("--platform", default="na1")
    a = ap.parse_args()

    files = sorted((BRONZE / "players" / a.label / a.platform).glob("*.json"))
    if not files:
        raise SystemExit(f"No accounts for {a.label}: run my_history --label {a.label} first.")
    load_dotenv()
    client = RiotClient(os.getenv("RIOT_API_KEY", ""), a.platform)
    names = {cid: c["name"] for cid, c in load_ddragon().items()}
    out: dict[str, dict] = {}
    for f in files:
        acct = json.loads(f.read_text(encoding="utf-8"))
        rows = client.champion_masteries(acct["puuid"])
        print(f"{acct.get('riot_id', f.stem)}: {len(rows)} champions")
        for r in rows:
            name = names.get(int(r["championId"]), str(r["championId"]))
            o = out.setdefault(name, {"points": 0, "level": 0, "last_play": 0})
            o["points"] += int(r.get("championPoints", 0))
            o["level"] = max(o["level"], int(r.get("championLevel", 0)))
            o["last_play"] = max(o["last_play"], int(r.get("lastPlayTime", 0)))
    path = SILVER / "players" / a.label / "mastery.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fetched": time.strftime("%Y-%m-%d"), "champions": out}, indent=1), encoding="utf-8")
    top = sorted(out.items(), key=lambda kv: -kv[1]["points"])[:12]
    for n, o in top:
        print(f"  {n:14s} {o['points']:>9,} pts  last played {time.strftime('%Y-%m-%d', time.localtime(o['last_play'] / 1000))}")
    print(f"-> {path}")


if __name__ == "__main__":
    main()
