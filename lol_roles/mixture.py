"""Estimate what players *select* in role queue from what they *played*.

Riot's API only records the role each player ended up in, so each player's queue
behaviour is treated as hidden and we fit a mixture of three player types:

  pair (p, s)   queued primary p, secondary s. Each game lands on
                  p          with probability (1 - a) * q[p]
                  s          with probability (1 - a) * (1 - q[p])
                  any other  with probability a / 3            (autofill)
  single p      effectively always gets primary p: p with probability 1 - a1,
                any other role a1 / 4 (support/jungle mains, low-demand roles)
  flex          a spread-out mix with role probabilities phi (Fill picks,
                players who change their queue choices, smurf/alt behaviour)

  q[p]  chance of getting your primary when not autofilled, for two-role players
  a, a1 autofill rate for pair and single-role players
  pi    share of players of each type (20 pairs + 5 singles + flex = 26 classes)

EM fits everything together; bootstrapping players gives 95% intervals.
A single-type-only model was tried first and failed the fit check (it could not
produce the many one-tricks and spread-out players seen in real data).

Assumptions (see README): one fixed type per player across their recent games; the
chance of getting your primary depends on the primary role, not the secondary; a weak
prior leans q towards ~75%, which also decides the primary/secondary order when a
player's split is near 50/50.

    python -m lol_roles.mixture --min-games 5 --boot 200
"""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations, permutations

import numpy as np
import pandas as pd

from .build_tables import GOLD, ROLE_LABELS, ROLES, SILVER, TIER_ORDER

PAIRS = list(permutations(range(5), 2))
CLASSES = ([("pair", p, s) for p, s in PAIRS]
           + [("single", p, None) for p in range(5)]
           + [("flex", None, None)])
N_CLS = len(CLASSES)
PAIR_IDX = [i for i, c in enumerate(CLASSES) if c[0] == "pair"]
SINGLE_IDX = [i for i, c in enumerate(CLASSES) if c[0] == "single"]
FLEX_IDX = N_CLS - 1

# Priors as pseudo-counts
Q_PRIOR = (6.0, 2.0)     # q  ~ Beta(6, 2), mean 0.75
A_PRIOR = (1.0, 30.0)    # a  ~ Beta(1, 30)
A1_PRIOR = (1.0, 50.0)   # a1 ~ Beta(1, 50)
PHI_PRIOR = 3.0          # phi ~ Dirichlet(3) - keeps flex genuinely spread out
PI_PRIOR = 1.1


def class_probs(q, a, a1, phi) -> np.ndarray:
    """(26, 5) per-game role probabilities for every class."""
    theta = np.zeros((N_CLS, 5))
    for c, (kind, p, s) in enumerate(CLASSES):
        if kind == "pair":
            theta[c] = a / 3
            theta[c, p] = (1 - a) * q[p]
            theta[c, s] = (1 - a) * (1 - q[p])
        elif kind == "single":
            theta[c] = a1 / 4
            theta[c, p] = 1 - a1
        else:
            theta[c] = phi
    return theta


def fit_em(counts: np.ndarray, iters: int = 1000, tol: float = 1e-7, seed: int = 0):
    rng = np.random.default_rng(seed)
    pi = rng.dirichlet(np.ones(N_CLS) * 5)
    q, a, a1, phi = np.full(5, 0.75), 0.03, 0.01, np.full(5, 0.2)
    n_i = counts.sum(1)
    prev = -np.inf
    for _ in range(iters):
        theta = np.clip(class_probs(q, a, a1, phi), 1e-9, 1.0)  # a rate can hit 0 in a resample
        log_r = np.log(np.maximum(pi, 1e-300)) + counts @ np.log(theta).T
        ll = np.logaddexp.reduce(log_r, axis=1)
        r = np.exp(log_r - ll[:, None])

        pi = r.sum(0) + (PI_PRIOR - 1)
        pi /= pi.sum()

        n_prim, n_sec = np.zeros(5), np.zeros(5)
        n_oth = n_pair = 0.0
        for c in PAIR_IDX:
            _, p, s = CLASSES[c]
            n_prim[p] += r[:, c] @ counts[:, p]
            n_sec[p] += r[:, c] @ counts[:, s]
            n_oth += r[:, c] @ (n_i - counts[:, p] - counts[:, s])
            n_pair += r[:, c] @ n_i
        q = (n_prim + Q_PRIOR[0] - 1) / (n_prim + n_sec + sum(Q_PRIOR) - 2)
        a = (n_oth + A_PRIOR[0] - 1) / (n_pair + sum(A_PRIOR) - 2)

        n_off = n_single = 0.0
        for c in SINGLE_IDX:
            p = CLASSES[c][1]
            n_off += r[:, c] @ (n_i - counts[:, p])
            n_single += r[:, c] @ n_i
        a1 = (n_off + A1_PRIOR[0] - 1) / (n_single + sum(A1_PRIOR) - 2)

        phi = r[:, FLEX_IDX] @ counts + (PHI_PRIOR - 1)
        phi /= phi.sum()

        if ll.sum() - prev < tol:
            break
        prev = ll.sum()
    return (pi, q, a, a1, phi), ll.sum()


def fit_best(counts: np.ndarray, restarts: int = 5, seed: int = 0):
    return max((fit_em(counts, seed=seed + k) for k in range(restarts)), key=lambda f: f[1])[0]


def summarise(params) -> dict[str, np.ndarray]:
    pi, q, a, a1, phi = params
    prim, sec, pair_mass, single_mass = np.zeros(5), np.zeros(5), np.zeros(5), np.zeros(5)
    for c in PAIR_IDX:
        _, p, s = CLASSES[c]
        prim[p] += pi[c]
        sec[s] += pi[c]
        pair_mass[p] += pi[c]
    for c in SINGLE_IDX:
        p = CLASSES[c][1]
        prim[p] += pi[c]
        single_mass[p] += pi[c]
    # Blended "if you queue X first, share of games on X", across pair and single players
    get_primary = (pair_mass * (1 - a) * q + single_mass * (1 - a1)) / np.maximum(prim, 1e-12)
    return {
        "primary_share": prim,                       # of all players
        "secondary_share": sec / max(sec.sum(), 1e-12),  # among two-role players
        "get_primary": get_primary,
        "get_primary_two_role": (1 - a) * q,
        "single_of_mains": single_mass / np.maximum(prim, 1e-12),
        "flex_share": np.full(5, pi[FLEX_IDX]),
        "autofill": np.full(5, a),
        "single_autofill": np.full(5, a1),           # off-role rate for one-role players (~ primary + Fill)
        "flex_mix": phi,                             # where spread-out players land (~ queueing Fill)
        "pairs": pi[PAIR_IDX] / pi[PAIR_IDX].sum(),
    }


def load_counts(min_games: int) -> tuple[np.ndarray, np.ndarray]:
    """(players, 5) role counts and each player's tier."""
    games = pd.read_parquet(SILVER / "player_games.parquet")
    counts = (games.pivot_table(index=["puuid", "tier"], columns="team_position",
                                values="match_id", aggfunc="count", fill_value=0)
              .reindex(columns=ROLES, fill_value=0))
    counts = counts[counts.sum(axis=1) >= min_games]
    return counts.to_numpy(dtype=float), counts.index.get_level_values("tier").to_numpy()


def posterior_check(counts: np.ndarray, params, rng, sims: int = 200) -> pd.DataFrame:
    """Compare observed play concentration with what the fitted model would produce."""
    pi = params[0]
    theta = class_probs(*params[1:])
    n = counts.sum(1).astype(int)
    obs = counts.max(1) / n
    sim = []
    for _ in range(sims):
        cls = rng.choice(N_CLS, size=len(n), p=pi)
        draws = np.array([rng.multinomial(k, theta[c]) for k, c in zip(n, cls)])
        sim.append(draws.max(1) / n)
    sim = np.concatenate(sim)
    bins = [0, 0.5, 0.65, 0.8, 0.95, 1.01]
    labels = ["<50%", "50-65%", "65-80%", "80-95%", "95%+"]

    def pct(x):
        binned = pd.Series(pd.cut(x, bins, labels=labels, right=False))
        return (100 * binned.value_counts(normalize=True, sort=False)).reindex(labels).round(1).values

    return pd.DataFrame({"top_role_share": labels, "observed_pct": pct(obs), "model_pct": pct(sim)})


def fit_group(counts: np.ndarray, n_boot: int, seed: int):
    """Point estimate plus a ci(key) function from bootstrapping players."""
    rng = np.random.default_rng(seed)
    params = fit_best(counts, seed=seed)
    point = summarise(params)
    boots = []
    for b in range(n_boot):
        idx = rng.integers(0, len(counts), len(counts))
        boots.append(summarise(fit_best(counts[idx], restarts=2, seed=seed + b)))

    def ci(key):
        arr = np.array([bt[key] for bt in boots])
        return np.percentile(arr, 2.5, axis=0), np.percentile(arr, 97.5, axis=0)

    return params, point, ci


def group_odds(point, ci, counts, labels) -> dict:
    def triple(key):
        lo, hi = ci(key)
        return [{"est": round(float(point[key][i]), 4), "lo": round(float(lo[i]), 4),
                 "hi": round(float(hi[i]), 4)} for i in range(len(point[key]))]

    return {
        "players": int(len(counts)),
        "games": int(counts.sum()),
        "get_primary": triple("get_primary_two_role"),     # two-role players, by primary role
        "autofill": triple("autofill")[0],
        "primary_share": triple("primary_share"),
        "secondary_share": triple("secondary_share"),
        "flex_share": triple("flex_share")[0],
        "single_autofill": triple("single_autofill")[0],  # live_lobby: primary + Fill secondary
        "flex_mix": triple("flex_mix"),                   # live_lobby: Fill as primary, by role
        "pairs": [{"primary": labels[p], "secondary": labels[s], **t}
                  for (p, s), t in zip(PAIRS, triple("pairs"))],
    }


def _fit_combo(counts: np.ndarray, n_boot: int, seed: int, labels: list[str]) -> dict:
    """Worker for one rank combination (top-level so it can run in another process)."""
    _, pt, c = fit_group(counts, n_boot, seed)
    return group_odds(pt, c, counts, labels)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--min-games", type=int, default=5)
    ap.add_argument("--boot", type=int, default=200, help="bootstrap resamples for 95%% intervals")
    ap.add_argument("--min-tier-players", type=int, default=60,
                    help="fit a tier on its own only if it has at least this many players")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--jobs", type=int, default=min(4, max(1, (os.cpu_count() or 2) - 1)),
                    help="processes for fitting rank combinations in parallel (default 4; "
                         "more can exhaust memory, since each process runs its own bootstraps)")
    args = ap.parse_args()

    counts, tiers = load_counts(args.min_games)
    labels = [ROLE_LABELS[r] for r in ROLES]
    params, point, ci = fit_group(counts, args.boot, args.seed)

    def fmt(key, i=0, pt=point, c=ci):
        lo, hi = c(key)
        return f"{100 * pt[key][i]:.0f}% ({100 * lo[i]:.0f}-{100 * hi[i]:.0f})"

    roles_tbl = pd.DataFrame({
        "role": labels,
        "queued_as_primary": [fmt("primary_share", i) for i in range(5)],
        "secondary_among_2role": [fmt("secondary_share", i) for i in range(5)],
        "games_on_it_when_primary": [fmt("get_primary", i) for i in range(5)],
        "mains_who_always_get_it": [fmt("single_of_mains", i) for i in range(5)],
    })
    lo, hi = ci("pairs")
    pairs_tbl = pd.DataFrame({
        "primary": [labels[p] for p, _ in PAIRS],
        "secondary": [labels[s] for _, s in PAIRS],
        "pct_of_2role_players": (100 * point["pairs"]).round(1),
        "ci_low": (100 * lo).round(1),
        "ci_high": (100 * hi).round(1),
    }).sort_values("pct_of_2role_players", ascending=False)
    check = posterior_check(counts, params, np.random.default_rng(args.seed))

    # Fit every combination of eligible tiers (Silver, Silver+Gold, Gold+Diamond, ...) so the page
    # can let people pick several ranks. Each combination is fitted on its own pooled players.
    eligible = [t for t in TIER_ORDER if (tiers == t).sum() >= args.min_tier_players]
    all_tiers = sorted(set(tiers.tolist()), key=TIER_ORDER.index)
    groups = [{"key": "ALL", "label": "All tiers", "tiers": eligible, **group_odds(point, ci, counts, labels)}]
    combos = [list(c) for k in range(1, len(eligible) + 1) for c in combinations(eligible, k)]
    if eligible == all_tiers:
        combos = [c for c in combos if len(c) < len(eligible)]  # the full set is the "All tiers" fit
    jobs = [(counts[np.isin(tiers, c)], args.boot, args.seed, labels) for c in combos]
    print(f"Fitting {len(combos)} rank combinations on {args.jobs} processes...")
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        fits = list(pool.map(_fit_combo, *zip(*jobs))) if jobs else []
    tier_rows = []
    for c, odds_c in zip(combos, fits):
        groups.append({"key": "+".join(c), "label": " + ".join(t.title() for t in c), "tiers": c, **odds_c})
        if len(c) == 1:
            tier_rows.append({"tier": c[0].title(), "players": odds_c["players"],
                              **{lab: "{:.0f}% ({:.0f}-{:.0f})".format(*(100 * g[k] for k in ("est", "lo", "hi")))
                                 for lab, g in zip(labels, odds_c["get_primary"])}})

    games = pd.read_parquet(SILVER / "player_games.parquet")
    odds = {
        "roles": labels,
        "platform": sorted(games.platform.unique().tolist()),
        "patches": [games.patch.min(), games.patch.max()],
        "date_range": [str(games.game_start.min().date()), str(games.game_start.max().date())],
        "groups": groups,
    }

    GOLD.mkdir(parents=True, exist_ok=True)
    (GOLD / "model_odds.json").write_text(json.dumps(odds, indent=1), encoding="utf-8")
    roles_tbl.to_csv(GOLD / "model_roles.csv", index=False)
    pairs_tbl.to_csv(GOLD / "model_pairs.csv", index=False)
    check.to_csv(GOLD / "model_fit_check.csv", index=False)

    print(f"{len(counts)} players, {int(counts.sum())} games. Estimates with 95% intervals:\n")
    print(roles_tbl.to_string(index=False))
    print(f"\nFlex / spread-out players: {fmt('flex_share')} of all players (not counted in primary shares)")
    print(f"Autofill rate for two-role players: {fmt('autofill')} of games")
    print("\nMost common queue pairs (two-role players):")
    print(pairs_tbl.head(8).to_string(index=False))
    print("\nFit check - share of players whose top role is X% of their games:")
    print(check.to_string(index=False))
    if tier_rows:
        print("\nGames on your primary (two-role players), by tier:")
        print(pd.DataFrame(tier_rows).to_string(index=False))
    else:
        print(f"\nNo tier has {args.min_tier_players}+ players yet - per-tier fits skipped.")


if __name__ == "__main__":
    main()
