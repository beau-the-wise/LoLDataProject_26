"""Enter SkillCapped's tier changes from a video, with champion names checked against Riot's list.

    python -m lol_roles.sc_tiers 26.25 "jungle Kindred A" "bot Kai'Sa C"   # set tiers (new patch carries forward)
    python -m lol_roles.sc_tiers 26.25                                     # list that patch's tiers
    python -m lol_roles.sc_tiers 26.25 --remove "top Darius"               # drop a row (falls back to data tier)
    python -m lol_roles.sc_tiers --videos                                  # SkillCapped's latest tier-list videos

Each change is "role champion tier":
  role   top, jungle (jg), mid, bot (adc), support (sup)
  tier   OP, S, A, B, C or D
  champion  any spelling close to the client's name: kaisa, chogath, mundo and wukong all work.
The first time you enter a patch that isn't in the file yet, every tier from the newest earlier patch is copied
forward, so you only type what moved. Writes lol_roles/skillcapped_tiers.csv; then run champ_map or patch_update.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
from datetime import date
from pathlib import Path

import pandas as pd
import requests

from .my_comps import BRONZE

HERE = Path(__file__).resolve().parent
SC_CSV = HERE / "skillcapped_tiers.csv"
TIERS = ["OP", "S", "A", "B", "C", "D"]
ROLE_ALIASES = {"top": "TOP", "jungle": "JUNGLE", "jg": "JUNGLE", "jng": "JUNGLE", "jgl": "JUNGLE",
                "mid": "MIDDLE", "middle": "MIDDLE", "bot": "BOTTOM", "bottom": "BOTTOM", "adc": "BOTTOM",
                "support": "UTILITY", "sup": "UTILITY", "supp": "UTILITY", "utility": "UTILITY"}
NICKNAMES = {"mundo": "Dr. Mundo", "tf": "Twisted Fate", "mf": "Miss Fortune", "j4": "Jarvan IV", "asol": "Aurelion Sol",
             "kog": "Kog'Maw", "cho": "Cho'Gath", "voli": "Volibear", "yi": "Master Yi", "lb": "LeBlanc",
             "naut": "Nautilus", "blitz": "Blitzcrank", "velkoz": "Vel'Koz", "kha": "Kha'Zix", "monkeyking": "Wukong"}
CHANNEL_ID = "UCFl1mGlf5j0Qno1Kxnyv6FA"   # Skill Capped Challenger LoL Guides (youtube.com/@skillcapped)
FEED = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
HEADER = """# SkillCapped solo-queue tier list: the source of truth for the champion map (champ_map.py).
# Edit with: python -m lol_roles.sc_tiers <patch> "role champion tier" ...   (see HOW_TO_USE.md)
# patch: in-game patch (26.24). role: TOP, JUNGLE, MIDDLE, BOTTOM or UTILITY. tier: OP, S, A, B, C or D.
# champion: the client's name (Miss Fortune, Cho'Gath). updated: date of the video the tier came from.
# A new patch starts as a copy of the previous one. Champions not listed get a data tier from the crawl.
"""


def patch_key(p: str) -> tuple[int, int]:
    a, b = str(p).split(".")[:2]
    return int(a), int(b)


def champion_names() -> list[str]:
    path = sorted((BRONZE / "ddragon").glob("*/champion.json"), key=lambda p: [int(x) for x in p.parent.name.split(".")])[-1]
    raw = json.loads(path.read_text(encoding="utf-8"))["data"]
    return sorted({c["name"] for c in raw.values()})


def norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", s.lower())


def resolve(name: str, names: list[str]) -> str:
    by_norm = {norm(n): n for n in names}
    k = norm(name)
    if k in by_norm:
        return by_norm[k]
    if k in NICKNAMES:
        return NICKNAMES[k]
    starts = [n for nk, n in by_norm.items() if nk.startswith(k)] if len(k) >= 3 else []
    if len(starts) == 1:
        return starts[0]
    close = difflib.get_close_matches(k, list(by_norm), n=3, cutoff=0.75)
    if len(close) == 1 or (close and difflib.SequenceMatcher(None, k, close[0]).ratio() >= 0.88):
        return by_norm[close[0]]
    hint = ", ".join(by_norm[c] for c in close) or "no close match"
    raise SystemExit(f'Unknown champion "{name}" (did you mean: {hint}?)')


def parse_change(text: str, names: list[str], want_tier: bool = True) -> tuple[str, str, str | None]:
    parts = text.split()
    if len(parts) < (3 if want_tier else 2):
        raise SystemExit(f'"{text}": write it as "role champion tier", e.g. "jungle Kindred A"')
    role = ROLE_ALIASES.get(parts[0].lower())
    if not role:
        raise SystemExit(f'"{text}": unknown role "{parts[0]}" (use top, jungle, mid, bot or support)')
    tier = None
    champ_words = parts[1:]
    if want_tier:
        tier = parts[-1].upper()
        if tier not in TIERS:
            raise SystemExit(f'"{text}": unknown tier "{parts[-1]}" (use {", ".join(TIERS)})')
        champ_words = parts[1:-1]
    typed = " ".join(champ_words)
    champ = resolve(typed, names)
    if norm(typed) != norm(champ):
        print(f'  (read "{typed}" as {champ})')
    return role, champ, tier


def load() -> pd.DataFrame:
    if not SC_CSV.exists():
        return pd.DataFrame(columns=["patch", "role", "champion", "tier", "updated"])
    df = pd.read_csv(SC_CSV, comment="#", dtype=str)
    if "updated" not in df:
        df["updated"] = ""
    return df.fillna("")


def save(df: pd.DataFrame) -> None:
    order = {r: i for i, r in enumerate(["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"])}
    df = df.assign(_p=df["patch"].map(patch_key), _r=df["role"].map(order), _t=df["tier"].map(TIERS.index))
    df = df.sort_values(["_p", "_r", "_t", "champion"]).drop(columns=["_p", "_r", "_t"])
    SC_CSV.write_text(HEADER + df.to_csv(index=False, lineterminator="\n"), encoding="utf-8")


def show(df: pd.DataFrame, patch: str) -> None:
    rows = df[df["patch"] == patch]
    if rows.empty:
        print(f"No tiers for {patch} yet.")
        return
    print(f"SkillCapped tiers for {patch} ({len(rows)} rows):")
    for role in ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]:
        r = rows[rows["role"] == role]
        line = "  ".join(f"{t}: {', '.join(r[r['tier'] == t]['champion'])}" for t in TIERS if (r["tier"] == t).any())
        print(f"  {role:8} {line}")


def latest_videos(n: int = 5) -> list[tuple[str, str, str]]:
    """(published date, title, url) of SkillCapped's newest tier-list videos, from their public YouTube feed."""
    xml = requests.get(FEED, timeout=30).text
    out = []
    for vid, title, pub in re.findall(r"<entry>.*?<yt:videoId>(.*?)</yt:videoId>.*?<title>(.*?)</title>.*?"
                                      r"<published>(.*?)</published>", xml, re.S):
        if re.search(r"tier list", title, re.I):
            out.append((pub[:10], title.replace("&amp;", "&"), f"https://www.youtube.com/watch?v={vid}"))
    return out[:n]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("patch", nargs="?", help="in-game patch, e.g. 26.25")
    ap.add_argument("changes", nargs="*", help='"role champion tier", e.g. "jungle Kindred A"')
    ap.add_argument("--remove", nargs="+", default=[], metavar='"role champion"', help="drop rows")
    ap.add_argument("--date", default=date.today().isoformat(), help="video date for the updated column (default today)")
    ap.add_argument("--videos", action="store_true", help="list SkillCapped's latest tier-list videos")
    a = ap.parse_args()

    if a.videos:
        for d, t, u in latest_videos():
            print(f"{d}  {t}\n            {u}")
        return
    df = load()
    if not a.patch:
        a.patch = max(df["patch"], key=patch_key) if len(df) else None
        if not a.patch:
            raise SystemExit("No tiers yet: give a patch, e.g. python -m lol_roles.sc_tiers 26.25 \"top Ornn OP\"")
    if not re.fullmatch(r"\d+\.\d+", a.patch):
        raise SystemExit(f'Patch "{a.patch}" should look like 26.25')
    if not a.changes and not a.remove:
        show(df, a.patch)
        return

    names = champion_names()
    if not (df["patch"] == a.patch).any():
        # never across seasons: new items and runes make last season's tiers a poor starting point
        earlier = [p for p in df["patch"].unique() if patch_key(p) < patch_key(a.patch)
                   and patch_key(p)[0] == patch_key(a.patch)[0]]
        if earlier:
            prev = max(earlier, key=patch_key)
            carried = df[df["patch"] == prev].assign(patch=a.patch)
            df = pd.concat([df, carried], ignore_index=True)
            print(f"New patch {a.patch}: carried forward {len(carried)} tiers from {prev}.")
    for text in a.remove:
        role, champ, _ = parse_change(text, names, want_tier=False)
        hit = (df["patch"] == a.patch) & (df["role"] == role) & (df["champion"] == champ)
        print(f"  removed {role} {champ}" if hit.any() else f"  {role} {champ} wasn't listed for {a.patch}")
        df = df[~hit]
    for text in a.changes:
        role, champ, tier = parse_change(text, names)
        hit = (df["patch"] == a.patch) & (df["role"] == role) & (df["champion"] == champ)
        if hit.any():
            old = df.loc[hit, "tier"].iloc[0]
            df.loc[hit, ["tier", "updated"]] = [tier, a.date]
            print(f"  {role:8} {champ}: {old} -> {tier}" if old != tier else f"  {role:8} {champ}: {tier} (unchanged)")
        else:
            df = pd.concat([df, pd.DataFrame([{"patch": a.patch, "role": role, "champion": champ, "tier": tier,
                                                "updated": a.date}])], ignore_index=True)
            print(f"  {role:8} {champ}: new, {tier}")
    save(df)
    print(f"Saved {SC_CSV.name}. Rebuild with: python -m lol_roles.champ_map  (or patch_update --no-collect)")


if __name__ == "__main__":
    main()
