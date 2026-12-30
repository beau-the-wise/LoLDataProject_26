"""Team-comp traits vs win rate: how a finished team's makeup moves its chance to win, from the ladder crawl.

    python -m lol_roles.comp_traits                 # newest 3 crawl patches -> data/gold/comp_traits.json + .html
    python -m lol_roles.comp_traits --patches 4
    python -m lol_roles.comp_traits --page-only     # redraw the page from the saved numbers; live champ select is untouched

Also the five team identities (Plan: dive, poke & siege, protect the carry, teamfight, split push); live champ
select reads their rows from data/gold/comp_traits.json to score picks that build towards (or over-stack) a plan.
For each trait (AP damage, AD damage, frontline, healing, mobility, hard CC, poke, shields, ranged, stealth) it
counts how many of a team's 5 champions have it and gives the team win rate at each count, with a 95% interval.
Trait lists below are hand-made from champion kits (Data Dragon has no such tags): a champion is in a list when
that trait is a main part of its kit. They are judgement calls; edit them and re-run.

Read it as association, not proof: a 4-healer team might lose for reasons that come with picking 4 healers.
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .champ_map import ROLES, champ_info, client_patch, is_front, patch_key
from .my_comps import GOLD, SILVER, load_ddragon
from .pool_art import Art

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "comp_traits_template.html"
ROLE_PICKS = 100   # combinations: a champion counts as a real choice in a role from this many picks there

HEALING = {"Soraka", "Yuumi", "Sona", "Nami", "Seraphine", "Milio", "Senna", "Rakan", "Taric", "Alistar", "Aatrox",
           "Warwick", "Vladimir", "Swain", "Dr. Mundo", "Sylas", "Fiddlesticks", "Briar", "Olaf", "Illaoi", "Trundle",
           "Volibear", "Nasus", "Maokai", "Zac", "Gwen", "Samira", "Kayn", "Fiora", "Tahm Kench", "Mordekaiser",
           "Kindred", "Nidalee", "Ekko", "Gragas", "Viego", "Bel'Veth", "Renekton", "Yone", "Darius"}
MOBILITY = {"Ahri", "Akali", "Akshan", "Ambessa", "Aurora", "Bel'Veth", "Briar", "Camille", "Diana", "Ekko",
            "Evelynn", "Ezreal", "Fiora", "Fizz", "Graves", "Gwen", "Hecarim", "Irelia", "Jax", "Kai'Sa", "Kalista",
            "Kassadin", "Katarina", "Kayn", "Kha'Zix", "Kindred", "Kled", "LeBlanc", "Lee Sin", "Lillia", "Lucian",
            "Master Yi", "Naafiri", "Nidalee", "Nilah", "Nocturne", "Pyke", "Qiyana", "Quinn", "Rakan", "Rengar",
            "Riven", "Samira", "Shaco", "Sylas", "Talon", "Tristana", "Tryndamere", "Vayne", "Vi", "Viego", "Wukong",
            "Xin Zhao", "Yasuo", "Yone", "Zed", "Zeri", "Zac", "Udyr", "Rammus", "Hwei", "Smolder"} - {"Hwei", "Smolder"}
HARD_CC = {"Leona", "Nautilus", "Alistar", "Rell", "Rakan", "Amumu", "Malphite", "Sejuani", "Zac", "Ornn", "Maokai",
           "Sion", "Jarvan IV", "Vi", "Wukong", "Galio", "Thresh", "Blitzcrank", "Pyke", "Annie", "Lissandra",
           "Ashe", "Varus", "Neeko", "Seraphine", "Kennen", "Orianna", "Diana", "Gragas", "Poppy", "Rammus",
           "Skarner", "Zyra", "Fiddlesticks", "Hecarim", "Nocturne", "Braum", "Morgana", "Lux", "Cho'Gath",
           "Warwick", "Lee Sin", "Sona", "Taric", "Twisted Fate", "Yasuo", "Yone", "Zilean", "Veigar", "Swain"}
POKE = {"Xerath", "Vel'Koz", "Ziggs", "Lux", "Jayce", "Varus", "Ezreal", "Zoe", "Hwei", "Nidalee", "Karma",
        "Caitlyn", "Jhin", "Kog'Maw", "Corki", "Mel", "Smolder", "Brand", "Syndra", "Viktor", "Heimerdinger",
        "Teemo", "Gangplank", "Kennen", "Aurelion Sol", "Lissandra", "Anivia", "Malzahar", "Cassiopeia", "Taliyah"}
SHIELDS = {"Lulu", "Janna", "Karma", "Milio", "Seraphine", "Yuumi", "Sona", "Nami", "Renata Glasc", "Ivern",
           "Orianna", "Lux", "Morgana", "Taric", "Braum", "Shen", "Rakan", "Senna", "Soraka"}
STEALTH = {"Evelynn", "Twitch", "Shaco", "Rengar", "Kha'Zix", "Akali", "Pyke", "Talon", "Wukong", "Vayne", "Senna",
           "Teemo", "Qiyana", "LeBlanc"}

# Team identities: the game plan a comp is built around. A champion can fit more than one.
IDENTITIES = {
    "dive": ("Dive", "jump on the backline and fight fast (run-and-gun)",
             {"Vi", "Jarvan IV", "Xin Zhao", "Hecarim", "Camille", "Irelia", "Diana", "Akali", "Kha'Zix", "Rengar",
              "Nocturne", "Lee Sin", "Wukong", "Ekko", "Fizz", "Kassadin", "Katarina", "Talon", "Zed", "Qiyana",
              "Rell", "Leona", "Nautilus", "Alistar", "Rakan", "Pyke", "Briar", "Bel'Veth", "Kayn", "Viego",
              "Samira", "Nilah", "Kai'Sa", "Yone", "Yasuo", "Sejuani", "Zac", "Renekton", "Aatrox", "Ambessa",
              "Naafiri", "Elise", "Pantheon", "Kled", "Warwick", "Volibear", "Skarner", "Poppy"}),
    "poke": ("Poke & siege", "chip them down from range, then take objectives", POKE),
    "protect": ("Protect the carry", "front-to-back: peel for a scaling carry",
                {"Lulu", "Janna", "Milio", "Yuumi", "Karma", "Nami", "Sona", "Soraka", "Braum", "Taric",
                 "Renata Glasc", "Ivern", "Orianna", "Tahm Kench", "Jinx", "Kog'Maw", "Twitch", "Vayne", "Aphelios",
                 "Zeri", "Kayle", "Smolder", "Yunara", "Shen", "Galio", "Zilean"}),
    "teamfight": ("Teamfight", "big area CC and damage in a 5v5",
                  {"Malphite", "Amumu", "Orianna", "Miss Fortune", "Seraphine", "Rumble", "Kennen", "Sejuani", "Zac",
                   "Galio", "Wukong", "Yasuo", "Jarvan IV", "Diana", "Neeko", "Fiddlesticks", "Annie", "Lissandra",
                   "Ornn", "Rell", "Leona", "Sona", "Karthus", "Brand", "Zyra", "Gragas", "Maokai", "Swain",
                   "Vladimir", "Morgana", "Cho'Gath", "Sion", "Mel", "Hwei", "Aurora"}),
    "split": ("Split push", "one side lane pulls them apart while four group",
              {"Fiora", "Jax", "Tryndamere", "Camille", "Yorick", "Nasus", "Trundle", "Gwen", "Shen", "Quinn",
               "Kayle", "Udyr", "Master Yi", "Gangplank", "Riven", "Teemo", "Singed", "Sion", "Illaoi", "Olaf"}),
}

TRAITS = {   # key -> (label, short explanation, test on the champion's name and its Data Dragon info)
    "ap": ("AP damage", "champions dealing mostly magic damage", lambda n, d: d.get("dmg") == "AP"),
    "ad": ("AD damage", "champions dealing mostly physical damage", lambda n, d: d.get("dmg") == "AD"),
    "front": ("Frontline", "tanks and bruisers (fighters)", lambda n, d: is_front(d)),
    "healing": ("Healing", "real healing or lifesteal in the kit", lambda n, d: n in HEALING),
    "mobility": ("Mobility", "several dashes or blinks (run-and-gun)", lambda n, d: n in MOBILITY),
    "hard_cc": ("Hard CC", "a reliable stun, knock-up, root or pull", lambda n, d: n in HARD_CC),
    "poke": ("Poke", "long-range damage before a fight", lambda n, d: n in POKE),
    "shields": ("Shields", "shields or protection for allies", lambda n, d: n in SHIELDS),
    "ranged": ("Ranged", "attack range 300+", lambda n, d: bool(d.get("ranged"))),
    "stealth": ("Stealth", "invisibility or camouflage", lambda n, d: n in STEALTH),
}
for _k, (_label, _expl, _members) in IDENTITIES.items():
    TRAITS["id_" + _k] = (f"Plan: {_label}", _expl, lambda n, d, s=_members: n in s)


def load_picks(n_patches: int) -> tuple[pd.DataFrame, list[str]]:
    dd = load_ddragon()
    p = pd.read_parquet(SILVER / "draft_picks.parquet")
    p = p[p["queue"].eq(420) & p["position"].isin(ROLES)].copy()
    p["name"] = p["champion_id"].map(lambda i: dd.get(i, {}).get("name")).fillna(p["champion"])
    patches = sorted(p["patch"].unique(), key=patch_key)[-n_patches:]
    return p[p["patch"].isin(patches)].copy(), patches


def example_teams(p: pd.DataFrame) -> dict:
    """plan -> count -> a real winning ladder team with that many of the plan's champions, in role order.
    Well-known champions first, and ones already shown count against a team, so the examples vary."""
    t = p[p["win"].astype(bool)].assign(o=lambda d: d["position"].map({r: i for i, r in enumerate(ROLES)})).sort_values("o")
    teams = sorted({tuple(g) for g in t.groupby(["match_id", "team_id"])["name"].agg(list) if len(g) == 5})
    fame, used, out = np.log(p["name"].value_counts()), {}, {}
    base = np.array([sum(fame[n] for n in team) for team in teams])
    for k, (_, _, members) in IDENTITIES.items():
        count = np.array([sum(n in members for n in team) for team in teams])
        out[k] = {}
        for c in (3, 4, 2, 1):
            at = np.flatnonzero(count == c)
            if len(at):
                best = teams[max(at, key=lambda i: base[i] - 1.5 * sum(used.get(n, 0) for n in teams[i]))]
                used.update({n: used.get(n, 0) + 1 for n in best})
                out[k][c] = [[n, n in members] for n in best]
    return out


def combinations(p: pd.DataFrame) -> dict:
    """What the page needs to count possible teams: who is a real choice in each role, and how often a five repeats."""
    picks = p.groupby(["position", "name"]).size()
    roles = {r: picks[r][picks[r] >= ROLE_PICKS].sort_values(ascending=False).index.tolist() for r in ROLES}
    fives = p.groupby(["match_id", "team_id"])["name"].agg(lambda s: tuple(sorted(s)))
    seen = fives[fives.map(len) == 5].value_counts()
    n = len(load_ddragon())
    names = {c for r in roles.values() for c in r}
    return {"champions": n, "any_five": math.comb(n, 5), "roles": roles, "teams": int(seen.sum()),
            "repeated": int((seen > 1).sum()), "min_picks": ROLE_PICKS,
            "plans": {k: sorted(names & members) for k, (_, _, members) in IDENTITIES.items()}}


def showcase(p: pd.DataFrame) -> dict:
    """Champions the page shows: the most-picked AD and AP one in each role, and the most-picked few of each trait."""
    info, used, slots = champ_info(), set(), []
    for role in ROLES:
        order = p.loc[p["position"] == role, "name"].value_counts().index
        slot = {"role": role}
        for dmg in ("AD", "AP"):
            slot[dmg] = next(n for n in order if n not in used and info.get(n, {}).get("dmg") == dmg)
            used.add(slot[dmg])
        slots.append(slot)
    order = p["name"].value_counts().index
    faces = {k: [n for n in order if test(n, info.get(n, {}))][:5] for k, (_, _, test) in TRAITS.items()}
    art, examples, combos = Art(), example_teams(p), combinations(p)
    shown = {n for f in faces.values() for n in f} | {n for e in examples.values() for team in e.values() for n, _ in team}
    shown |= {n for r in combos["roles"].values() for n in r}
    return {"slots": slots, "faces": faces, "examples": examples, "combos": combos,
            "icons": art.icons(sorted(shown)),
            "portraits": {n: art.splash(n, "loading") for n in sorted(used)}}


def build(n_patches: int) -> dict:
    info = champ_info()
    p, patches = load_picks(n_patches)
    p["win"] = p["win"].astype(int)
    for k, (_, _, test) in TRAITS.items():
        p[k] = [int(test(n, info.get(n, {}))) for n in p["name"]]
    t = p.groupby(["match_id", "team_id"]).agg(win=("win", "first"), n=("name", "size"),
                                               **{k: (k, "sum") for k in TRAITS})
    t = t[t["n"] == 5]
    out = []
    for k, (label, expl, _) in TRAITS.items():
        g = t.groupby(k)["win"].agg(["size", "sum"])
        rows = []
        for cnt, r in g.iterrows():
            n, w = int(r["size"]), int(r["sum"])
            wr = w / n
            se = np.sqrt(max(wr * (1 - wr), 0.0025) / n)
            rows.append({"count": int(cnt), "teams": n, "wr": round(wr, 4), "lo": round(wr - 1.96 * se, 4),
                         "hi": round(wr + 1.96 * se, 4), "share": round(n / len(t), 4)})
        sig = [r for r in rows if r["teams"] >= 100 and (r["hi"] < 0.5 or r["lo"] > 0.5)]
        spread = max((abs(r["wr"] - 0.5) for r in sig), default=0.0)
        members = sorted(n for n in set(p["name"]) if TRAITS[k][2](n, info.get(n, {})))
        out.append({"key": k, "label": label, "explain": expl, "rows": rows, "spread": round(spread, 4),
                    "champions": members if k not in ("ap", "ad", "ranged", "front") else []})
    out.sort(key=lambda x: -x["spread"])
    return {"built": date.today().isoformat(), "patches": [client_patch(patches[0]), client_patch(patches[-1])],
            "teams": int(len(t)), "games": int(len(t) // 2), "traits": out}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--patches", type=int, default=3)
    ap.add_argument("--page-only", action="store_true", help="redraw the page, keep the saved numbers")
    a = ap.parse_args()
    saved = GOLD / "comp_traits.json"
    if a.page_only:
        data = json.loads(saved.read_text(encoding="utf-8"))
    else:
        data = build(a.patches)
        GOLD.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(data, indent=1), encoding="utf-8")
    page = {**data, "show": showcase(load_picks(a.patches)[0])}      # pictures go in the page only, not the saved numbers
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(page, separators=(",", ":")))
    out = GOLD / "comp_traits.html"
    out.write_text(html, encoding="utf-8")
    for tr in data["traits"]:
        cells = " ".join(f"{r['count']}:{r['wr'] * 100:.1f}" for r in tr["rows"] if r["teams"] >= 100)
        print(f"{tr['label']:<11} {cells}")
    print(f"{data['games']:,} games, patches {data['patches'][0]}-{data['patches'][1]} -> {out}")


if __name__ == "__main__":
    main()
