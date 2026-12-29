"""Team Roster & Draft Prep Report for coaches, Clash stacks, and collegiate teams.

    python -m lol_roles.team_prep --team demo_roster --title "Clash Prep — Week 1"
    python -m lol_roles.team_prep --roster ally.csv --vs enemy.csv --team week2 --fetch

Inputs:
  --roster CSV                     role,player,label,pool[,riot_ids] (default: team_roster.example.csv)
  --vs CSV                         optional enemy 5-player roster CSV for Clash/match scouting
  --fetch                          download recent ranked histories for any riot_ids in the CSV(s)
  data/silver/draft_picks.parquet  ladder crawl (draft_data.py)
  data/silver/players/<label>/my_games.parquet   per-player ranked history

Outputs (under data/gold/teams/<team>/):
  <team>_team_prep.html   standalone offline HTML report for coaches & players
  roster_pools.csv        all 5 players' pool champions with personal + ladder metrics
  recommended_comps.csv   top 5-man compositions built from the roster's actual pools
  ban_targets.csv         priority bans against this roster (or target bans vs --vs opponent)
  enemy_pools.csv         (with --vs) enemy 5-player pool audit

Commercial/client-safe by default: uses Riot crawl data + player match history only (no SkillCapped tiers).
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .champ_map import (
    BAD_MU,
    DATA_CUTS,
    K_BASE,
    K_BLIND,
    K_MU,
    K_SIT,
    K_SYN,
    MIN_GAMES,
    MY_POOL_MIN,
    MY_POOL_WINNING,
    ROLES,
    SITUATIONS,
    TIER_MIN_GAMES,
    champ_info,
    client_patch,
    patch_key,
    shrink,
    team_features,
)
from .my_comps import GOLD, SILVER, classify, load_ddragon, wilson
from .patch_update import key_ok
from .personal_edge import edge, record, with_expected

HERE = Path(__file__).resolve().parent
DEFAULT_ROSTER = HERE / "team_roster.example.csv"
TEMPLATE = HERE / "team_prep_template.html"
TEAMS_DIR = GOLD / "teams"


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_")
    if not cleaned:
        raise SystemExit(f"Invalid name {name!r}: must contain letters or digits")
    return cleaned


def load_roster(path: Path) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"Roster CSV not found: {path}")
    df = pd.read_csv(path, comment="#", dtype=str).fillna("")
    by_role = {}
    for r in df.itertuples():
        role = r.role.strip().upper()
        if role not in ROLES:
            raise SystemExit(f"{path.name}: unknown role {role!r}; use one of {ROLES}")
        player = r.player.strip() or role.title()
        raw_label = str(getattr(r, "label", "")).strip()
        riot_ids = [x.strip() for x in str(getattr(r, "riot_ids", "")).split(";") if x.strip()]
        label = safe_name(raw_label) if raw_label else (safe_name(player.lower()) if riot_ids else "")
        pool = [c.strip() for c in str(getattr(r, "pool", "")).split(";") if c.strip()]
        by_role[role] = {
            "role": role,
            "player": player,
            "label": label,
            "planned": pool,
            "riot_ids": riot_ids,
        }
    missing = [r for r in ROLES if r not in by_role]
    if missing:
        raise SystemExit(f"{path.name}: missing role(s) {missing}")
    return [by_role[r] for r in ROLES]


def fetch_rosters(slot_lists: list[list[dict]], platform: str, max_matches: int) -> None:
    """One-command onboarding: fetch my_history + my_comps for each unique (label, riot_ids) pair."""
    by_label: dict[str, list[str]] = {}
    for slots in slot_lists:
        for s in slots:
            if s["riot_ids"] and s["label"]:
                existing = by_label.setdefault(s["label"], [])
                for rid in s["riot_ids"]:
                    if rid not in existing:
                        existing.append(rid)
    if not by_label:
        print("--fetch requested, but no riot_ids found in roster CSV(s); skipping Riot API fetch.")
        return
    if not key_ok():
        raise SystemExit("Riot key missing or expired: paste a fresh key into .env (developer.riotgames.com), "
                         "or re-run without --fetch to use cached local histories.")
    for label, rids in by_label.items():
        print(f"\n=== Fetching {label}: {', '.join(rids)} ===")
        cmd_h = [sys.executable, "-m", "lol_roles.my_history", "--label", label, "--platform", platform]
        if max_matches > 0:
            cmd_h += ["--max-matches", str(max_matches)]
        cmd_h += ["--riot-id", *rids]
        subprocess.run(cmd_h, check=True)
        cmd_c = [sys.executable, "-m", "lol_roles.my_comps", "--label", label, "--platform", platform]
        subprocess.run(cmd_c, check=True)


def build_ladder(n_patches: int) -> dict:
    """Compute role-level strength, blind safety, matchups, situations, and bot/sup synergy."""
    info = champ_info()
    dd = load_ddragon()
    picks = pd.read_parquet(SILVER / "draft_picks.parquet")
    picks = picks[picks["queue"].eq(420) & picks["position"].isin(ROLES)].copy()
    picks["name"] = picks["champion_id"].map(lambda i: dd.get(i, {}).get("name")).fillna(picks["champion"])
    patches = sorted(picks["patch"].unique(), key=patch_key)[-n_patches:]
    picks = picks[picks["patch"].isin(patches)].copy()
    picks["win"] = picks["win"].astype(int)

    teams = team_features(picks, info)
    g = picks.merge(teams, on=["match_id", "team_id"]).merge(teams, on="match_id", suffixes=("", "_e"))
    g = g[g["team_id"] != g["team_id_e"]].copy()
    me_info = g["name"].map(lambda n: info.get(n, {}))
    g["melee"] -= me_info.map(lambda d: int(not d.get("ranged", True)))
    g["tank"] -= me_info.map(lambda d: int(d.get("tank", False)))
    g["ap"] -= me_info.map(lambda d: int(d.get("dmg") == "AP"))
    g["ad"] -= me_info.map(lambda d: int(d.get("dmg") == "AD"))
    for key, (_, side, test) in SITUATIONS.items():
        cols = {c: g[c + ("_e" if side == "enemy" else "")] for c in
                ["melee", "tank", "ap", "ad", "Fighter", "Assassin", "Mage", "Marksman"]}
        g[key] = test(cols).astype(int)

    lane = picks[["match_id", "team_id", "position", "name", "win"]]
    mu_all = lane.merge(lane, on=["match_id", "position"], suffixes=("", "_o"))
    mu_all = mu_all[mu_all["team_id"] != mu_all["team_id_o"]]

    rows = []
    for role in ROLES:
        r = g[g["position"] == role]
        n_role = r["match_id"].nunique()
        mu_role = mu_all[mu_all["position"] == role]
        for name, c in r.groupby("name"):
            n, w = len(c), int(c["win"].sum())
            if n < MIN_GAMES:
                continue
            wr = shrink(w, n, 0.5, K_BASE)
            mm = mu_role[mu_role["name"] == name].groupby("name_o")["win"].agg(["size", "sum"])
            mm["wr"] = shrink(mm["sum"], mm["size"], wr, K_BLIND)
            tot = mm["size"].sum()
            blind = 1 - (mm.loc[mm["wr"] < BAD_MU, "size"].sum() / tot) if tot else 0.85
            sig = mm[mm["size"] >= 6]
            worst = [[o, round((x.wr - wr) * 100, 1), int(x["size"])]
                     for o, x in sig[sig["wr"] < wr].nsmallest(3, "wr").iterrows()]
            sits = {}
            for key in SITUATIONS:
                s = c[c[key] == 1]
                if len(s) >= 12:
                    sits[key] = round((shrink(s["win"].sum(), len(s), wr, K_SIT) - wr) * 100, 1)
            ci = info.get(name, {"archetype": "?", "tags": [], "dmg": "Mixed", "ranged": True, "tank": False})
            rows.append({
                "role": role, "champion": name, "games": n,
                "pick_rate": round(n / max(n_role, 1), 4),
                "wr_raw": round(w / n, 4), "strength": round(wr, 4),
                "blind": round(blind, 3), "dmg": ci["dmg"],
                "ranged": bool(ci["ranged"]), "tank": bool(ci.get("tank", False)),
                "archetype": ci["archetype"], "worst": worst, "sits": sits,
            })

    df = pd.DataFrame(rows)
    def data_tier(s):
        pct = s.rank(ascending=False, pct=True)
        return pct.map(lambda p: next((t for cut, t in DATA_CUTS if p <= cut), "D"))
    big = df["games"] >= TIER_MIN_GAMES
    df["tier"] = np.where(df["strength"] < 0.49, "C", "B")
    df.loc[big, "tier"] = df[big].groupby("role")["strength"].transform(data_tier)
    df["small_sample"] = ~big

    base = df.set_index(["role", "champion"])["strength"]
    mu = mu_all.groupby(["position", "name", "name_o"])["win"].agg(["size", "sum"]).reset_index()
    mu["prior"] = [base.get((p, n), 0.5) for p, n in zip(mu["position"], mu["name"])]
    mu["wr"] = shrink(mu["sum"], mu["size"], mu["prior"], K_MU)
    mu = mu[mu["size"] >= 4]
    matchups = {}
    for (p, n), grp in mu.groupby(["position", "name"]):
        matchups.setdefault(p, {})[n] = {o: [round(w, 4), int(s)] for o, w, s in zip(grp["name_o"], grp["wr"], grp["size"])}

    bot = picks[picks["position"].isin(["BOTTOM", "UTILITY"])][["match_id", "team_id", "position", "name", "win"]]
    syn_all = bot.merge(bot, on=["match_id", "team_id"], suffixes=("", "_a"))
    syn_all = syn_all[syn_all["position"] != syn_all["position_a"]]
    syn = syn_all.groupby(["position", "name", "name_a"])["win"].agg(["size", "sum"]).reset_index()
    syn["prior"] = [base.get((p, n), 0.5) for p, n in zip(syn["position"], syn["name"])]
    syn["wr"] = shrink(syn["sum"], syn["size"], syn["prior"], K_SYN)
    syn = syn[syn["size"] >= 4]
    synergy = {}
    for (p, n), grp in syn.groupby(["position", "name"]):
        synergy.setdefault(p, {})[n] = {a: [round(w, 4), int(s)] for a, w, s in zip(grp["name_a"], grp["wr"], grp["size"])}

    return {
        "crawl": [client_patch(patches[0]), client_patch(patches[-1]), int(picks["match_id"].nunique())],
        "patch": client_patch(patches[-1]),
        "df": df,
        "info": info,
        "dd": dd,
        "matchups": matchups,
        "synergy": synergy,
    }


def load_player_games(label: str, has_riot_ids: bool = False) -> pd.DataFrame:
    if not label:
        return pd.DataFrame()
    path = SILVER / "players" / label / "my_games.parquet"
    if not path.exists():
        hint = " (re-run with --fetch to download)" if has_riot_ids else ""
        print(f"  ! no personal history at {path}{hint}")
        return pd.DataFrame()
    df = with_expected(pd.read_parquet(path))
    df["win"] = df["win"].astype(int)
    return df


def analyze_player(slot: dict, ladder: dict) -> dict:
    """Build pool entries, personal comp summary, gaps, and fill suggestions for one roster slot."""
    role = slot["role"]
    rdf = ladder["df"][ladder["df"]["role"] == role].copy()
    by_champ = {r["champion"]: r for r in rdf.to_dict(orient="records")}
    mg = load_player_games(slot["label"], bool(slot.get("riot_ids")))
    rmg = mg[mg["position"] == role] if len(mg) else pd.DataFrame()

    personal = {}
    if len(rmg):
        for champ, grp in rmg.groupby("champion"):
            personal[champ] = (len(grp), int(grp["win"].sum()), edge(*record(grp)))

    pool_names = list(slot["planned"])
    for champ, (n, w, _) in sorted(personal.items(), key=lambda kv: -kv[1][0]):
        if champ not in pool_names and (n >= MY_POOL_MIN or (n >= MY_POOL_WINNING and w * 2 >= n)):
            pool_names.append(champ)

    auto_seeded = False
    if not pool_names:
        auto_seeded = True
        pool_names = rdf.sort_values(["strength", "blind"], ascending=False)["champion"].head(3).tolist()

    entries = []
    for champ in pool_names:
        c = by_champ.get(champ)
        n, w, my_edge = personal.get(champ, (0, 0, 0.0))
        lo, hi = wilson(w, n) if n else (None, None)
        base_str = c["strength"] if c else 0.50
        eff_wr = base_str + my_edge
        planned = champ in slot["planned"]
        entries.append({
            "role": role,
            "player": slot["player"],
            "label": slot["label"],
            "champion": champ,
            "planned": planned,
            "my_games": n,
            "my_wins": w,
            "my_wr": round(w / n, 4) if n else None,
            "ci_lo": round(lo, 4) if lo is not None else None,
            "ci_hi": round(hi, 4) if hi is not None else None,
            "eff_wr": round(eff_wr, 4),
            "strength": c["strength"] if c else 0.50,
            "tier": c["tier"] if c else "?",
            "blind": c["blind"] if c else 0.85,
            "pick_rate": c["pick_rate"] if c else 0.0,
            "dmg": c["dmg"] if c else ladder["info"].get(champ, {}).get("dmg", "Mixed"),
            "tank": bool(c["tank"]) if c else bool(ladder["info"].get(champ, {}).get("tank", False)),
            "archetype": c["archetype"] if c else ladder["info"].get(champ, {}).get("archetype", "Fighter"),
            "worst": c["worst"] if c else [],
            "sits": c["sits"] if c else {},
            "tier_pts": {"S": 4, "A": 3, "B": 2, "C": 1, "D": 0}.get(c["tier"] if c else "B", 2),
        })

    entries.sort(key=lambda x: -(x["my_games"] * 0.02 + (x["eff_wr"] - 0.5) * 100 + x["tier_pts"]))

    comp_src = rmg if len(rmg) >= 15 else mg
    comp_rows = []
    if len(comp_src) and "my_comp" in comp_src.columns:
        for comp, grp in comp_src.groupby("my_comp"):
            if len(grp) >= 5:
                comp_rows.append({
                    "comp": str(comp),
                    "games": int(len(grp)),
                    "wins": int(grp["win"].sum()),
                    "win_rate": round(float(grp["win"].mean()), 4),
                })
        comp_rows.sort(key=lambda x: -x["win_rate"])

    has_blind = any(e["blind"] >= 0.88 and e["tier"] in ("S", "A", "B") for e in entries)
    # "Mixed" champions (Gnar, Jax, Kayle...) deal both, so they cover either side.
    has_ap = any(e["dmg"] in ("AP", "Mixed") for e in entries)
    has_ad = any(e["dmg"] in ("AD", "Mixed") for e in entries)
    has_tank = any(e["tank"] for e in entries)
    viable_count = sum(1 for e in entries if e["tier"] in ("S", "A", "B"))
    gaps = []
    if not has_blind:
        gaps.append("No safe blind pick (88%+)")
    if role in ("TOP", "JUNGLE", "MIDDLE", "UTILITY") and not has_ap:
        gaps.append("No AP damage option")
    if role in ("TOP", "JUNGLE", "MIDDLE", "BOTTOM") and not has_ad:
        gaps.append("No AD damage option")
    if role in ("TOP", "JUNGLE", "UTILITY") and not has_tank:
        gaps.append("No primary Tank/frontline")
    if viable_count < 3:
        gaps.append(f"Thin meta depth ({viable_count} B+ picks — vulnerable to 2 bans)")

    in_pool_set = {e["champion"] for e in entries}
    cands = rdf[(~rdf["champion"].isin(in_pool_set)) & (~rdf["small_sample"]) & (rdf["tier"].isin(["S", "A"]))].copy()
    def fit_score(row) -> tuple[float, list[str]]:
        s = (row["strength"] - 0.5) * 100 + (row["blind"] - 0.85) * 20
        reasons = [f"{row['tier']} tier ({row['wr_raw'] * 100:.1f}% WR)"]
        if not has_blind and row["blind"] >= 0.90:
            s += 4.0
            reasons.append(f"plugs blind gap ({round(row['blind'] * 100)}%)")
        if not has_ap and row["dmg"] == "AP" and role != "BOTTOM":
            s += 3.5
            reasons.append("adds AP threat")
        if not has_tank and row["tank"] and role in ("TOP", "JUNGLE", "UTILITY"):
            s += 3.5
            reasons.append("adds frontline tank")
        return round(s, 2), reasons

    adds = []
    for row in cands.to_dict(orient="records"):
        fs, reasons = fit_score(row)
        adds.append({
            "champion": row["champion"], "tier": row["tier"], "dmg": row["dmg"],
            "tank": bool(row["tank"]), "blind": row["blind"], "strength": row["strength"],
            "score": fs, "reasons": reasons,
        })
    adds.sort(key=lambda x: -x["score"])

    tot_n = int(len(rmg))
    tot_w = int(rmg["win"].sum()) if tot_n else 0
    return {
        "role": role,
        "player": slot["player"],
        "label": slot["label"],
        "auto_seeded": auto_seeded,
        "role_games": tot_n,
        "role_wins": tot_w,
        "pool": entries,
        "gaps": gaps,
        "additions": adds[:3],
        "comp_tendencies": comp_rows[:4],
    }


def score_team_comps(players: list[dict], ladder: dict, enemy_profile: dict | None = None,
                     top_k: int = 8) -> list[dict]:
    """Generate and rank the strongest 5-man compositions from the players' actual pools."""
    name_to_cid = {v["name"]: k for k, v in ladder["dd"].items()}
    syn = ladder["synergy"]
    pools = [p["pool"][:6] for p in players]
    if any(not p for p in pools):
        return []

    scored = []
    for combo in itertools.product(*pools):
        champs = [c["champion"] for c in combo]
        if len(set(champs)) < 5:
            continue
        cids = [name_to_cid.get(n) for n in champs]
        sup_cid = cids[4]
        comp_cls = classify(cids, ladder["dd"], sup_cid)[0] if all(cids) else "Other balanced"

        ap_n = sum(1 for c in combo if c["dmg"] == "AP")
        ad_n = sum(1 for c in combo if c["dmg"] == "AD")
        tank_n = sum(1 for c in combo if c["tank"])
        avg_blind = sum(c["blind"] for c in combo) / 5.0

        bot_c, sup_c = combo[3], combo[4]
        syn_pair = syn.get("BOTTOM", {}).get(bot_c["champion"], {}).get(sup_c["champion"])
        syn_pts = (syn_pair[0] - bot_c["strength"]) * 100 * 0.5 if syn_pair else 0.0

        ind_pts = sum((c["eff_wr"] - 0.5) * 100 + c["tier_pts"] * 1.5 for c in combo)
        balance_pts = 0.0
        notes = []
        if tank_n >= 1:
            balance_pts += 2.5
        else:
            balance_pts -= 3.5
            notes.append("No frontline tank")
        mixed_n = 5 - ap_n - ad_n
        # Mixed champions fill whichever side is missing.
        if ap_n + mixed_n >= 1 and ad_n + mixed_n >= 1 and ap_n <= 3 and ad_n <= 3:
            balance_pts += 2.0
        else:
            balance_pts -= 2.5
            notes.append("One-dimensional damage" if ap_n + mixed_n == 0 or ad_n + mixed_n == 0
                         else "Skewed AP/AD")
        if avg_blind >= 0.86:
            balance_pts += 1.5

        if enemy_profile:
            if enemy_profile["low_tank"] and comp_cls in ("Dive", "Poke", "Protect the carry"):
                balance_pts += 1.5
                notes.append("Exploits low enemy tank pool")
            if enemy_profile["heavy_melee"] and any(c["sits"].get("vs_melee", 0) >= 1.5 for c in combo):
                balance_pts += 1.5
                notes.append("Punishes enemy melee pools")
            if enemy_profile["heavy_ap"] and tank_n >= 1:
                balance_pts += 1.0

        total = round(ind_pts + syn_pts + balance_pts, 2)
        scored.append({
            "score": total,
            "comp_class": comp_cls,
            "ap": ap_n, "ad": ad_n, "tanks": tank_n,
            "avg_blind": round(avg_blind, 3),
            "bot_syn": round(syn_pts, 2),
            "notes": notes,
            "picks": {c["role"]: c["champion"] for c in combo},
        })

    scored.sort(key=lambda x: -x["score"])
    out, seen_cores = [], {}
    for s in scored:
        core = (s["comp_class"], s["picks"]["BOTTOM"], s["picks"]["UTILITY"])
        if seen_cores.get(core, 0) >= 1:
            continue
        seen_cores[core] = seen_cores.get(core, 0) + 1
        out.append(s)
        if len(out) >= top_k:
            break
    return out


def compute_bans(players: list[dict], ladder: dict) -> tuple[list[dict], list[dict]]:
    """Return (top generic threats against our pools, opponent ban-magnets targeting our players)."""
    mu = ladder["matchups"]
    threats = []
    for p in players:
        role = p["role"]
        top_pool = p["pool"][:4]
        pool_set = {x["champion"] for x in p["pool"]}
        role_rows = ladder["df"][ladder["df"]["role"] == role]
        for row in role_rows.to_dict(orient="records"):
            name = row["champion"]
            if name in pool_set:
                continue
            hurt = sum(
                max(0.0, pc["strength"] - mu.get(role, {}).get(pc["champion"], {}).get(name, [pc["strength"]])[0])
                for pc in top_pool
            ) / max(len(top_pool), 1) * 100
            p_enemy = 0.5 * row["pick_rate"]
            score = round(p_enemy * (max(0.0, (row["strength"] - 0.5) * 100) + hurt) * 10, 2)
            if score >= 0.4:
                threats.append({
                    "role": role,
                    "player": p["player"],
                    "champion": name,
                    "tier": row["tier"],
                    "pick_rate": row["pick_rate"],
                    "hurt_pts": round(hurt, 1),
                    "score": score,
                })
    threats.sort(key=lambda x: -x["score"])

    magnets = []
    for p in players:
        for e in p["pool"]:
            if e["my_games"] >= 15 and (e["my_wr"] or 0) >= 0.50:
                backups = [b["champion"] for b in p["pool"] if b["champion"] != e["champion"]][:2]
                magnets.append({
                    "role": p["role"],
                    "player": p["player"],
                    "champion": e["champion"],
                    "my_games": e["my_games"],
                    "my_wr": e["my_wr"],
                    "tier": e["tier"],
                    "backups": ", ".join(backups) or "—",
                })
    magnets.sort(key=lambda x: -(x["my_games"] * (x["my_wr"] or 0.5)))
    return threats[:12], magnets[:8]


def scout_matchup(allies: list[dict], enemies: list[dict], ladder: dict) -> dict:
    """Compare our 5 players vs an opponent 5-player roster: target bans, 5-lane plan, enemy profile."""
    mu = ladder["matchups"]
    target_bans = []
    lane_plan = []

    for ally, enemy in zip(allies, enemies):
        role = ally["role"]
        mu_role = mu.get(role, {})
        ally_top = ally["pool"][:4]
        enemy_top = enemy["pool"][:3]
        viable_enemy = sum(1 for e in enemy["pool"] if e["tier"] in ("S", "A", "B"))
        pinch_bonus = 3.0 if viable_enemy <= 3 else (1.5 if len(enemy["pool"]) <= 4 else 0.0)

        for ec in enemy["pool"]:
            comfort = (ec["eff_wr"] - 0.5) * 100 + min(4.0, ec["my_games"] * 0.08) + (2.0 if ec["planned"] else 0.0)
            hurt = sum(
                max(0.0, ac["strength"] - mu_role.get(ac["champion"], {}).get(ec["champion"], [ac["strength"]])[0])
                for ac in ally_top
            ) / max(len(ally_top), 1) * 100
            sole_gap = 2.0 if (ec["tank"] and sum(1 for x in enemy["pool"] if x["tank"]) == 1) else 0.0
            score = round(max(0.0, comfort) + hurt + pinch_bonus + sole_gap + ec["tier_pts"], 2)
            reasons = []
            if ec["my_games"] >= 5:
                reasons.append(f"{round((ec['my_wr'] or 0.5) * 100)}% ({ec['my_games']}g)")
            elif ec["planned"]:
                reasons.append("planned pool")
            else:
                reasons.append(f"{ec['tier']} meta")
            if pinch_bonus >= 3.0:
                reasons.append("pinches thin pool")
            if sole_gap:
                reasons.append("removes only tank")
            if hurt >= 0.8:
                reasons.append(f"-{hurt:.1f} pts vs your pool")
            target_bans.append({
                "role": role,
                "enemy_player": enemy["player"],
                "champion": ec["champion"],
                "tier": ec["tier"],
                "enemy_games": ec["my_games"],
                "enemy_wr": ec["my_wr"],
                "hurt_pts": round(hurt, 1),
                "score": score,
                "reason": " · ".join(reasons),
            })

        # Lane head-to-head: best ally responses vs enemy's top 3 likely champions
        best_picks = []
        for ac in ally["pool"][:6]:
            deltas = []
            for ec in enemy_top:
                m = mu_role.get(ac["champion"], {}).get(ec["champion"])
                deltas.append((m[0] - ac["strength"]) * 100 if m else 0.0)
            avg_mu = sum(deltas) / max(len(deltas), 1)
            tot = (ac["eff_wr"] - 0.5) * 100 + avg_mu + (ac["blind"] - 0.85) * 10
            best_picks.append((tot, avg_mu, ac))
        best_picks.sort(key=lambda x: -x[0])

        enemy_blind_ok = any(e["blind"] >= 0.88 for e in enemy_top)
        ally_blind_ok = any(a["blind"] >= 0.88 for a in ally["pool"][:3])
        if not enemy_blind_ok and best_picks and best_picks[0][1] >= 0.5:
            slot_call = "Hold for counter (R4/R5)"
        elif ally_blind_ok:
            slot_call = "Safe to blind (B1/B2)"
        else:
            slot_call = "Avoid early blind"

        lane_plan.append({
            "role": role,
            "ally_player": ally["player"],
            "enemy_player": enemy["player"],
            "enemy_top": [f"{e['champion']} ({e['my_games']}g)" if e["my_games"] else f"{e['champion']} ({e['tier']})"
                          for e in enemy_top],
            "enemy_gaps": enemy["gaps"],
            "ally_answers": [
                f"{ac['champion']} ({'+' if avg_mu >= 0 else ''}{avg_mu:.1f} vs lane)"
                for _, avg_mu, ac in best_picks[:3]
            ],
            "slot_call": slot_call,
        })

    target_bans.sort(key=lambda x: -x["score"])
    enemy_tanks = sum(1 for e in enemies if any(c["tank"] for c in e["pool"][:3]))
    enemy_melee = sum(1 for e in enemies if any(not ladder["info"].get(c["champion"], {}).get("ranged", True) for c in e["pool"][:2]))
    enemy_ap = sum(1 for e in enemies if any(c["dmg"] == "AP" for c in e["pool"][:2]))
    enemy_profile = {
        "low_tank": enemy_tanks <= 1,
        "heavy_melee": enemy_melee >= 3,
        "heavy_ap": enemy_ap >= 3,
        "tank_roles": enemy_tanks,
        "blind_gaps": sum(1 for e in enemies if any("blind" in g for g in e["gaps"])),
        "thin_roles": sum(1 for e in enemies if any("Thin" in g for g in e["gaps"])),
    }
    return {
        "enemies": enemies,
        "target_bans": target_bans[:12],
        "lane_plan": lane_plan,
        "profile": enemy_profile,
    }


def build(team: str, roster_path: Path, vs_path: Path | None, title: str | None, n_patches: int,
          fetch: bool = False, platform: str = "na1", max_matches: int = 80) -> dict:
    team = safe_name(team)
    roster = load_roster(roster_path)
    vs_roster = load_roster(vs_path) if vs_path else None
    if fetch:
        fetch_rosters([roster] + ([vs_roster] if vs_roster else []), platform, max_matches)

    ladder = build_ladder(n_patches)
    players = [analyze_player(slot, ladder) for slot in roster]
    enemies = [analyze_player(slot, ladder) for slot in vs_roster] if vs_roster else None
    scouting = scout_matchup(players, enemies, ladder) if enemies else None
    comps = score_team_comps(players, ladder, scouting["profile"] if scouting else None)
    bans, magnets = compute_bans(players, ladder)

    out_dir = TEAMS_DIR / team
    out_dir.mkdir(parents=True, exist_ok=True)

    pool_rows = [
        {k: v for k, v in e.items() if k not in ("worst", "sits", "tier_pts")}
        for p in players for e in p["pool"]
    ]
    pd.DataFrame(pool_rows).to_csv(out_dir / "roster_pools.csv", index=False)
    pd.DataFrame([
        {"rank": i + 1, "score": c["score"], "comp_class": c["comp_class"], "ap": c["ap"], "ad": c["ad"],
         "tanks": c["tanks"], "avg_blind": c["avg_blind"], "bot_syn": c["bot_syn"],
         **c["picks"], "notes": "; ".join(c["notes"])}
        for i, c in enumerate(comps)
    ]).to_csv(out_dir / "recommended_comps.csv", index=False)
    pd.DataFrame(scouting["target_bans"] if scouting else bans).to_csv(out_dir / "ban_targets.csv", index=False)
    if enemies:
        enemy_rows = [
            {k: v for k, v in e.items() if k not in ("worst", "sits", "tier_pts")}
            for p in enemies for e in p["pool"]
        ]
        pd.DataFrame(enemy_rows).to_csv(out_dir / "enemy_pools.csv", index=False)

    name_to_cid = {v["name"]: k for k, v in ladder["dd"].items()}
    champ_meta = {}
    for row in ladder["df"].to_dict(orient="records"):
        champ_meta.setdefault(row["role"], {})[row["champion"]] = {
            "cid": name_to_cid.get(row["champion"]),
            "dmg": row["dmg"], "tank": bool(row["tank"]), "blind": row["blind"],
            "tier": row["tier"], "strength": row["strength"], "arch": row["archetype"],
        }

    payload = {
        "team": team,
        "title": title or f"{team.replace('_', ' ').title()} — Team Draft Prep",
        "built": date.today().isoformat(),
        "patch": ladder["patch"],
        "crawl": ladder["crawl"],
        "players": players,
        "comps": comps,
        "bans": bans,
        "magnets": magnets,
        "scouting": scouting,
        "champ_meta": champ_meta,
        "synergy": ladder["synergy"],
    }
    html = TEMPLATE.read_text(encoding="utf-8").replace(
        "__DATA__", json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    )
    html_path = out_dir / f"{team}_team_prep.html"
    html_path.write_text(html, encoding="utf-8")
    return {"out_dir": out_dir, "html": html_path, "payload": payload}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--team", default="demo_roster", help="output folder under data/gold/teams/<team>/")
    ap.add_argument("--roster", type=Path, default=DEFAULT_ROSTER, help="CSV: role,player,label,pool[,riot_ids]")
    ap.add_argument("--vs", type=Path, help="optional enemy 5-player roster CSV for match scouting")
    ap.add_argument("--title", help="report header title")
    ap.add_argument("--patches", type=int, default=4, help="newest crawl patches to use (default 4)")
    ap.add_argument("--fetch", action="store_true", help="download Riot histories for any riot_ids in the CSV(s)")
    ap.add_argument("--platform", default="na1", help="Riot platform for --fetch (default na1)")
    ap.add_argument("--max-matches", type=int, default=80,
                    help="recent matches per queue per account when --fetch runs (0 = all, default 80)")
    a = ap.parse_args()

    res = build(a.team, a.roster, a.vs, a.title, a.patches, a.fetch, a.platform, a.max_matches)
    p = res["payload"]
    print(f"Team prep built for {p['team']} (crawl {p['crawl'][0]}-{p['crawl'][1]}, {p['crawl'][2]:,} games):")
    for pl in p["players"]:
        gaps = ", ".join(pl["gaps"]) if pl["gaps"] else "no critical gaps"
        print(f"  {pl['role']:8} {pl['player']:12} pool={len(pl['pool'])}  [{gaps}]")
    if p["scouting"]:
        tb = p["scouting"]["target_bans"]
        print(f"Opponent scouting ({len(p['scouting']['enemies'])} roles): top target bans = "
              + ", ".join(f"{b['champion']} ({b['enemy_player']})" for b in tb[:4]))
    if p["comps"]:
        c0 = p["comps"][0]
        print(f"Top 5-man comp ({c0['comp_class']}, score={c0['score']}): "
              + " / ".join(f"{r[:3]}={c0['picks'][r]}" for r in ROLES))
    print(f"-> {res['html']}")


if __name__ == "__main__":
    main()
