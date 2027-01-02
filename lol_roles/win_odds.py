"""Draft win chance: turns two drafts (finished or not) into a percentage that has been checked on unseen games.

    python -m lol_roles.win_odds        # fit and check on the ladder crawl -> data/gold/win_odds.json (about a minute)

Three things go in, each as your team minus theirs:
  champ   how strong each champion is in its role (shrunk ladder win rate)
  lane    how each lane matchup usually goes, beyond the two champions' own strength
  mix     AP / AD balance and frontline (champ_map's team-mix points)
A logistic fit weighs them. Every game it learns from is described using only the 4 patches before it, and the check
predicts each patch from a fit on the other ones. "Team plans" (dive, poke, ...) were tried and added nothing, so they
are left out. The draft decides little: most drafts land between 44% and 56%.

It is the ladder's average, not yours: your own record isn't in it.
"""
from __future__ import annotations

import contextlib
import io
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import numpy as np
import pandas as pd

from .champ_map import K_BASE, K_MU, MIX_TERMS, ROLES, champ_info, client_patch, is_front, patch_key, team_mix
from .my_comps import GOLD, SILVER, load_ddragon

OUT = GOLD / "win_odds.json"
TERMS = ["champ", "lane", "mix"]
BEFORE = 4              # patches that describe a game, as in champ_map
MIN_PATCH_GAMES = 1000
TEST_PATCHES = 5
MIN_LANE_GAMES = 4      # champ_map keeps matchups from this many games


def load_picks() -> pd.DataFrame:
    dd = load_ddragon()
    p = pd.read_parquet(SILVER / "draft_picks.parquet")
    p = p[p["queue"].eq(420) & p["position"].isin(ROLES)].copy()
    p["name"] = p["champion_id"].map(lambda i: dd.get(i, {}).get("name")).fillna(p["champion"])
    p["win"] = p["win"].astype(int)
    return p


def features(train: pd.DataFrame, test: pd.DataFrame, info: dict) -> tuple[np.ndarray, np.ndarray]:
    """(blue minus red for each term, did blue win) for each test game, described from the training games only."""
    b = train.groupby(["position", "name"])["win"].agg(["size", "sum"])
    strength = (b["sum"] + 0.5 * K_BASE) / (b["size"] + K_BASE)
    lane = train[["match_id", "team_id", "position", "name", "win"]]
    lane = lane.merge(lane.drop(columns="win"), on=["match_id", "position"], suffixes=("", "_o"))
    lane = lane[lane["team_id"] != lane["team_id_o"]].groupby(["position", "name", "name_o"])["win"].agg(["size", "sum"])
    lane = lane[lane["size"] >= MIN_LANE_GAMES].reset_index()
    own = strength.reindex(pd.MultiIndex.from_frame(lane[["position", "name"]])).to_numpy()
    lane["d"] = (lane["sum"] + K_MU * own) / (lane["size"] + K_MU) - own
    pts = team_mix(train, info)["pts"]

    t = test[["match_id", "team_id", "position", "name", "win"]].copy()
    t["champ"] = strength.reindex(pd.MultiIndex.from_frame(t[["position", "name"]])).fillna(0.5).to_numpy() - 0.5
    other = t[["match_id", "team_id", "position", "name"]]
    t = t.merge(other, on=["match_id", "position"], suffixes=("", "_o"))
    t = t[t["team_id"] != t["team_id_o"]].merge(lane[["position", "name", "name_o", "d"]], how="left",
                                                on=["position", "name", "name_o"])
    t["lane"] = t["d"].fillna(0.0)
    for k in ("AP", "AD"):
        t[k] = t["name"].map(lambda n, k=k: info.get(n, {}).get("dmg") == k).astype(int)
    t["front"] = t["name"].map(lambda n: is_front(info.get(n, {}))).astype(int)
    teams = t.groupby(["match_id", "team_id"]).agg(n=("name", "size"), win=("win", "first"), champ=("champ", "sum"),
                                                   lane=("lane", "sum"), ap=("AP", "sum"), ad=("AD", "sum"),
                                                   front=("front", "sum"))
    teams = teams[teams["n"] == 5]
    teams["mix"] = [sum(v for k, v in pts.items() if MIX_TERMS[k](a, d, f)) / 100
                    for a, d, f in zip(teams["ap"], teams["ad"], teams["front"])]
    blue, red = teams.xs(100, level="team_id"), teams.xs(200, level="team_id")
    both = blue.index.intersection(red.index)
    return (blue.loc[both, TERMS] - red.loc[both, TERMS]).to_numpy(float), blue.loc[both, "win"].to_numpy(float)


def logistic(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(weights, standard errors). No intercept: the page doesn't know which side you are on, and it barely matters."""
    w = np.zeros(X.shape[1])
    for _ in range(30):
        p = 1 / (1 + np.exp(-X @ w))
        H = X.T @ (X * (p * (1 - p))[:, None]) + 1e-9 * np.eye(len(w))
        w += np.linalg.solve(H, X.T @ (y - p))
    return w, np.sqrt(np.diag(np.linalg.inv(H)))


def check(X: np.ndarray, y: np.ndarray, patch: np.ndarray) -> dict:
    """Predict each patch from a fit on the others, then compare with what happened (both teams' view of each game)."""
    p = np.zeros(len(y))
    for t in np.unique(patch):
        w, _ = logistic(X[patch != t], y[patch != t])
        p[patch == t] = 1 / (1 + np.exp(-X[patch == t] @ w))
    gain = math.log(2) + y * np.log(p) + (1 - y) * np.log(1 - p)      # above 0 = better than saying 50% every time
    favourite, won = np.maximum(p, 1 - p), np.where(p >= 0.5, y, 1 - y)
    bins = []
    for lo, hi in ((0.5, 0.52), (0.52, 0.54), (0.54, 0.56), (0.56, 1.01)):
        m = (favourite >= lo) & (favourite < hi)
        if m.sum():
            bins.append({"from": lo, "to": min(hi, 1.0), "games": int(m.sum()), "said": round(float(favourite[m].mean()), 4),
                         "won": round(float(won[m].mean()), 4)})
    return {"games": len(y), "gain_per_1000": round(float(gain.mean() * 1000), 2),
            "gain_range": round(float(1.96 * gain.std() / len(y) ** 0.5 * 1000), 2),
            "range90": [round(float(x), 3) for x in np.percentile(np.concatenate([p, 1 - p]), [5, 95])], "bins": bins}


def build() -> dict:
    picks, info = load_picks(), champ_info()
    size = picks.groupby("patch")["match_id"].nunique()
    patches = sorted(size.index, key=patch_key)
    big = [p for p in patches if size[p] >= MIN_PATCH_GAMES]
    tests = [p for p in big if sum(q in big for q in patches[max(0, patches.index(p) - BEFORE):patches.index(p)]) >= 2][-TEST_PATCHES:]
    if len(tests) < 2:
        raise SystemExit("win_odds needs at least two big patches with crawl games before them.")

    def one(patch: str):
        i = patches.index(patch)
        return features(picks[picks["patch"].isin(patches[max(0, i - BEFORE):i])], picks[picks["patch"] == patch], info)

    # two at a time keeps memory low; team_mix prints its fit, which would be noise here
    with contextlib.redirect_stdout(io.StringIO()), ThreadPoolExecutor(2) as pool:
        parts = list(pool.map(one, tests))
    X, y = np.vstack([x for x, _ in parts]), np.concatenate([v for _, v in parts])
    tag = np.concatenate([[t] * len(v) for t, (_, v) in zip(tests, parts)])
    w, se = logistic(X, y)
    return {"built": date.today().isoformat(), "patches": [client_patch(tests[0]), client_patch(tests[-1])],
            "weights": {k: round(float(a), 3) for k, a in zip(TERMS, w)},
            "errors": {k: round(float(a), 3) for k, a in zip(TERMS, se)}, "check": check(X, y, tag)}


def load() -> dict | None:
    """The fitted weights, or None when there are none yet or they don't beat a coin flip."""
    try:
        d = json.loads(OUT.read_text(encoding="utf-8"))
        return d if d["check"]["gain_per_1000"] > 0 and set(d["weights"]) == set(TERMS) else None
    except (OSError, ValueError, KeyError):
        return None


def chance(weights: dict, champ: float, lane: float, mix: float) -> float:
    """Win chance from the three differences (your team minus theirs), all in win-rate fractions (0.02 = 2 points)."""
    z = weights["champ"] * champ + weights["lane"] * lane + weights["mix"] * mix
    return 1 / (1 + math.exp(-z))


def main() -> None:
    d = build()
    OUT.write_text(json.dumps(d, indent=1), encoding="utf-8")
    c = d["check"]
    print(f"{c['games']:,} games, patches {d['patches'][0]}-{d['patches'][1]}; 90% of drafts land between "
          f"{c['range90'][0]:.0%} and {c['range90'][1]:.0%}")
    print("weights", {k: f"{v} +-{1.96 * d['errors'][k]:.2f}" for k, v in d["weights"].items()})
    print(f"better than a coin flip by {c['gain_per_1000']} +-{c['gain_range']} per 1,000 games")
    for b in c["bins"]:
        print(f"  favourites at {b['from']:.0%}-{b['to']:.0%}: said {b['said']:.1%}, won {b['won']:.1%} ({b['games']:,} games)")


if __name__ == "__main__":
    main()
