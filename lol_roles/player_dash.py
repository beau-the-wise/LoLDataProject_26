"""Build a single-file HTML dashboard for a player stored with my_history --label.

    python -m lol_roles.player_dash --label brother --title "Brother's League Lab" --spotlight Akali

Reads data/silver/players/<label>/my_games.parquet (from my_comps --label) and writes
data/gold/players/<label>/<label>_league_dashboard.html. The data is embedded in the page, so the
file opens in any browser with no internet connection, Python or Power BI - you can just send it.

The page opens on every game as a dot, by deaths (wins up, losses down), with your most-played champion's art behind it.
It has filters for account, position, queue and time range, and sections for accounts,
win rate by position, one champion compared across lanes (default: --spotlight), champions,
team comps and recent games.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import pandas as pd

from .my_comps import COMP_ORDER, GOLD, SILVER
from .pool_art import Art

FACE_GAMES = 5   # champions and lane opponents with this many games get a face; more would make the file heavy to send
TEMPLATE = Path(__file__).resolve().parent / "dash_template.html"
COLUMNS = ["game_date", "account", "queue", "champion", "position", "win", "duration_min",
           "my_comp", "enemy_comp", "enemy_damage", "kills", "deaths", "assists",
           "cs_per_min", "damage_per_min", "gold_per_min", "vision_score", "lane_opponent"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True)
    ap.add_argument("--title", help='page title (default: "<label> - League stats")')
    ap.add_argument("--spotlight", default="Akali", help="champion shown first in the lane comparison")
    args = ap.parse_args()

    src = SILVER / "players" / args.label / "my_games.parquet"
    if not src.exists():
        raise SystemExit(f"{src} not found - run python -m lol_roles.my_comps --label {args.label} first")
    df = pd.read_parquet(src)
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise SystemExit(f"{src.name} is missing {missing} - re-run my_comps --label {args.label}")

    df = df[COLUMNS].copy()
    df["game_date"] = df["game_date"].astype(str)
    df["win"] = df["win"].astype(int)
    for c in ("my_comp", "enemy_comp"):
        df[c] = df[c].astype(str)
    df = df.where(df.notna(), None)

    art = Art()
    faces = {c for col in ("champion", "lane_opponent") for c, n in df[col].value_counts().items() if n >= FACE_GAMES}
    payload = {
        "faces": art.icons(sorted(faces)),
        "splash": art.splash(df["champion"].value_counts().index[0]),
        "title": args.title or f"{args.label} - League stats",
        "spotlight": args.spotlight,
        "comp_order": COMP_ORDER,
        "built": date.today().isoformat(),
        "columns": COLUMNS,
        "rows": df.values.tolist(),
    }
    # "</" is escaped so no champion or account name can close the <script> tag early.
    data = json.dumps(payload, separators=(",", ":"), default=str).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8")
    html = html.replace("/*__DATA__*/null", data).replace("__TITLE__", "League stats")

    out = GOLD / "players" / args.label / f"{args.label}_league_dashboard.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"{len(df)} games -> {out}")
    print("Open it in a browser to check, then send the file.")


if __name__ == "__main__":
    main()
