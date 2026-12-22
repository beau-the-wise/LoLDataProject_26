"""Validate draft recommendations and track post-game win rates over time.

    python -m lol_roles.draft_eval                # backtest + personal games + live draft outcomes (--label me)
    python -m lol_roles.draft_eval --label brother

Runs automatically at the end of patch_update.py, or anytime after my_history + my_comps.
Outputs (under data/gold/players/<label>/):
  draft_outcomes.csv       each logged live_lobby draft matched to its completed game in my_games.parquet
  draft_eval_summary.json  latest backtest + live win-rate summary
  draft_eval_history.csv   one row per snapshot so you can track sample size and win-rate trends over time
  Queue outcomes: drafts whose queued roles live_lobby saw (draft_log's queued / assigned / got) against the
  role-queue model's odds for what you queued. A check of the model on your own games, not a refit.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .champ_map import K_BASE, K_MU, K_SYN, ROLES, client_patch, load_ddragon, patch_key, shrink
from .my_comps import GOLD, SILVER, wilson


def _split_csv_names(val: str) -> set[str]:
    return {x.strip() for x in str(val or "").split(",") if x.strip()}


def backtest_ladder(n_train_patches: int = 3) -> dict:
    """Out-of-sample test: build tables on earlier crawl patches and score the newest held-out patch."""
    path = SILVER / "draft_picks.parquet"
    if not path.exists():
        return {}
    picks = pd.read_parquet(path)
    dd = load_ddragon()
    picks = picks[picks["queue"].eq(420) & picks["position"].isin(ROLES)].copy()
    picks["name"] = picks["champion_id"].map(lambda i: dd.get(i, {}).get("name")).fillna(picks["champion"])
    picks["win"] = picks["win"].astype(int)
    patches = sorted(picks["patch"].unique(), key=patch_key)
    if len(patches) < 2:
        return {}

    test_patch = patches[-1]
    train_patches = patches[-(n_train_patches + 1):-1]
    train = picks[picks["patch"].isin(train_patches)].copy()
    test = picks[picks["patch"] == test_patch].copy()

    role_agg = train.groupby(["position", "name"])["win"].agg(["size", "sum"]).reset_index()
    role_agg["wr"] = shrink(role_agg["sum"], role_agg["size"], 0.5, K_BASE)
    base_map = {(r.position, r.name): r.wr for r in role_agg.itertuples()}

    lane = train[["match_id", "team_id", "position", "name", "win"]]
    mu = lane.merge(lane, on=["match_id", "position"], suffixes=("", "_o"))
    mu = mu[mu["team_id"] != mu["team_id_o"]]
    mu_counts = mu.groupby(["position", "name", "name_o"])["win"].agg(["size", "sum"]).reset_index()

    bot = train[train["position"].isin(["BOTTOM", "UTILITY"])][["match_id", "team_id", "position", "name", "win"]]
    syn = bot.merge(bot, on=["match_id", "team_id"], suffixes=("", "_a"))
    syn = syn[syn["position"] != syn["position_a"]]
    syn_counts = syn.groupby(["position", "name", "name_a"])["win"].agg(["size", "sum"]).reset_index()

    t_lane = test[["match_id", "team_id", "position", "name", "win"]].merge(
        test[["match_id", "team_id", "position", "name"]], on=["match_id", "position"], suffixes=("", "_o")
    )
    t_lane = t_lane[t_lane["team_id"] != t_lane["team_id_o"]].copy()
    t_partner = test[test["position"].isin(["BOTTOM", "UTILITY"])][["match_id", "team_id", "position", "name"]].rename(
        columns={"position": "p_a", "name": "name_a"}
    )
    t_lane = t_lane.merge(t_partner, on=["match_id", "team_id"], how="left")
    t_lane = t_lane[t_lane["p_a"].isna() | (t_lane["p_a"] != t_lane["position"])].drop_duplicates(
        ["match_id", "team_id", "position"]
    )

    def run_cfg(k_mu: int, w_syn: float) -> dict:
        mg = mu_counts[mu_counts["size"] >= 4].copy()
        mg["base"] = [base_map.get((p, n), 0.5) for p, n in zip(mg["position"], mg["name"])]
        mg["d"] = (shrink(mg["sum"], mg["size"], mg["base"], k_mu) - mg["base"]) * 100
        mu_map = {(r.position, r.name, r.name_o): r.d for r in mg.itertuples()}

        syn_map = {}
        if w_syn:
            sg = syn_counts[syn_counts["size"] >= 4].copy()
            sg["base"] = [base_map.get((p, n), 0.5) for p, n in zip(sg["position"], sg["name"])]
            sg["d"] = (shrink(sg["sum"], sg["size"], sg["base"], K_SYN) - sg["base"]) * 100
            syn_map = {(r.position, r.name, r.name_a): r.d for r in sg.itertuples()}

        scores = []
        for r in t_lane.itertuples():
            b = (base_map.get((r.position, r.name), 0.5) - 0.5) * 100
            md = mu_map.get((r.position, r.name, r.name_o), 0.0)
            sd = syn_map.get((r.position, r.name, r.name_a), 0.0) if pd.notna(r.name_a) else 0.0
            scores.append(b + md + w_syn * sd)
        df = t_lane.assign(score=scores)
        df["q"] = pd.qcut(df["score"], 4, labels=["Q1", "Q2", "Q3", "Q4"])
        qm = df.groupby("q", observed=True)["win"].mean()
        p1 = df[df["win"] == 1][["match_id", "position", "score"]].rename(columns={"score": "w_s"})
        p0 = df[df["win"] == 0][["match_id", "position", "score"]].rename(columns={"score": "l_s"})
        pairs = p1.merge(p0, on=["match_id", "position"])
        return {
            "pairwise_acc": round(float((pairs["w_s"] > pairs["l_s"]).mean()), 4),
            "corr": round(float(df["score"].corr(df["win"])), 4),
            "q1_wr": round(float(qm["Q1"]), 4),
            "q4_wr": round(float(qm["Q4"]), 4),
            "q4_minus_q1_pp": round(float((qm["Q4"] - qm["Q1"]) * 100), 2),
        }

    return {
        "train_patches": f"{client_patch(train_patches[0])}-{client_patch(train_patches[-1])}",
        "test_patch": client_patch(test_patch),
        "test_games": int(test["match_id"].nunique()),
        "baseline_v1": run_cfg(k_mu=20, w_syn=0.0),
        "calibrated_v2": run_cfg(k_mu=K_MU, w_syn=0.5),
    }


def _wr_stats(df: pd.DataFrame) -> dict:
    n = int(len(df))
    w = int(df["win"].sum()) if n else 0
    lo, hi = wilson(w, n)
    return {
        "games": n,
        "wins": w,
        "win_rate": round(w / n, 4) if n else None,
        "ci_lo": round(lo, 4) if n else None,
        "ci_hi": round(hi, 4) if n else None,
    }


def match_live_drafts(label: str) -> tuple[pd.DataFrame, dict]:
    """Match logged live_lobby drafts to completed games in my_games.parquet."""
    log_path = GOLD / "players" / label / "draft_log.jsonl"
    my_path = SILVER / "players" / label / "my_games.parquet"
    if not log_path.exists():
        return pd.DataFrame(), {"logged_drafts": 0, "matched_games": 0}
    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not records:
        return pd.DataFrame(), {"logged_drafts": 0, "matched_games": 0}

    mg = pd.read_parquet(my_path).copy() if my_path.exists() else pd.DataFrame()
    if len(mg):
        mg["game_date_dt"] = pd.to_datetime(mg["game_date"])
        mg["ally_set"] = mg["my_team"].map(_split_csv_names)
        mg["enemy_set"] = mg["enemy_team"].map(_split_csv_names)

    used_matches: set[str] = set()
    rows = []
    for rec in records:
        at_lock = rec.get("at_lock") or {}
        final = rec.get("final") or {}
        draft_dt = pd.to_datetime(rec.get("date"))
        role = rec.get("role", "")
        pick = rec.get("my_pick", "")
        allies = set(final.get("allies") or [])
        enemies = set(final.get("enemy") or [])

        matched_row = None
        if len(mg) and pick:
            cand = mg[(mg["champion"] == pick) & (mg["position"] == role) & (~mg["match_id"].isin(used_matches))]
            if pd.notna(draft_dt):
                cand = cand[(cand["game_date_dt"] - draft_dt).abs().dt.days <= 1]
            best_overlap = -1
            for _, gr in cand.iterrows():
                overlap = len(allies & gr["ally_set"]) + len(enemies & gr["enemy_set"])
                min_needed = min(4, len(allies) + len(enemies))
                if overlap >= min_needed and overlap > best_overlap:
                    best_overlap = overlap
                    matched_row = gr

        if matched_row is not None:
            used_matches.add(matched_row["match_id"])

        top3 = at_lock.get("top3") or []
        top1 = top3[0] if top3 else None
        pool_top1 = at_lock.get("pool_top1")
        rank = at_lock.get("my_pick_rank")
        rows.append({
            "draft_id": rec.get("draft_id"),
            "date": rec.get("date"),
            "patch": rec.get("patch"),
            "scoring_version": rec.get("scoring_version", "v1"),
            "role": role,
            "slot": at_lock.get("slot"),
            "my_pick": pick,
            "top1": top1,
            "top3": ", ".join(top3),
            "pool_top1": pool_top1,
            "at_lock_rank": rank,
            "at_lock_score": at_lock.get("my_pick_score"),
            "followed_top1": bool(pick and top1 and pick == top1),
            "followed_top3": bool(pick and pick in top3),
            "followed_pool_top1": bool(pick and pool_top1 and pick == pool_top1),
            "match_id": matched_row["match_id"] if matched_row is not None else "",
            "win": bool(matched_row["win"]) if matched_row is not None else None,
        })

    out_df = pd.DataFrame(rows)
    matched = out_df[out_df["win"].notna()].copy()
    if len(matched):
        matched["win"] = matched["win"].astype(bool)

    summary = {
        "logged_drafts": int(len(out_df)),
        "matched_games": int(len(matched)),
        "unmatched_or_dodged": int(len(out_df) - len(matched)),
        "overall": _wr_stats(matched),
        "followed_top1": _wr_stats(matched[matched["followed_top1"]]),
        "followed_top3": _wr_stats(matched[matched["followed_top3"]]),
        "outside_top3": _wr_stats(matched[~matched["followed_top3"]]),
        "followed_pool_top1": _wr_stats(matched[matched["followed_pool_top1"]]),
    }
    return out_df, summary


def personal_history_check(label: str) -> dict:
    """Compare your historical picks against live.json role tiers/strength (excluding personal record bonus)."""
    live_path = GOLD / "players" / label / "champ_map" / "live.json"
    my_path = SILVER / "players" / label / "my_games.parquet"
    if not live_path.exists() or not my_path.exists():
        return {}
    live = json.loads(live_path.read_text(encoding="utf-8"))
    mg = pd.read_parquet(my_path).copy()
    mg = mg[mg["position"].isin(ROLES)].copy()
    if mg.empty:
        return {}

    by_role = {r: {c["champion"]: c for c in live["champs"] if c["role"] == r} for r in ROLES}
    tier_pts = {"OP": 5, "S": 4, "A": 3, "B": 2, "C": 1, "D": 0}

    def base_score(c: dict) -> float:
        s = tier_pts.get(c["tier"], 2) * 3 + (1 if c["tier_src"] == "SkillCapped" else 0)
        s += (c["strength"] - 0.5) * 100
        if c.get("small_sample") and c["tier_src"] != "SkillCapped":
            s -= 2
        return s

    top3_by_role = {
        r: {n for n, _ in sorted(cs.items(), key=lambda kv: -base_score(kv[1]))[:3]}
        for r, cs in by_role.items()
    }
    top_tier_by_role = {r: {n for n, c in cs.items() if c["tier"] in ("OP", "S", "A")} for r, cs in by_role.items()}
    mg["in_top3"] = [r.champion in top3_by_role.get(r.position, set()) for r in mg.itertuples()]
    mg["in_top_tier"] = [r.champion in top_tier_by_role.get(r.position, set()) for r in mg.itertuples()]
    mg["win"] = mg["win"].astype(bool)
    return {
        "games": int(len(mg)),
        "overall": _wr_stats(mg),
        "tier_OP_S_A": _wr_stats(mg[mg["in_top_tier"]]),
        "tier_B_C_D": _wr_stats(mg[~mg["in_top_tier"]]),
        "role_top3": _wr_stats(mg[mg["in_top3"]]),
    }


def _fmt_wr(s: dict) -> str:
    if not s or not s.get("games"):
        return "0 games"
    return f"{s['wins']}-{s['games'] - s['wins']} ({s['win_rate'] * 100:.1f}%, 95% CI {s['ci_lo'] * 100:.1f}-{s['ci_hi'] * 100:.1f}%)"


def queue_outcomes(label: str) -> dict:
    """Your real queue results (draft_log.jsonl: queued, assigned, got) next to what the role-queue model gave
    for them. predicted = the model's chance of the role you got; the mean over drafts should sit near the
    share of drafts that went that way. Dodged drafts count too (the role was assigned all the same)."""
    from .live_lobby import RoleOdds   # lazy: live_lobby is heavy and only this section needs it
    path = GOLD / "players" / label / "draft_log.jsonl"
    if not path.exists():
        return {"drafts": 0}
    recs = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    recs = [r for r in recs if r.get("got") and r.get("queued") and r.get("queue_id") == 420]
    odds, names = RoleOdds(), ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
    rows = []
    for r in recs:
        first, second = r["queued"]
        o = odds.lobby(first, second, None) if odds.D else None
        pred = None
        if o and r["assigned"] in names:
            pred = o["odds"][names.index(r["assigned"])]["est"]
        p_named = None
        if o:
            p_named = sum(x["est"] for x in o["odds"] if x["slot"] in ("primary", "secondary"))
        rows.append({"queued": f"{first}/{second}", "got": r["got"], "pred_of_result": pred, "pred_named": p_named})
    if not rows:
        return {"drafts": 0}
    df = pd.DataFrame(rows)
    named = df[df["pred_named"].notna() & ~df["queued"].str.contains("FILL")]
    return {
        "drafts": int(len(df)),
        "by_got": df["got"].value_counts().to_dict(),
        "by_queued": {k: g["got"].value_counts().to_dict() for k, g in df.groupby("queued")},
        # two named roles: how often you got one of them, vs how often the model said you would
        "named_roles": {"drafts": int(len(named)),
                        "got_one": int(named["got"].isin(["primary", "secondary"]).sum()),
                        "model_said": round(float(named["pred_named"].mean()), 3) if len(named) else None},
        "mean_pred_of_result": round(float(df["pred_of_result"].mean()), 3) if df["pred_of_result"].notna().any() else None,
    }


def evaluate(label: str) -> dict:
    out_dir = GOLD / "players" / label
    out_dir.mkdir(parents=True, exist_ok=True)

    ladder = backtest_ladder()
    personal = personal_history_check(label)
    outcomes_df, live_summary = match_live_drafts(label)
    queue = queue_outcomes(label)

    if len(outcomes_df):
        outcomes_df.to_csv(out_dir / "draft_outcomes.csv", index=False)

    summary = {
        "date": date.today().isoformat(),
        "label": label,
        "ladder_backtest": ladder,
        "personal_history": personal,
        "live_drafts": live_summary,
        "queue_outcomes": queue,
    }
    (out_dir / "draft_eval_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Append a snapshot to draft_eval_history.csv so trends can be tracked over time.
    hist_path = out_dir / "draft_eval_history.csv"
    row = {
        "date": summary["date"],
        "test_patch": ladder.get("test_patch", ""),
        "v1_acc": ladder.get("baseline_v1", {}).get("pairwise_acc"),
        "v2_acc": ladder.get("calibrated_v2", {}).get("pairwise_acc"),
        "v1_spread_pp": ladder.get("baseline_v1", {}).get("q4_minus_q1_pp"),
        "v2_spread_pp": ladder.get("calibrated_v2", {}).get("q4_minus_q1_pp"),
        "personal_games": personal.get("games", 0),
        "personal_wr": personal.get("overall", {}).get("win_rate"),
        "live_logged": live_summary.get("logged_drafts", 0),
        "live_matched": live_summary.get("matched_games", 0),
        "live_wr": live_summary.get("overall", {}).get("win_rate"),
        "top3_games": live_summary.get("followed_top3", {}).get("games", 0),
        "top3_wr": live_summary.get("followed_top3", {}).get("win_rate"),
        "off_top3_games": live_summary.get("outside_top3", {}).get("games", 0),
        "off_top3_wr": live_summary.get("outside_top3", {}).get("win_rate"),
    }
    hist = pd.read_csv(hist_path) if hist_path.exists() else pd.DataFrame()
    new_df = pd.DataFrame([row])
    if len(hist):
        same = (
            (hist["date"].astype(str) == row["date"])
            & (hist["test_patch"].astype(str) == str(row["test_patch"]))
            & (hist["live_matched"] == row["live_matched"])
            & (hist["personal_games"] == row["personal_games"])
        )
        hist = pd.concat([hist[~same], new_df], ignore_index=True)
    else:
        hist = new_df
    hist.to_csv(hist_path, index=False)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me", help="player label (data/gold/players/<label>/)")
    a = ap.parse_args()
    s = evaluate(a.label)

    print(f"=== Draft Evaluation ({a.label}, {s['date']}) ===")
    lb = s["ladder_backtest"]
    if lb:
        v1, v2 = lb["baseline_v1"], lb["calibrated_v2"]
        print(f"Ladder out-of-sample ({lb['train_patches']} -> {lb['test_patch']}, {lb['test_games']:,} games):")
        print(f"  v1 baseline   : pair_acc={v1['pairwise_acc']:.4f}  corr={v1['corr']:.4f}  Q4-Q1={v1['q4_minus_q1_pp']:+.2f}pp")
        print(f"  v2 calibrated : pair_acc={v2['pairwise_acc']:.4f}  corr={v2['corr']:.4f}  Q4-Q1={v2['q4_minus_q1_pp']:+.2f}pp")

    ph = s["personal_history"]
    if ph:
        print(f"Personal history ({ph['games']} ranked games vs current role tiers):")
        print(f"  Overall       : {_fmt_wr(ph['overall'])}")
        print(f"  OP/S/A tiers  : {_fmt_wr(ph['tier_OP_S_A'])}")
        print(f"  B/C/D tiers   : {_fmt_wr(ph['tier_B_C_D'])}")

    ld = s["live_drafts"]
    print(f"Live champ-select tracker ({ld['logged_drafts']} logged, {ld['matched_games']} matched to completed games):")
    if ld["matched_games"]:
        print(f"  All tracked   : {_fmt_wr(ld['overall'])}")
        print(f"  Followed Top3 : {_fmt_wr(ld['followed_top3'])}")
        print(f"  Outside Top3  : {_fmt_wr(ld['outside_top3'])}")
        print(f"  Pool Top 1    : {_fmt_wr(ld['followed_pool_top1'])}")
    else:
        print("  Run `python -m lol_roles.live_lobby` during ranked drafts, then `patch_update` / `my_history` + `my_comps` to match wins.")

    q = s["queue_outcomes"]
    print(f"Queue outcomes (solo/duo drafts with queued roles seen: {q['drafts']}):")
    if q["drafts"]:
        print(f"  Got           : {q['by_got']}")
        for k, v in q["by_queued"].items():
            print(f"  {k:<14}: {v}")
        nr = q["named_roles"]
        if nr["drafts"]:
            lo, hi = wilson(nr["got_one"], nr["drafts"])
            print(f"  Two named roles: got one {nr['got_one']}/{nr['drafts']} (95% {lo:.0%}-{hi:.0%}); "
                  f"model said {nr['model_said']:.0%}")
    else:
        print("  Starts filling in from drafts where live_lobby was open in the lobby (queued roles are read there).")


if __name__ == "__main__":
    main()
