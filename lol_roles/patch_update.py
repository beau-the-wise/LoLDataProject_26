"""One command per League patch: refresh the data and rebuild the champion map (and the lobby rubric).

    python -m lol_roles.patch_update --riot-id "Name#TAG"     # full refresh: ladder crawl + your games + pages
    python -m lol_roles.patch_update --no-collect             # rebuild the pages from data already downloaded
    python -m lol_roles.patch_update --check                  # only report whether a new patch is out

Steps (each is the normal module, run in order; a failed step stops the run):
  1. Data Dragon: if Riot has published a newer version, cache its champion.json (new champions, new tags).
  2. SkillCapped: warn if lol_roles/skillcapped_tiers.csv has no rows for the current patch yet, and flag any
     SkillCapped tier-list video (from their public YouTube feed) newer than the last tiers entered.
     Enter changes with sc_tiers.py; champions without a SkillCapped tier fall back to data tiers.
  3. collect + draft_data: new ladder games (needs a valid key in .env; dev keys expire every 24 hours).
  4. my_history + my_comps for --label (only with --riot-id): your newest ranked games.
  5. champ_map, pool_slots, lobby, and draft_eval for --label (tracks backtest + live draft win rates).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

import requests
from dotenv import load_dotenv

from . import sc_tiers
from .champ_map import SC_CSV, client_patch, load_sc, patch_key
from .my_comps import BRONZE

VERSIONS = "https://ddragon.leagueoflegends.com/api/versions.json"


def refresh_ddragon() -> str:
    cached = sorted((p.parent.name for p in (BRONZE / "ddragon").glob("*/champion.json")),
                    key=lambda v: [int(x) for x in v.split(".")])
    try:
        latest = requests.get(VERSIONS, timeout=30).json()[0]
    except requests.RequestException:
        if not cached:
            raise
        print(f"Data Dragon offline: using cached {cached[-1]} (patch {client_patch(cached[-1])}).")
        return client_patch(cached[-1])
    if latest in cached:
        print(f"Data Dragon {latest} already cached (patch {client_patch(latest)}).")
    else:
        data = requests.get(f"https://ddragon.leagueoflegends.com/cdn/{latest}/data/en_US/champion.json",
                            timeout=60).json()
        path = BRONZE / "ddragon" / latest / "champion.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        print(f"New patch: cached Data Dragon {latest} (patch {client_patch(latest)}); "
              f"previous {cached[-1] if cached else 'none'}.")
    return client_patch(latest)


def check_skillcapped(patch: str) -> bool:
    sc_patch, sc = load_sc()
    ok = bool(sc_patch and patch_key(sc_patch) >= patch_key(patch))
    if ok:
        print(f"SkillCapped tiers for {sc_patch}: {len(sc)} rows.")
    else:
        print(f"! {SC_CSV.name} is on {sc_patch or 'no patch'}, the game is on {patch}. When SkillCapped posts their "
              f"{patch} tier list: python -m lol_roles.sc_tiers {patch} \"role champion tier\" ...  "
              f"(the {sc_patch or 'previous'} tiers carry forward; until then the map uses those or data tiers).")
    # Has SkillCapped posted a tier-list video since the tiers were last entered?
    try:
        videos = sc_tiers.latest_videos(3)
    except (requests.RequestException, ValueError):
        print("  (couldn't reach YouTube to check for new SkillCapped videos)")
        return ok
    df = sc_tiers.load()
    last = max((d for d in df.loc[df["patch"] == sc_patch, "updated"] if d), default="") if sc_patch else ""
    new = [v for v in videos if v[0] > last]
    for d, title, url in new:
        print(f"! New SkillCapped video {d}: {title}\n    {url}\n    Enter its changes: python -m lol_roles.sc_tiers "
              f"{patch} \"role champion tier\" ... --date {d}")
    if not new and videos:
        print(f"Latest SkillCapped tier-list video ({videos[0][0]}) is already entered.")
    return ok and not new


def key_ok() -> bool:
    load_dotenv()
    key = os.getenv("RIOT_API_KEY", "").strip()
    if not key:
        return False
    r = requests.get("https://na1.api.riotgames.com/lol/status/v4/platform-data",
                     headers={"X-Riot-Token": key}, timeout=20)
    return r.status_code == 200


def run(module: str, *args: str) -> None:
    cmd = [sys.executable, "-m", f"lol_roles.{module}", *args]
    print("\n>", " ".join(cmd[2:]))
    subprocess.run(cmd, check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me")
    ap.add_argument("--riot-id", nargs="+", help="refresh your own games too (my_history + my_comps)")
    ap.add_argument("--no-collect", action="store_true", help="skip the ladder crawl, rebuild from local data")
    ap.add_argument("--check", action="store_true", help="only check for a new patch and SkillCapped tiers")
    a = ap.parse_args()

    patch = refresh_ddragon()
    check_skillcapped(patch)
    if a.check:
        return
    need_key = not a.no_collect or a.riot_id
    if need_key and not key_ok():
        raise SystemExit("Riot key missing or expired: paste a fresh key into .env "
                         "(developer.riotgames.com), or re-run with --no-collect and no --riot-id.")
    if not a.no_collect:
        run("collect")
        run("draft_data")
        run("win_odds")
    if a.riot_id:
        run("my_history", "--label", a.label, "--riot-id", *a.riot_id)
        run("my_comps", "--label", a.label)
    run("champ_map", "--label", a.label)
    run("pool_slots", "--label", a.label)
    run("lobby", "--label", a.label)
    run("draft_eval", "--label", a.label)


if __name__ == "__main__":
    main()
