"""Turn raw match JSON (bronze) into analysis tables (silver / gold).

silver/player_games.parquet  one row per (player, game) with the position played
gold/player_roles.csv        each player's inferred primary / secondary role
gold/role_shares.csv         % of players whose primary / secondary is each role, by tier
gold/primary_concentration.csv  for mains of each role, how much of their play is on it

    python -m lol_roles.build_tables --min-games 10
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent / "data"
BRONZE, SILVER, GOLD = ROOT / "bronze", ROOT / "silver", ROOT / "gold"

ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
ROLE_LABELS = {"TOP": "Top", "JUNGLE": "Jungle", "MIDDLE": "Mid", "BOTTOM": "ADC", "UTILITY": "Support"}
TIER_ORDER = ["IRON", "BRONZE", "SILVER", "GOLD", "PLATINUM", "EMERALD", "DIAMOND",
              "MASTER", "GRANDMASTER", "CHALLENGER"]
REMAKE_SECONDS = 300


def build_player_games() -> pd.DataFrame:
    rows = []
    for ids_file in (BRONZE / "player_matches").glob("*/*.json"):
        player = json.loads(ids_file.read_text(encoding="utf-8"))
        for mid in player["match_ids"]:
            m_path = BRONZE / "matches" / f"{mid}.json"
            if not m_path.exists():
                continue
            info = json.loads(m_path.read_text(encoding="utf-8"))["info"]
            me = next((p for p in info["participants"] if p["puuid"] == player["puuid"]), None)
            if me is None:
                continue
            rows.append({
                "platform": ids_file.parent.name,
                "puuid": player["puuid"],
                "tier": player["tier"],
                "division": player.get("division"),
                "match_id": mid,
                "game_start": pd.to_datetime(info["gameCreation"], unit="ms"),
                "game_duration_s": info["gameDuration"],
                "patch": ".".join(info["gameVersion"].split(".")[:2]),
                "team_position": me.get("teamPosition") or None,
                "champion": me["championName"],
                "win": me["win"],
            })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df[(df.game_duration_s >= REMAKE_SECONDS) & df.team_position.isin(ROLES)]


def infer_player_roles(games: pd.DataFrame, min_games: int) -> pd.DataFrame:
    counts = games.pivot_table(index=["puuid", "tier"], columns="team_position",
                               values="match_id", aggfunc="count", fill_value=0)
    counts = counts.reindex(columns=ROLES, fill_value=0)
    total = counts.sum(axis=1)
    counts = counts[total >= min_games]
    shares = counts.div(counts.sum(axis=1), axis=0)

    top2 = shares.apply(lambda r: r.nlargest(2), axis=1)  # NaN outside each row's top 2
    order = shares.apply(lambda r: list(r.sort_values(ascending=False).index), axis=1)
    out = pd.DataFrame({
        "games": counts.sum(axis=1),
        "primary": order.str[0],
        "primary_share": shares.max(axis=1),
        "secondary": order.str[1],
        "secondary_share": top2.min(axis=1),
    })
    # A "secondary" played in under 10% of games is noise, not a real second role.
    out.loc[out.secondary_share < 0.10, "secondary"] = None
    out = out.join(shares.add_prefix("share_"))
    return out.reset_index()


def role_shares(players: pd.DataFrame) -> pd.DataFrame:
    def shares_for(df: pd.DataFrame, label: str) -> pd.DataFrame:
        prim = df["primary"].value_counts(normalize=True)
        sec = df["secondary"].dropna().value_counts(normalize=True)
        return pd.DataFrame({
            "tier": label,
            "role": [ROLE_LABELS[r] for r in ROLES],
            "pct_most_played": [round(100 * prim.get(r, 0), 1) for r in ROLES],
            "pct_second_most_played": [round(100 * sec.get(r, 0), 1) for r in ROLES],
            "players": len(df),
        })

    parts = [shares_for(players, "ALL")]
    for tier in [t for t in TIER_ORDER if t in set(players.tier)]:
        parts.append(shares_for(players[players.tier == tier], tier))
    return pd.concat(parts, ignore_index=True)


def primary_concentration(players: pd.DataFrame) -> pd.DataFrame:
    g = players.groupby("primary")
    out = pd.DataFrame({
        "mains": g.size(),
        "play_concentration": (100 * g.primary_share.mean()).round(1),
        "pct_one_tricks_80plus": (100 * g.primary_share.apply(lambda s: (s >= 0.8).mean())).round(1),
    }).reindex(ROLES)
    out["mains"] = out["mains"].fillna(0).astype(int)
    out.index = [ROLE_LABELS[r] for r in out.index]
    return out.rename_axis("role").reset_index()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--min-games", type=int, default=10)
    args = p.parse_args()

    games = build_player_games()
    if games.empty:
        raise SystemExit("No games found in data/bronze - run `python -m lol_roles.collect` first.")
    SILVER.mkdir(parents=True, exist_ok=True)
    GOLD.mkdir(parents=True, exist_ok=True)
    games.to_parquet(SILVER / "player_games.parquet", index=False)

    players = infer_player_roles(games, args.min_games)
    players.to_csv(GOLD / "player_roles.csv", index=False)
    shares = role_shares(players)
    shares.to_csv(GOLD / "role_shares.csv", index=False)
    conc = primary_concentration(players)
    conc.to_csv(GOLD / "primary_concentration.csv", index=False)

    print(f"{len(games)} games, {len(players)} players with >= {args.min_games} games\n")
    print(shares[shares.tier == "ALL"].drop(columns="tier").to_string(index=False))
    print("\nInferred from games played, not lobby picks - see `python -m lol_roles.mixture` for selection estimates.")
    print("Play concentration = avg % of games on their most-played role:")
    print(conc.to_string(index=False))
    print(f"\nTables written to {GOLD}")


if __name__ == "__main__":
    main()
