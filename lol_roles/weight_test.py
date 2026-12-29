"""Should newer patches or your newer games count more, and is a tier worth its points? Tested on unseen games.

    python -m lol_roles.weight_test              # about a minute; reads local data, changes nothing

Ladder: for each past patch, champion strength is built from earlier patches plus the first 20% of that patch's games,
then predicts who wins the rest (one prediction a match: the ten champions' strengths). Giving old patches less weight
also leaves fewer games, which makes predictions more cautious, and that alone improves the score. So each decay gets
its own best shrinkage K, chosen on the earlier test patches, and the later ones decide.
Tiers: how many win-rate points one tier step is really worth on the ladder, next to the TIER_STEP points the score gives it.
Data tiers are built from earlier patches and checked on the next one. SkillCapped's tiers are checked only on the patch
they were made for: older lists weren't kept, and today's tiers must not be put on old games.
You: each game is predicted from your earlier games on that champion and role, with your edge measured as personal_edge
does. Fading weights a game's result and its ladder baseline together, so a buff isn't counted twice: the baseline handles
the champion changing, the fading handles you changing. How your record should trade off against SkillCapped's tiers can't
be tested on your own games until there are tiers for a few hundred of them.
Ranges are 95% bootstraps (over matches; over days for your games). Adopt a change only if its range is above 0.
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from .champ_map import DATA_CUTS, K_BASE, ROLES, TIER_MIN_GAMES, TIER_STEP, client_patch, load_sc, patch_key, season, shrink
from .my_comps import SILVER, load_ddragon
from .personal_edge import FADE_PATCHES, FADE_SEASON, K_ME, PATCHES_A_YEAR, WINDOW, own_match_ids, with_expected

SEEN = 0.2                      # share of the test patch already crawled when you'd be drafting on it
MIN_MATCHES = 500               # a crawl patch needs this many matches to be used
DECAYS, KS = [1.0, 0.8, 0.65, 0.5, 0.35], [K_BASE, 300, 600, 1200, 2400]
MIN_BEFORE = 150                # your first games only train
EDGE_KS = [10, K_ME, 50, 100]
# name -> (a game counts half after this many patches, extra factor per season change)
FADES = {"no fading": (None, 1.0), "half after 12 patches": (12, 1.0), "half after 6 patches": (6, 1.0),
         "half after 3 patches": (3, 1.0), "last season x0.5": (None, 0.5), "12 patches, last season x0.5": (12, 0.5),
         "6 patches, last season x0.5": (6, 0.5)}


def boot(gain: np.ndarray, groups=None) -> str:
    """Mean gain per 1,000 games and its 95% range."""
    rng = np.random.default_rng(0)
    s = pd.Series(gain).groupby(np.arange(len(gain)) if groups is None else groups).agg(["sum", "size"]).to_numpy()
    b = [np.divide(*s[rng.integers(0, len(s), len(s))].sum(axis=0)) * 1000 for _ in range(1000)]
    return f"{gain.mean() * 1000:+.2f} (95% {np.percentile(b, 2.5):+.2f} to {np.percentile(b, 97.5):+.2f})"


def ladder_picks() -> pd.DataFrame:
    p = pd.read_parquet(SILVER / "draft_picks.parquet")
    p = p[p["queue"].eq(420) & p["position"].isin(ROLES) & ~p["match_id"].isin(own_match_ids())]
    n = p.groupby("patch")["match_id"].nunique()
    patches = sorted(n[n >= MIN_MATCHES].index, key=patch_key)
    p = p[p["patch"].isin(patches)]
    return p.assign(win=p["win"].astype(int), pi=p["patch"].map(patches.index).astype(int),
                    key=p["position"] + "|" + p["champion_id"].astype(str))


def fold(p: pd.DataFrame, t: int) -> dict[tuple, np.ndarray]:
    """(decay, K) -> log loss of each held-out match on patch number t."""
    cur = p[p["pi"] == t]
    ids = cur.drop_duplicates("match_id").sort_values("game_start")["match_id"]
    early = cur["match_id"].isin(set(ids[:int(len(ids) * SEEN)]))
    train = pd.concat([p[(p["pi"] < t) & (p["pi"] > t - WINDOW)], cur[early]])
    test = cur[~early]
    cells = train.groupby(["key", "pi"])["win"].agg(["size", "sum"]).reset_index()
    won = test[test["team_id"] == 100].groupby("match_id")["win"].first()
    out = {}
    for d in DECAYS:
        w = d ** (t - cells["pi"])
        g = pd.DataFrame({"n": w * cells["size"], "w": w * cells["sum"]}).groupby(cells["key"]).sum()
        for k in KS:
            v = test["key"].map((g["w"] + k * 0.5) / (g["n"] + k)).astype(float).fillna(0.5) - 0.5
            diff = v.where(test["team_id"] == 100, -v).groupby(test["match_id"]).sum()
            pr = (0.5 + diff.reindex(won.index)).clip(0.05, 0.95)
            out[d, k] = -np.log(np.where(won == 1, pr, 1 - pr))
    return out


def ladder_test() -> None:
    p = ladder_picks()
    names = [client_patch(x) for x in sorted(p["patch"].unique(), key=patch_key)]
    tests = list(range(WINDOW - 1, len(names)))
    if len(tests) < 4:
        print("Ladder: not enough crawled patches yet.")
        return
    folds, cut = [fold(p, t) for t in tests], len(tests) - 3
    join = lambda fs, c: np.concatenate([f[c] for f in fs])
    best = {d: min(KS, key=lambda k: join(folds[:cut], (d, k)).mean()) for d in DECAYS}
    late = {d: join(folds[cut:], (d, best[d])) for d in DECAYS}
    now = join(folds[cut:], (1.0, K_BASE))
    print(f"Ladder: K chosen on {names[tests[0]]}-{names[tests[cut - 1]]}, judged on {names[tests[cut]]}-{names[-1]} "
          f"({len(now):,} matches). Gain in log loss per 1,000 matches, + is better:")
    for d in DECAYS[1:]:
        print(f"  each patch back counts x{d:<4} (K {best[d]:>4}) vs equal weights (K {best[1.0]}): {boot(late[1.0] - late[d])}")
    print(f"  equal weights: K {best[1.0]} vs today's K {K_BASE}: {boot(now - late[1.0])}")


def tier_step(t: pd.DataFrame) -> str:
    """Win-rate points per tier step (a straight line through all picks), with its 95% range."""
    y = t["win"] * 100.0
    g = pd.DataFrame({"n": 1.0, "x": t["x"], "y": y, "xy": t["x"] * y, "xx": t["x"] ** 2}).groupby(t["match_id"]).sum().to_numpy()
    f = lambda s: (s[0] * s[3] - s[1] * s[2]) / (s[0] * s[4] - s[1] ** 2)
    rng = np.random.default_rng(0)
    b = [f(g[rng.integers(0, len(g), len(g))].sum(axis=0)) for _ in range(500)]
    return f"{f(g.sum(axis=0)):+.2f} (95% {np.percentile(b, 2.5):+.2f} to {np.percentile(b, 97.5):+.2f}), {len(t):,} picks"


def tier_test() -> None:
    from .live_lobby import TIER_PTS   # lazy: live_lobby is heavy
    p = ladder_picks()
    names = {i: v["name"] for i, v in load_ddragon().items()}
    p["name"] = p["champion_id"].map(names)
    parts = []
    for t in range(WINDOW - 1, p["pi"].max() + 1):
        g = p[(p["pi"] < t) & (p["pi"] >= t - WINDOW)].groupby("key").agg(n=("win", "size"), w=("win", "sum"), role=("position", "first"))
        g = g[g["n"] >= TIER_MIN_GAMES]
        pct = shrink(g["w"], g["n"], 0.5, K_BASE).groupby(g["role"]).rank(ascending=False, pct=True)
        x = pct.map(lambda q: TIER_PTS[next((tier for cut, tier in DATA_CUTS if q <= cut), "D")])
        parts.append(p[p["pi"] == t].assign(x=lambda d: d["key"].map(x)).dropna(subset=["x"]))
    print(f"\nTiers: win-rate points one tier step was worth on the ladder (the score gives {TIER_STEP:g}):")
    if parts:
        print(f"  data tiers, on the next patch:  {tier_step(pd.concat(parts))}")
    patch, sc = load_sc()
    if sc:
        c = p[p["patch"].map(client_patch) == patch]
        c = c.assign(x=[TIER_PTS.get(sc.get(k)) for k in zip(c["position"], c["name"])]).dropna(subset=["x"])
        if len(c) >= 500:
            print(f"  SkillCapped's tiers, on {patch}: {tier_step(c)}")


def personal_test(label: str) -> None:
    path = SILVER / "players" / label / "my_games.parquet"
    if not path.exists():
        return
    g = with_expected(pd.read_parquet(path))
    g = g.assign(win=g["win"].astype(int), no=g["match_id"].str.split("_").str[1].astype("int64"), sea=g["patch"].map(season),
                 pi=[season(q) * PATCHES_A_YEAR + patch_key(q)[1] for q in g["patch"]]).sort_values("no").reset_index(drop=True)
    g["resid"] = g["win"] - g["expected"]
    if len(g) < MIN_BEFORE * 2:
        print("\nYou: not enough games yet.")
        return
    by = {k: x for k, x in g.groupby(["champion", "position"])}
    test, before = g.iloc[MIN_BEFORE:], []
    for r in test.itertuples():
        x = by[(r.champion, r.position)]
        x = x[x["no"] < r.no]
        before.append((r.pi - x["pi"].to_numpy(), r.sea - x["sea"].to_numpy(), x["resid"].to_numpy()))

    def err(k: float, half: float | None, across: float) -> np.ndarray:
        e = []
        for patches, seasons, resid in before:
            w = across ** seasons * (0.5 ** (patches / half) if half else 1.0)
            e.append((w * resid).sum() / ((w * np.ones(len(resid))).sum() + k))
        return (test["win"].to_numpy() - (test["expected"].to_numpy() + np.asarray(e))) ** 2

    days = test["game_date"].astype(str).to_numpy()
    base = err(K_ME, FADE_PATCHES, FADE_SEASON)
    print(f"\nYou: {len(test)} games predicted, each from the games before it. Gain in squared error per 1,000 games over "
          f"today's edge (K {K_ME}, half after {FADE_PATCHES} patches, last season x{FADE_SEASON:g}).\nA lower K trusts your record more:")
    for name, fade in FADES.items():
        for k in EDGE_KS:
            if (k, *fade) != (K_ME, FADE_PATCHES, FADE_SEASON):
                print(f"  {name:<29} K {k:>3}: {boot(base - err(k, *fade), days)}")
    print(f"  no personal edge at all            : {boot(base - err(1e9, None, 1.0), days)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me")
    a = ap.parse_args()
    ladder_test()
    tier_test()
    personal_test(a.label)
