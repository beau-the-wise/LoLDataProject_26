"""Check that the key in .env works before starting a long run.

    python -m lol_roles.check_key --platform na1
"""

from __future__ import annotations

import argparse
import os
import re

import requests
from dotenv import load_dotenv

KEY_PATTERN = r"RGAPI-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--platform", default="na1")
    args = p.parse_args()

    load_dotenv()
    key = os.getenv("RIOT_API_KEY", "").strip()
    if not key:
        raise SystemExit("No RIOT_API_KEY found - copy .env.example to .env and paste your key.")
    if not re.fullmatch(KEY_PATTERN, key):
        raise SystemExit("RIOT_API_KEY doesn't look like RGAPI-xxxxxxxx-... - check for stray quotes or spaces.")

    url = f"https://{args.platform}.api.riotgames.com/lol/status/v4/platform-data"
    r = requests.get(url, headers={"X-Riot-Token": key}, timeout=20)
    messages = {
        200: "Key works. Run: python -m lol_roles.collect",
        401: "Riot doesn't recognise this key. Regenerate it on developer.riotgames.com and update .env.",
        403: "Key rejected (usually expired - dev keys last 24h). Regenerate it and update .env.",
    }
    print(f"{r.status_code}: {messages.get(r.status_code, r.text[:200])}")


if __name__ == "__main__":
    main()
