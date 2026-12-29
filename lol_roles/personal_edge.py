"""Your edge on a champion: how much more you win than the ladder did with it, on the patch you played it.

One set of functions for every tool that scores your record (live champ select, pool review, lobby rubric, champion
map, team prep), so they agree:

    expected   for each of your games, the champion's shrunk ladder win rate in that role as it stood on that game's
               patch: the same formula champ_map uses for "strength" (newest WINDOW ladder patches up to that patch,
               same season, shrunk towards 50% by K_BASE games).
    weight     how much the game still counts: half after FADE_PATCHES patches, and FADE_SEASON again for every season
               change since. It weights the win and its expected win rate together.
    edge       (your wins - the wins expected) / (your games + K_ME), all three weighted, then added to the champion's
               CURRENT strength.

Why: comparing old games with today's strength made a buff look like you got worse (your record stayed put while
the bar moved). Past patches never change, so a buff or nerf now moves the champion's patch points and not your edge.

Patches with little or no ladder data: the shrinkage handles it, so with no ladder games the bar is simply 50%. The
crawl starts at 26.15, so every older game is judged against 50%. Later patches are not used as a stand-in: they
would let today's changes leak into old games, and pooled win rates from other patches predicted held-out games
worse than 50% did (one-off check, 2026-12-28).

Your own games (any label under data/silver/players) are left out of the ladder. draft_picks holds them too, and
before 26.15 it holds nothing else, so they would be judged against themselves.
The bar handles the champion changing; the fading handles you and the way it is played changing. Neither does the
other's job, so a buff isn't counted twice.
"""
from __future__ import annotations

import pandas as pd

from .champ_map import K_BASE, ROLES, current_patch, patch_key, season, shrink
from .my_comps import SILVER, load_ddragon

K_ME = 25     # games' worth of weight on "you're as good on it as the ladder"
WINDOW = 4    # ladder patches per estimate, as champ_map's --patches default
# Judgement calls (chosen 2026-12-28): on 493 of my games no fading speed was clearly better or worse than none
# (weight_test). Set FADE_PATCHES = None and FADE_SEASON = 1.0 to count every game the same.
FADE_PATCHES = 12       # a game counts half after this many patches (about six months)
FADE_SEASON = 0.5       # and this much again for each season change
PATCHES_A_YEAR = 24     # to count patches across a season change

Counts = dict[tuple[str, str], dict[str, tuple[int, int]]]   # (role, champion) -> patch -> (games, wins)


def edge(wins: float, games: float, expected: float) -> float:
    """Shrunk edge as a win-rate difference. expected = the sum of `expected` over those games."""
    return (wins - expected) / (games + K_ME)


def fade(patch: str, now: str) -> float:
    """How much a game from `patch` counts on patch `now`: 1 = fully."""
    index = lambda p: season(p) * PATCHES_A_YEAR + patch_key(p)[1]
    age = max(0, index(now) - index(patch))
    return FADE_SEASON ** max(0, season(now) - season(patch)) * (0.5 ** (age / FADE_PATCHES) if FADE_PATCHES else 1.0)


def record(rows: pd.DataFrame) -> tuple[float, float, float]:
    """Faded (wins, games, expected wins) of with_expected rows, in edge()'s order: edge(*record(rows))."""
    w = rows["weight"]
    return float((w * rows["win"].astype(int)).sum()), float(w.sum()), float((w * rows["expected"]).sum())


def ladder_counts(picks: pd.DataFrame, own: set[str] = frozenset()) -> tuple[Counts, list[str]]:
    """Games and wins per role, champion and patch, plus the patches covered. picks needs a `name` column."""
    p = picks[picks["position"].isin(ROLES) & ~picks["match_id"].isin(own)]
    out: Counts = {}
    for (role, name, patch), w in p.groupby(["position", "name", "patch"])["win"]:
        out.setdefault((role, name), {})[patch] = (len(w), int(w.sum()))
    return out, sorted(p["patch"].unique(), key=patch_key)


def strength_on(counts: Counts, patches: list[str], role: str, champion: str, patch: str) -> float:
    """The champion's shrunk ladder win rate in the role as it stood on `patch`. Never looks at later patches."""
    window = [q for q in patches if season(q) == season(patch) and patch_key(q) <= patch_key(patch)][-WINDOW:]
    by_patch = counts.get((role, champion), {})
    cells = [by_patch[q] for q in window if q in by_patch]
    return shrink(sum(w for _, w in cells), sum(n for n, _ in cells), 0.5, K_BASE)


def own_match_ids() -> set[str]:
    ids: set[str] = set()
    for f in [SILVER / "my_games.parquet", *(SILVER / "players").glob("*/my_games.parquet")]:
        if f.exists():
            ids |= set(pd.read_parquet(f, columns=["match_id"])["match_id"])
    return ids


def load_ladder() -> tuple[Counts, list[str]]:
    path = SILVER / "draft_picks.parquet"
    if not path.exists():
        return {}, []
    picks = pd.read_parquet(path, columns=["match_id", "patch", "queue", "position", "champion", "champion_id", "win"])
    names = {i: v["name"] for i, v in load_ddragon().items()}
    picks = picks[picks["queue"].eq(420)]
    return ladder_counts(picks.assign(name=picks["champion_id"].map(names).fillna(picks["champion"])), own_match_ids())


def with_expected(games: pd.DataFrame, ladder: tuple[Counts, list[str]] | None = None, now: str | None = None) -> pd.DataFrame:
    """A copy of my_games rows (position, champion, patch) with each game's `expected` win rate and `weight`.
    now = the patch you're scoring for (default: the live one)."""
    now = now or current_patch()
    weights = {p: fade(p, now) for p in games["patch"].unique()}
    counts, patches = load_ladder() if ladder is None else ladder
    seen: dict[tuple, float] = {}
    for k in set(zip(games["position"], games["champion"], games["patch"])):
        seen[k] = strength_on(counts, patches, *k)
    return games.assign(expected=[seen[k] for k in zip(games["position"], games["champion"], games["patch"])],
                        weight=[weights[p] for p in games["patch"]])
