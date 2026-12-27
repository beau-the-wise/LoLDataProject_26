"""Pool slots: what job each champion does for its team in each role, so a champion pool can be checked for gaps
and for champions that fill the same spot.

    python -m lol_roles.pool_slots               # fill in pool_slots.csv, write the slot data, check your pool
    python -m lol_roles.pool_slots --label brother
    python -m lol_roles.pool_slots --reset       # rewrite pool_slots.csv from the defaults below (loses your edits)

Slots (one main job per champion, plus an optional second one) are defined per role in SLOTS. Every champion the
champion map has in a role gets a row in lol_roles/pool_slots.csv: from the hand-made DEFAULTS where listed, else
from its class (source "rule": worth a look). That CSV is yours to edit: change slot / slot2, and a re-run keeps
every row you have and only adds champions that are new to a role.

Tags are worked out fresh on every run (not stored in the CSV) and can cover more than one slot:
  AP / AD     damage type (Mixed counts as both), champ_map's damage profiles
  frontline   tank or fighter, the same test as champ_map's team-mix model
  ranged      attack range 300+
  blind       blind-pick safe: in the top 40% of its role on champ_map's blind score, with 200+ games
  vs_melee    measured: +2 win-rate pts or more when the enemy has 3+ melee (champ_map's situations)
  anti_tank   kit or build shreds tanks (hand list ANTI_TANK)

Availability (per champion, any role: a ban or a pick by anyone blocks it for you), from the crawl's newest
--patches patches (solo queue):
  ban         share of games it is banned
  pick        share of the games it isn't banned in where someone picks it
  unavailable ban + (1 - ban) * pick * BEFORE_YOU: the pick part counts only picks made before yours. The crawl
              has no pick order, so BEFORE_YOU is the average (half of the other picks); live champ select can
              swap in your real position.
A slot's cover is the chance at least one pool champion with it (main or second slot) is available, treating
champions as independent: 1 - product of their unavailable shares.

Output: data/gold/pool_slots.json (slots, labels, every champion's slot and tags, availability) for live champ
select, and a printed check of the pool in lobby_pool.csv: each slot's champions and cover, empty and thin slots,
tags no pool champion has, and the pool champions most often unavailable.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from .champ_map import current_patch, season_window, POOL_CSV, ROLES, champ_info, client_patch, is_front, patch_key
from .my_comps import GOLD, SILVER, load_ddragon

HERE = Path(__file__).resolve().parent
SLOTS_CSV = HERE / "pool_slots.csv"
OUT_JSON = GOLD / "pool_slots.json"
BLIND_PCT, BLIND_MIN_GAMES, VS_MELEE_PTS = 0.60, 200, 2.0
BEFORE_YOU = 0.5        # share of the other 9 picks made before yours, on average
THIN_COVER = 0.85       # a slot with cover below this is "thin": it needs a backup

# role -> slot key -> (label, what it does for the team)
SLOTS = {
    "TOP": {
        "tank": ("Tank / frontline", "soaks damage and starts or holds 5v5 fights"),
        "side": ("Side lane / split", "wins a side lane alone and pulls enemies away from the group"),
        "bully": ("Early bully / dive", "wins lane early, helps the jungler, dives the backline"),
        "carry": ("Scaling carry", "weak early, takes over the game late"),
        "ranged": ("Ranged / counterpick", "ranged lane pressure that punishes melee tops"),
    },
    "JUNGLE": {
        "engage": ("Engage / tank", "frontline and fight starter for the team"),
        "gank": ("Early ganker", "pressures lanes early and wins skirmishes"),
        "assassin": ("Assassin / pick", "kills one target and gets out"),
        "carry": ("Farming carry", "farms up and carries late fights"),
    },
    "MIDDLE": {
        "control": ("Control mage", "waveclear, area damage and zone control"),
        "assassin": ("Assassin", "burst one target, snowball side skirmishes"),
        "roam": ("Roam / engage", "leaves lane to make plays, starts fights"),
        "carry": ("Scaling carry", "weak early, takes over late"),
        "bully": ("Lane bully / skirmisher", "wins lane early and keeps the pressure"),
    },
    "BOTTOM": {
        "carry": ("Scaling carry", "weak early, the team's late damage"),
        "bully": ("Lane bully", "wins the 2v2 early and snowballs"),
        "utility": ("Utility / long range", "slows, setup or poke for the team"),
        "mage": ("Mage bot", "AP damage and zone control from bot lane"),
    },
    "UTILITY": {
        "engage": ("Engage / catch", "starts fights or hooks a target"),
        "peel": ("Peel tank", "stands in front of the carry and stops divers"),
        "enchanter": ("Enchanter", "heals, shields and speed for the carry"),
        "damage": ("Mage / damage", "poke and damage from the support role"),
    },
}

# role -> slot -> champions with that main slot; "Name>slot2" adds a second slot. Edit pool_slots.csv, not this,
# unless you want to change what a fresh --reset writes.
DEFAULTS = {
    "TOP": {
        "tank": "Cho'Gath, Dr. Mundo, Galio, K'Sante, Malphite, Maokai, Ornn, Poppy, Sejuani, Shen>side, Sion>side, "
                "Tahm Kench, Zac, Gragas>bully, Gnar>ranged",
        "side": "Fiora, Jax>carry, Tryndamere>carry, Camille>bully, Yorick, Trundle, Gwen>carry, Udyr, Master Yi>carry, "
                "Riven>bully, Illaoi>bully, Irelia>bully, Singed>tank, Shyvana, Urgot>bully, Garen>bully, "
                "Akali>bully, Zed",
        "bully": "Darius, Renekton, Aatrox>side, Ambessa>side, Kled, Pantheon, Sett>tank, Mordekaiser>side, Olaf>side, "
                 "Volibear>tank, Warwick>side, Wukong>tank, Xin Zhao, Briar, Kayn, Ekko, Naafiri, Rumble, Sylas, "
                 "Swain>tank, Zaahen>side",
        "carry": "Kayle>side, Nasus>side, Gangplank>side, Vladimir, Smolder>ranged, Yasuo>side, Yone>side, Ryze, "
                 "Aurelion Sol, Veigar>ranged",
        "ranged": "Teemo>side, Kennen, Quinn>side, Vayne>side, Varus, Jayce>bully, Heimerdinger, Corki, Cassiopeia>carry, "
                  "Brand, Anivia, Lissandra, Ahri, Aurora, Twisted Fate>side, Fiddlesticks, Malzahar",
    },
    "JUNGLE": {
        "engage": "Amumu, Cho'Gath>carry, Dr. Mundo>carry, Maokai, Nunu & Willump>gank, Poppy, Rammus, Sejuani, "
                  "Shen>gank, Sion, Skarner, Zac, Malphite, Hecarim>gank, Fiddlesticks>carry, Ivern, Gragas>gank, "
                  "Wukong>gank",
        "gank": "Lee Sin, Elise>assassin, Xin Zhao, Jarvan IV>engage, Vi>engage, Pantheon, Rek'Sai, Briar, "
                "Warwick>engage, Olaf, Trundle>engage, Volibear>engage, Taliyah, Darius, Ambessa, Aatrox, Jayce, "
                "Sylas>carry, Quinn, Zaahen",
        "assassin": "Kha'Zix, Rengar, Evelynn, Shaco, Nocturne>gank, Talon>gank, Zed, Naafiri, Qiyana, Fizz, Ekko>gank, "
                    "Kayn>carry, Nidalee>gank, Diana>engage, Locke",
        "carry": "Master Yi, Kindred, Graves>gank, Bel'Veth, Karthus, Shyvana, Udyr>engage, Lillia>gank, Brand, Zyra, "
                 "Aurelion Sol, Viego>assassin, Gwen, Jax>gank, Tryndamere, Nasus, Mordekaiser, Morgana, Teemo",
    },
    "MIDDLE": {
        "control": "Orianna, Syndra, Viktor, Anivia, Lux, Xerath, Vel'Koz, Ziggs, Malzahar, Hwei, Mel, Karma, Brand, "
                   "Zyra, Heimerdinger, Morgana, Vex>roam, Zilean, Swain>bully, Ezreal, Jhin, Cho'Gath>roam, "
                   "Lissandra>roam",
        "assassin": "Akali, Katarina, LeBlanc, Fizz, Zed, Talon>roam, Qiyana>roam, Naafiri, Ekko>roam, Diana>roam, "
                    "Ahri>roam, Aurora>roam, Zoe>control, Locke",
        "roam": "Twisted Fate, Galio, Taliyah>control, Neeko, Annie>control, Gragas, Malphite, Nunu & Willump, Sion, "
                "Pantheon>bully, Quinn, Kennen>bully",
        "carry": "Kassadin>assassin, Azir>control, Aurelion Sol>control, Ryze>control, Veigar>control, "
                 "Cassiopeia>control, Vladimir, Kayle, Kog'Maw, Smolder, Kai'Sa, Corki>control, Gangplank, Nasus, "
                 "Twitch, Yasuo>bully, Yone>assassin, Karthus",
        "bully": "Akshan>roam, Lucian, Tristana>carry, Caitlyn, Jayce, Renekton, Riven, Irelia, Garen, Sylas>assassin, "
                 "Tryndamere, Volibear, Mordekaiser, Gwen, Ambessa, Briar, Singed, Teemo, Miss Fortune",
    },
    "BOTTOM": {
        "carry": "Jinx, Aphelios, Kog'Maw, Twitch, Vayne, Zeri, Smolder, Kai'Sa, Xayah, Yunara, Sivir>utility",
        "bully": "Draven, Lucian, Caitlyn>utility, Samira, Kalista, Miss Fortune>utility, Nilah, Tristana>carry, "
                 "Yasuo, Yone, Katarina, Teemo",
        "utility": "Ashe, Senna>carry, Jhin, Varus, Ezreal, Corki>carry, Tahm Kench",
        "mage": "Ziggs, Swain, Seraphine>utility, Brand, Karthus, Lux>utility, Xerath, Vel'Koz, Hwei, Mel, Veigar, "
                "Syndra, Viktor, Vladimir, Malzahar, Twisted Fate>utility, Taliyah, Aurelion Sol, Kennen",
    },
    "UTILITY": {
        "engage": "Leona, Nautilus, Alistar>peel, Rell, Rakan>enchanter, Blitzcrank, Thresh>peel, Pyke>damage, Amumu, "
                  "Malphite, Maokai>peel, Zac, Sett, Jarvan IV, Pantheon>damage, Lee Sin, Camille, Gragas, Sion, "
                  "Galio>peel, Bard>enchanter, Neeko>damage, Fiddlesticks>damage, Lissandra>damage, Elise>damage",
        "peel": "Braum, Tahm Kench, Taric>enchanter, Poppy>engage, Shen>engage, Cho'Gath",
        "enchanter": "Lulu, Janna, Nami, Milio, Soraka, Sona, Yuumi, Karma>damage, Renata Glasc, Seraphine>damage, "
                     "Ivern, Zilean",
        "damage": "Brand, Zyra, Xerath, Vel'Koz, Lux, Hwei, Mel, Swain>engage, Morgana>peel, Senna>enchanter, "
                  "Ashe>engage, Ezreal, Miss Fortune, Teemo, Twitch, LeBlanc, Nidalee, Shaco, Veigar, Zoe, Anivia, "
                  "Sylas, Annie>engage",
    },
}

# Fallback main slot by class when a champion isn't in DEFAULTS (new champion, or an off-role pick).
RULES = {
    "TOP": {"Tank": "tank", "Fighter": "bully", "Assassin": "bully", "Mage": "ranged", "Marksman": "ranged",
            "Support": "tank"},
    "JUNGLE": {"Tank": "engage", "Fighter": "gank", "Assassin": "assassin", "Mage": "carry", "Marksman": "carry",
               "Support": "engage"},
    "MIDDLE": {"Tank": "roam", "Fighter": "bully", "Assassin": "assassin", "Mage": "control", "Marksman": "bully",
               "Support": "control"},
    "BOTTOM": {"Tank": "utility", "Fighter": "bully", "Assassin": "bully", "Mage": "mage", "Marksman": "carry",
               "Support": "utility"},
    "UTILITY": {"Tank": "engage", "Fighter": "engage", "Assassin": "damage", "Mage": "damage", "Marksman": "damage",
                "Support": "enchanter"},
}

ANTI_TANK = {"Vayne", "Fiora", "Gwen", "Kog'Maw", "Trundle", "Brand", "Kayle", "Varus", "Kindred", "Camille",
             "Darius", "Olaf", "Shyvana", "Warwick", "Lillia", "Master Yi", "Bel'Veth", "Cassiopeia", "Vladimir",
             "Mordekaiser", "Cho'Gath", "Aphelios", "Kai'Sa", "Jax", "Yorick"}

TAGS = {"AP": "AP damage", "AD": "AD damage", "frontline": "Frontline", "ranged": "Ranged",
        "blind": "Blind-pick safe", "vs_melee": "Good vs melee-heavy teams", "anti_tank": "Shreds tanks"}

HEADER = """# Pool slots: each champion's main job (slot) in a role, and an optional second one (slot2).
# Edit freely, then re-run python -m lol_roles.pool_slots. A re-run keeps your rows and only adds new ones.
# Slot keys per role (see SLOTS in pool_slots.py for what each means):
{keys}
# source: default (hand-made list), rule (from the champion's class: worth checking), or anything you write.
"""


def parse_defaults() -> dict[tuple[str, str], tuple[str, str]]:
    out = {}
    for role, slots in DEFAULTS.items():
        for slot, names in slots.items():
            for item in names.split(","):
                name, _, slot2 = item.strip().partition(">")
                if (role, name) in out:
                    raise SystemExit(f"DEFAULTS: {name} is listed twice in {role}")
                out[(role, name)] = (slot, slot2)
    return out


def check_slots(df: pd.DataFrame) -> None:
    bad = []
    for r in df.itertuples():
        keys = SLOTS.get(r.role, {})
        for s in (r.slot, r.slot2):
            if s and s not in keys:
                bad.append(f"{r.role} {r.champion}: '{s}'")
    if bad:
        raise SystemExit(f"{SLOTS_CSV.name}: unknown slot(s) {bad[:10]}; keys are "
                         + "; ".join(f"{k}: {', '.join(v)}" for k, v in SLOTS.items()))


def write_csv(df: pd.DataFrame) -> None:
    keys = "\n".join(f"#   {role}: {', '.join(s)}" for role, s in SLOTS.items())
    df = df.sort_values(["role", "slot", "champion"], key=lambda c: c.map(ROLES.index) if c.name == "role" else c)
    SLOTS_CSV.write_text(HEADER.format(keys=keys) + df.to_csv(index=False, lineterminator="\n"), encoding="utf-8")


def sync_csv(champs: pd.DataFrame, info: dict, reset: bool) -> pd.DataFrame:
    """Keep the rows already in pool_slots.csv, add a row for every champion new to a role."""
    cols = ["role", "champion", "slot", "slot2", "source"]
    have = (pd.DataFrame(columns=cols) if reset or not SLOTS_CSV.exists()
            else pd.read_csv(SLOTS_CSV, comment="#", dtype=str).fillna(""))
    defaults = parse_defaults()
    known = set(zip(have["role"], have["champion"]))
    new = []
    for r in champs.itertuples():
        if (r.role, r.champion) in known:
            continue
        if (r.role, r.champion) in defaults:
            slot, slot2 = defaults[(r.role, r.champion)]
            new.append([r.role, r.champion, slot, slot2, "default"])
        else:
            arch = info.get(r.champion, {}).get("archetype", r.archetype)
            new.append([r.role, r.champion, RULES[r.role].get(arch, next(iter(SLOTS[r.role]))), "", "rule"])
    df = pd.concat([have, pd.DataFrame(new, columns=cols)], ignore_index=True).fillna("")
    check_slots(df)
    if new or reset or not SLOTS_CSV.exists():
        write_csv(df)
        print(f"{SLOTS_CSV.name}: {len(new)} rows added ({sum(x[4] == 'rule' for x in new)} from class rules)")
    unused = sorted(f"{r}/{c}" for r, c in set(defaults) - set(zip(champs["role"], champs["champion"])))
    if unused:
        print(f"  not on the champion map this window (kept for later): {len(unused)}")
    return df


def tags_for(champs: pd.DataFrame, sits: pd.DataFrame, info: dict) -> dict[tuple[str, str], list[str]]:
    cut = champs[champs["games"] >= BLIND_MIN_GAMES].groupby("role")["blind"].quantile(BLIND_PCT)
    melee = {(r.role, r.champion): r.delta_pts for r in sits[sits["situation"] == "vs_melee"].itertuples()}
    out = {}
    for r in champs.itertuples():
        d, t = info.get(r.champion, {}), []
        if d.get("dmg") in ("AP", "Mixed"):
            t.append("AP")
        if d.get("dmg") in ("AD", "Mixed"):
            t.append("AD")
        if is_front(d):
            t.append("frontline")
        if d.get("ranged"):
            t.append("ranged")
        if r.games >= BLIND_MIN_GAMES and r.blind >= cut.get(r.role, 1.0):
            t.append("blind")
        if melee.get((r.role, r.champion), 0) >= VS_MELEE_PTS:
            t.append("vs_melee")
        if r.champion in ANTI_TANK:
            t.append("anti_tank")
        out[(r.role, r.champion)] = t
    return out


def availability(n_patches: int) -> tuple[dict[str, dict], dict]:
    """champion name -> {ban, pick, unavailable}, from the newest n_patches crawl patches (solo queue)."""
    picks = pd.read_parquet(SILVER / "draft_picks.parquet", columns=["match_id", "patch", "queue", "champion_id"])
    bans = pd.read_parquet(SILVER / "draft_bans.parquet", columns=["match_id", "champion_id"])
    picks = picks[picks["queue"].eq(420)]
    patches, _ = season_window(picks, n_patches, current_patch())   # never mixes seasons
    picks = picks[picks["patch"].isin(patches)]
    games = picks["match_id"].nunique()
    bans = bans[bans["match_id"].isin(set(picks["match_id"]))]
    dd = load_ddragon()
    n_ban = bans.drop_duplicates().groupby("champion_id")["match_id"].nunique()
    n_pick = picks.groupby("champion_id")["match_id"].nunique()
    out = {}
    for cid in set(n_ban.index) | set(n_pick.index):
        name = dd.get(cid, {}).get("name")
        if not name:
            continue
        ban = n_ban.get(cid, 0) / games
        pick = n_pick.get(cid, 0) / max(games - n_ban.get(cid, 0), 1)
        out[name] = {"ban": round(ban, 4), "pick": round(pick, 4),
                     "unavailable": round(ban + (1 - ban) * pick * BEFORE_YOU, 4)}
    meta = {"games": int(games), "patches": [client_patch(p) for p in patches], "before_you": BEFORE_YOU}
    print(f"availability: {games:,} solo-queue games, patches {meta['patches'][0]}-{meta['patches'][-1]}")
    return out, meta


def slot_cover(champs: list[str], avail: dict) -> float:
    miss = 1.0
    for c in champs:
        miss *= avail.get(c, {}).get("unavailable", 0.0)
    return 1 - miss if champs else 0.0


def pool_check(rows: list[dict], avail: dict) -> None:
    if not POOL_CSV.exists():
        return
    pool = pd.read_csv(POOL_CSV, comment="#")
    by = {(r["role"], r["champion"]): r for r in rows}
    pct = lambda c: f"{avail.get(c, {}).get('unavailable', 0):.0%}"
    for role in ROLES:
        mine = [by[(role, c)] for c in pool.loc[pool["role"] == role, "champion"] if (role, c) in by]
        if not mine:
            continue
        print(f"\n{role} pool ({len(mine)}):  slot / cover / champions (second slot in brackets, % = unavailable)")
        for key, (label, _) in SLOTS[role].items():
            main = [r["champion"] for r in mine if r["slot"] == key]
            second = [r["champion"] for r in mine if r["slot2"] == key]
            if not main + second:
                print(f"  {label:26s}   --  EMPTY")
                continue
            cover = slot_cover(main + second, avail)
            flag = "  THIN" if cover < THIN_COVER else ""
            fill = ", ".join([f"{c} {pct(c)}" for c in main] + [f"({c} {pct(c)})" for c in second])
            print(f"  {label:26s} {cover:4.0%}  {fill}{flag}")
        missing = [TAGS[t] for t in TAGS if not any(t in r["tags"] for r in mine)]
        if missing:
            print(f"  no pool champion is: {', '.join(missing)}")


# ---------------------------------------------------------------- session pool (live champ select's Pool tab)
def session_path(label: str) -> Path:
    return GOLD / "players" / label / "session_pool.json"


def long_term_pool() -> dict[str, list[str]]:
    """lobby_pool.csv by role: the pool a new session starts from."""
    if not POOL_CSV.exists():
        return {r: [] for r in ROLES}
    pool = pd.read_csv(POOL_CSV, comment="#")
    return {r: pool.loc[pool["role"] == r, "champion"].tolist() for r in ROLES}


def load_session(label: str) -> dict[str, list[str]]:
    """The champions you're focusing on this session, by role; starts as a copy of lobby_pool.csv."""
    try:
        s = json.loads(session_path(label).read_text(encoding="utf-8"))["roles"]
        return {r: list(s.get(r, [])) for r in ROLES}
    except (OSError, ValueError, KeyError):
        return long_term_pool()


def save_session(label: str, roles: dict[str, list[str]]) -> None:
    from datetime import datetime
    p = session_path(label)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"updated": datetime.now().isoformat(timespec="seconds"), "roles": roles}, indent=1),
                   encoding="utf-8")
    tmp.replace(p)


# Style for a new lobby_pool.csv row, from its slot (lobby.py's styles; edit the CSV if it's off).
SLOT_STYLE = {"tank": "Peel tank", "peel": "Peel tank", "engage": "Engage", "roam": "Engage", "enchanter": "Enchanter",
              "carry": "Hypercarry", "bully": "Lane bully", "side": "Lane bully", "gank": "Lane bully",
              "assassin": "Lane bully", "ranged": "Ranged", "utility": "Utility", "control": "Utility",
              "mage": "Utility", "damage": "Utility"}


def save_long_term(role: str, champs: list[str], slot_of: dict) -> dict:
    """Write one role's session list into lobby_pool.csv. Kept champions keep their target_share and style, new
    ones get the role's average share and a style from their slot, then the role's shares are scaled to sum to 1.
    Comment lines and other roles are left as they are."""
    lines = POOL_CSV.read_text(encoding="utf-8").splitlines() if POOL_CSV.exists() else []
    head = [ln for ln in lines if ln.startswith("#")]
    pool = (pd.read_csv(POOL_CSV, comment="#", dtype={"target_share": float}) if POOL_CSV.exists()
            else pd.DataFrame(columns=["role", "champion", "target_share", "style"]))
    old = pool[pool["role"] == role].set_index("champion")
    avg = float(old["target_share"].mean()) if len(old) else 1.0 / max(len(champs), 1)
    rows = []
    for c in champs:
        if c in old.index:
            rows.append({"role": role, "champion": c, "target_share": float(old.at[c, "target_share"]),
                         "style": old.at[c, "style"]})
        else:
            slot = slot_of.get((role, c), {}).get("slot", "")
            rows.append({"role": role, "champion": c, "target_share": avg, "style": SLOT_STYLE.get(slot, "Utility")})
    total = sum(r["target_share"] for r in rows) or 1.0
    for r in rows:
        r["target_share"] = round(r["target_share"] / total, 3)
    new = pd.DataFrame(rows, columns=["role", "champion", "target_share", "style"])
    at = pool.index[pool["role"] == role]
    cut = int(at[0]) if len(at) else len(pool)
    rest = pool[pool["role"] != role]
    out = pd.concat([rest[rest.index < cut], new, rest[rest.index > cut]], ignore_index=True)
    text = "\n".join(head) + ("\n" if head else "") + out.to_csv(index=False, lineterminator="\n")
    tmp = POOL_CSV.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(POOL_CSV)
    return {"added": [c for c in champs if c not in old.index], "removed": [c for c in old.index if c not in champs]}


def save_all_long_term(session: dict[str, list[str]], slot_of: dict) -> dict[str, dict]:
    """save_long_term for every role whose session list differs from lobby_pool.csv (empty roles are skipped)."""
    base = long_term_pool()
    return {r: save_long_term(r, champs, slot_of) for r, champs in session.items()
            if champs and set(champs) != set(base.get(r, []))}


def load_slots() -> dict | None:
    try:
        return json.loads(OUT_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me", help="player label whose champion map to read (default me)")
    ap.add_argument("--reset", action="store_true", help="rewrite pool_slots.csv from the defaults")
    ap.add_argument("--patches", type=int, default=4, help="newest crawl patches for ban/pick rates (default 4)")
    a = ap.parse_args()
    base = GOLD / "players" / a.label / "champ_map"
    if not (base / "champions.csv").exists():
        raise SystemExit(f"no champion map for '{a.label}': run python -m lol_roles.champ_map --label {a.label}")
    champs = pd.read_csv(base / "champions.csv")
    sits = pd.read_csv(base / "situations.csv")
    info = champ_info()
    slots = sync_csv(champs, info, a.reset)
    tags = tags_for(champs, sits, info)
    avail, avail_meta = availability(a.patches)
    rows = [{"role": r.role, "champion": r.champion, "slot": r.slot, "slot2": r.slot2, "source": r.source,
             "tags": tags.get((r.role, r.champion), [])} for r in slots.itertuples()
            if (r.role, r.champion) in tags]
    OUT_JSON.write_text(json.dumps({"slots": {role: {k: {"label": v[0], "about": v[1]} for k, v in s.items()}
                                              for role, s in SLOTS.items()},
                                    "tags": TAGS, "champions": rows, "availability": avail,
                                    "availability_meta": avail_meta, "thin_cover": THIN_COVER},
                                   indent=1), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(GOLD.parent.parent)}: {len(rows)} champion-role rows")
    pool_check(rows, avail)


if __name__ == "__main__":
    main()
