"""Write flat, Power BI-friendly tables to data/gold/powerbi/.

Run after build_tables and mixture:

    python -m lol_roles.export_pbi

Star schema:
  fact_game          one row per player-game (from silver)       -> dim_player, dim_role, dim_tier, dim_patch
  dim_player         one row per player, with played primary/secondary
  fact_group_role    model odds per rank group x role            -> dim_rank_group, dim_role
  fact_group_pair    model queue-pair shares per rank group      -> dim_rank_group, dim_role (primary)
  dim_rank_group     each fitted rank combination ("ALL", "SILVER", "SILVER+GOLD", ...)
  bridge_group_tier  which tiers make up each rank group
  dim_role, dim_tier, dim_patch  lookups with sort-order columns
"""
from __future__ import annotations

import hashlib
import json

import pandas as pd

from .build_tables import GOLD, ROLE_LABELS, ROLES, SILVER, TIER_ORDER

OUT = GOLD / "powerbi"
LABEL_TO_CODE = {v: k for k, v in ROLE_LABELS.items()}
# Role colours for the dark report theme (powerbi/lol_dark_theme.json). Riot doesn't publish
# per-lane colours; gold and cyan come from the League client's Hextech palette.
ROLE_COLORS = {"TOP": "#C8AA6E", "JUNGLE": "#2DBF73", "MIDDLE": "#0AC8B9",
               "BOTTOM": "#E84057", "UTILITY": "#9B7BFF"}


def player_key(puuid: str) -> str:
    return hashlib.sha1(puuid.encode()).hexdigest()[:12]


def interval(prefix: str, t: dict) -> dict:
    return {f"{prefix}_est": t["est"], f"{prefix}_lo": t["lo"], f"{prefix}_hi": t["hi"]}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    games = pd.read_parquet(SILVER / "player_games.parquet")
    odds = json.loads((GOLD / "model_odds.json").read_text(encoding="utf-8"))
    fitted_tiers = set(odds["groups"][0].get("tiers", []))

    # Lookups
    dim_role = pd.DataFrame({"role_code": ROLES, "role": [ROLE_LABELS[r] for r in ROLES],
                             "role_order": range(1, len(ROLES) + 1),
                             "role_color": [ROLE_COLORS[r] for r in ROLES]})
    present = [t for t in TIER_ORDER if t in set(games.tier)]
    dim_tier = pd.DataFrame({"tier_code": present, "tier": [t.title() for t in present],
                             "tier_order": [TIER_ORDER.index(t) + 1 for t in present],
                             "has_own_fit": [int(t in fitted_tiers) for t in present]})
    patches = sorted(games.patch.unique(), key=lambda p: tuple(int(x) for x in p.split(".")))
    dim_patch = pd.DataFrame({"patch": patches, "patch_order": range(1, len(patches) + 1)})

    # Game facts
    g = games.copy()
    g["player_key"] = g.puuid.map(player_key)
    fact_game = pd.DataFrame({
        "player_key": g.player_key,
        "match_id": g.match_id,
        "platform": g.platform,
        "tier_code": g.tier,
        "game_date": g.game_start.dt.date,
        "game_start": g.game_start,
        "game_minutes": (g.game_duration_s / 60).round(1),
        "patch": g.patch,
        "role_code": g.team_position,
        "champion": g.champion,
        "win": g.win.astype(int),
    })

    # Players: what they ended up playing (not the model's queue estimate)
    counts = pd.crosstab(g.player_key, g.team_position).reindex(columns=ROLES, fill_value=0)
    shares = counts.div(counts.sum(axis=1), axis=0)
    ranked = shares.apply(lambda r: r.sort_values(ascending=False).index.tolist(), axis=1)
    first = g.groupby("player_key").agg(tier_code=("tier", "first"), division=("division", "first"),
                                        platform=("platform", "first"), win_rate=("win", "mean"))
    dim_player = first.join(pd.DataFrame({
        "games": counts.sum(axis=1),
        "played_primary": ranked.str[0],
        "played_primary_share": shares.max(axis=1).round(3),
        "played_secondary": ranked.str[1],
        "played_secondary_share": shares.apply(lambda r: r.nlargest(2).iloc[-1], axis=1).round(3),
    })).reset_index()
    dim_player["win_rate"] = dim_player.win_rate.round(3)
    dim_player["in_model"] = (dim_player.games >= 5).astype(int)  # mixture uses --min-games 5

    # Model outputs, one row per rank group
    group_rows, bridge, role_rows, pair_rows = [], [], [], []
    for order, grp in enumerate(odds["groups"], start=1):
        key = grp["key"]
        tiers = grp.get("tiers", [])
        group_rows.append({"group_key": key, "group_label": grp["label"], "group_order": order,
                           "tier_count": len(tiers), "players": grp["players"], "games": grp["games"],
                           **interval("autofill", grp["autofill"]), **interval("flex_share", grp["flex_share"])})
        bridge += [{"group_key": key, "tier_code": t} for t in tiers]
        for i, label in enumerate(odds["roles"]):
            role_rows.append({"group_key": key, "role_code": LABEL_TO_CODE[label],
                              **interval("get_primary", grp["get_primary"][i]),
                              **interval("primary_share", grp["primary_share"][i]),
                              **interval("secondary_share", grp["secondary_share"][i])})
        for p in grp["pairs"]:
            pair_rows.append({"group_key": key, "primary_role_code": LABEL_TO_CODE[p["primary"]],
                              "secondary_role_code": LABEL_TO_CODE[p["secondary"]],
                              **interval("pair_share", p)})

    tables = {
        "dim_role": dim_role, "dim_tier": dim_tier, "dim_patch": dim_patch, "dim_player": dim_player,
        "fact_game": fact_game, "dim_rank_group": pd.DataFrame(group_rows),
        "bridge_group_tier": pd.DataFrame(bridge), "fact_group_role": pd.DataFrame(role_rows),
        "fact_group_pair": pd.DataFrame(pair_rows),
    }
    for name, df in tables.items():
        df.to_csv(OUT / f"{name}.csv", index=False, encoding="utf-8")
        print(f"{name:18} {len(df):7,} rows")
    print(f"\nWritten to {OUT}")


if __name__ == "__main__":
    main()
