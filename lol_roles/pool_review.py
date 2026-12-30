"""Champion pool review: which picks are ranked ready, which need work, and how each session went.

    python -m lol_roles.pool_review                      # --label me, all ranked games
    python -m lol_roles.pool_review --since-days 90      # recent form only
    python -m lol_roles.pool_review --queue solo --ready-deaths 5 --work-deaths 6   # try a bar

Run my_history and my_comps for the label first (auto_refresh does all three).

Buckets, one row per champion AND role (Senna ADC and Senna support are different picks):
    Needs work     averages the "needs work" deaths or more a game, whatever its win rate
    Ranked ready   averages under the "ready" deaths and wins at least the win rate you need
    Close          everything between: deaths between the two, or low deaths but not winning enough
    Keep playing   5 to 14 games and winning at least the rate you need: a signal to pursue in ranked, not proof yet
    Too few games  the rest under --min-games (15): no verdict, not ruled out

Pick score: which champion to pick, next to the buckets' "how am I playing it". Same points as live champ select's
game plan, from champ_map's live.json, in three parts:
    patch   tier (champ_map's TIER_STEP points a tier) plus ladder win rate over 50%
    blind   blind-pick safety; labels as in live champ select: 90%+ Blind pick, under 80% Counterpick, else Either
    you     your wins on it against what the ladder won with it on the patches you played (personal_edge.py, as in
            live champ select), older games counting less, shrunk by 25 games: with 5 recent games your record is 1/6
            of the win-rate estimate, with 25 half, with 75 three quarters. A buff moves the patch part, not this one.
Tier points don't fade as you play more, so a losing record can't sink an OP champion through points alone. Hence a
rule: PROVEN_GAMES (30) or more games with a losing record is labelled "Work on it first", whatever the tier.
Checked on 591 games to Dec 2026: champion records varied no more than luck would make them, so don't raise the
weight on your record without new evidence.
Early in a season champ_map's tier_trust shrinks the patch part, because tier lists are guesses until games come in.
Mastery and how often a champion is banned or taken are left to live champ select.

The deaths bar moves with you (BARS): ready under 5.5 / needs work 6.5+, then 5 / 6, then 4 / 5. When STEP_UP_AT (3)
picks are ranked ready, it steps down one level and stays there. The level is kept in pool_bar.json; only a full
run (no filters or --ready-deaths / --work-deaths) moves it. To reset it, delete that file.

Win rate you need: the break-even rate, LP lost per loss / (LP per win + LP per loss). It uses the LP changes
live_lobby logs (data/bronze/lobby_log/) once there are 5+ wins and 5+ losses; until then it assumes
+--lp-win / --lp-loss (20 / 20 = 50%).

Session: ranked games with less than --gap-hours (2) between one ending and the next starting. A session that
runs past midnight stays one session, dated by its first game. All times are this computer's local time.

Inputs:  data/silver/players/<label>/my_games.parquet, data/bronze/matches/ (start times), data/bronze/lobby_log/
Outputs: data/gold/players/<label>/pool_review.csv, sessions.csv, pool_review.html, pool_bar.json
"""
from __future__ import annotations

import argparse
import html
import json
import statistics
from datetime import datetime

import pandas as pd

from . import pool_art
from .live_lobby import patch_points
from .personal_edge import edge, record, with_expected
from .champ_map import client_patch
from .my_comps import BRONZE, GOLD, POSITION_LABELS, SILVER, load_ddragon, wilson

TIERS = ["IRON", "BRONZE", "SILVER", "GOLD", "PLATINUM", "EMERALD", "DIAMOND"]
DIVS = {"IV": 0, "III": 1, "II": 2, "I": 3}
BUCKETS = ["Ranked ready", "Keep playing", "Close", "Needs work", "Too few games"]
SIGNAL_GAMES = 5   # a winning record over this many games is a signal worth pursuing
MIN_LP_GAMES = 5
PROJECT_START = "2026-12-02"   # first commit
PROVEN_GAMES = 30   # a losing record over this many games outranks the tier list
SAFE_BLIND, RISKY_BLIND = 0.90, 0.80
BARS = [(5.5, 6.5), (5, 6), (4, 5)]   # (ranked ready under, needs work from) average deaths per game
STEP_UP_AT = 3                       # this many ranked-ready picks moves you to the next bar


def add_times(df: pd.DataFrame) -> pd.DataFrame:
    """Local start and end of each game, from the raw match files (my_games only keeps a UTC date)."""
    starts, ends = [], []
    for mid in df["match_id"]:
        info = json.loads((BRONZE / "matches" / f"{mid}.json").read_text(encoding="utf-8"))["info"]
        s = (info.get("gameStartTimestamp") or info["gameCreation"]) / 1000
        starts.append(datetime.fromtimestamp(s))
        ends.append(datetime.fromtimestamp(s + info["gameDuration"]))
    return df.assign(start=starts, end=ends).sort_values("start").reset_index(drop=True)


def add_sessions(df: pd.DataFrame, gap_hours: float) -> pd.DataFrame:
    """session number, game number within it, and losses in a row (this session) before each game."""
    new = (df["start"] - df["end"].shift()) > pd.Timedelta(hours=gap_hours)
    df = df.assign(session=new.cumsum() + 1)
    df["game_no"] = df.groupby("session").cumcount() + 1
    streak, run, prev = [], 0, None
    for s, win in zip(df["session"], df["win"]):
        run = 0 if s != prev else run
        streak.append(run)
        run, prev = (0 if win else run + 1), s
    return df.assign(losses_before=streak)


def lp_changes(events: list[dict]) -> tuple[list[int], list[int]]:
    """(LP gained per win, LP lost per loss) in solo/duo, from consecutive 'ranked' events exactly one game apart.
    Skipped: division changes and losses that end on 0 LP, because the change shown isn't the full change."""
    gains, losses, prev = [], [], None
    for e in events:
        q = e.get("RANKED_SOLO_5x5") or {}
        if q.get("tier") not in TIERS or q.get("division") not in DIVS or q.get("isProvisional"):
            prev = None
            continue
        if prev and (prev["tier"], prev["division"]) == (q["tier"], q["division"]):
            dw, dl = q["wins"] - prev["wins"], q["losses"] - prev["losses"]
            d = q["leaguePoints"] - prev["leaguePoints"]
            if (dw, dl) == (1, 0) and d > 0:
                gains.append(d)
            elif (dw, dl) == (0, 1) and d < 0 and q["leaguePoints"] > 0:
                losses.append(-d)
        prev = q
    return gains, losses


def this_season(events: list[dict]) -> list[dict]:
    """Events since the last ranked reset (your win + loss count dropped): LP gains differ from season to season."""
    start, prev = 0, None
    for i, e in enumerate(events):
        q = e.get("RANKED_SOLO_5x5") or {}
        n = (q.get("wins") or 0) + (q.get("losses") or 0)
        if prev is not None and n < prev:
            start = i
        prev = n
    return events[start:]


def rank_text(e: dict) -> str:
    q = e["RANKED_SOLO_5x5"]
    return f"{q['tier'].title()} {q['division']}, {q['leaguePoints']} LP"


def draft_timelines(ids: dict[int, str]) -> dict[int, list[dict]]:
    """game id -> each change in the tool's top 3 up to your lock-in, with the picks and bans that came just before.
    Champions only: the log also holds premades' names, which never leave it."""
    games: dict[int, list[dict]] = {}
    for f in sorted((BRONZE / "lobby_log").glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if '"champ_select"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("event") == "champ_select" and e.get("tool_top3") and e.get("game_id"):
                games.setdefault(e["game_id"], []).append(e)
    out = {}
    for gid, events in games.items():
        rows, seen, done = [], set(), False
        for e in events:
            s = e["session"]
            me, mine = s.get("localPlayerCellId"), {p.get("cellId") for p in s.get("myTeam") or []}
            new = {"ban": [], "ally": [], "enemy": []}
            lock, fresh = None, []
            for a in (x for group in s.get("actions") or [] for x in group):
                key = (a.get("type"), a.get("actorCellId"), a.get("championId"))
                if not a.get("completed") or a.get("type") not in ("pick", "ban") or key in seen:
                    continue
                fresh.append(key)
                name = ids.get(a.get("championId"), "")
                if a["type"] == "ban":
                    new["ban"].append(name)
                elif a.get("actorCellId") == me:
                    lock = name
                elif name:
                    new["ally" if a.get("actorCellId") in mine else "enemy"].append(name)
            # quiet changes wait for the next row, so no pick or ban is lost
            if rows and not lock and rows[-1]["top3"] == e["tool_top3"]:
                continue
            seen.update(fresh)
            rows.append({"t": e["t"][11:16], "top3": e["tool_top3"], "lock": lock, **new})
            if lock:
                done = True
                break
        if done:
            out[gid] = rows
    return out


def timeline_section(drafts: pd.DataFrame, lines: dict[int, list[dict]], n: int = 15) -> str:
    if not len(drafts) or not lines:
        return ""
    esc = lambda xs: html.escape(", ".join(xs))
    out, changed, total = "", 0, 0
    for r in drafts.sort_values("match_id", ascending=False).itertuples():
        rows = lines.get(int(str(r.match_id).split("_")[1]))
        if not rows:
            continue
        total += 1
        changed += len({x["top3"][0] for x in rows}) > 1
        if total > n:
            continue
        body = []
        for i, x in enumerate(rows):
            what = [f"{len([b for b in x['ban'] if b])} bans"] if any(x["ban"]) else []
            what += [f"your team: {esc(x['ally'])}"] if x["ally"] else []
            what += [f"enemy: {esc(x['enemy'])}"] if x["enemy"] else []
            what += [f"<b>you locked {html.escape(x['lock'])}</b>"] if x["lock"] else []
            top = ", ".join(f"<b>{html.escape(c)}</b>" if c == r.my_pick else html.escape(c) for c in x["top3"])
            body.append([x["t"], "; ".join(what) or ("draft opened" if i == 0 else "hovers changed"), top])
        rank = rows[-1]["top3"].index(r.my_pick) + 1 if r.my_pick in rows[-1]["top3"] else None
        out += (f"<details><summary>{r.date} {POSITION_LABELS.get(r.role, r.role)}: <b>{html.escape(r.my_pick)}</b>, "
                f"{'its #' + str(rank) if rank else 'outside its top 3'}, <span class='{'b0' if r.win else 'b3'}'>"
                f"{'win' if r.win else 'loss'}</span> {r.kills}/{r.deaths}/{r.assists}</summary>"
                + _table(["Time", "What changed", "Its top 3 after that"], body, {0, 1, 2}, 1) + "</details>")
    if not total:
        return ""
    return ("<section><h2>How its advice changed, draft by draft</h2><p>Each row is a change in the tool's top 3, up to your "
            f"lock-in. Your pick is in bold. Its #1 changed before you locked in {changed} of {total} drafts. Newest "
            f"{min(n, total)} shown.</p>{out}</section>")


def progress_section(df: pd.DataFrame, events: list[dict], label: str, ids: dict | None = None) -> str:
    """Where you started and where you are, plus how often you took the tool's advice (draft_eval's draft_outcomes)."""
    if label != "me":
        return ""
    ranked = [e for e in events if (e.get("RANKED_SOLO_5x5") or {}).get("tier") in TIERS]
    path = GOLD / "players" / label / "draft_outcomes.csv"
    drafts = pd.read_csv(path).dropna(subset=["win"]) if path.exists() else pd.DataFrame()
    out = ""
    if ranked:
        a, b = ranked[0], ranked[-1]
        out += (f"<p>Rank: <b>{rank_text(a)}</b> on {a['t'][:10]} (first logged) to <b>{rank_text(b)}</b> on {b['t'][:10]}.</p>")
    first = pd.Timestamp(PROJECT_START)
    periods = [("Before the project", df[df["start"] < first]), (f"Since it started ({PROJECT_START})", df[df["start"] >= first])]
    if len(drafts):
        live = pd.Timestamp(drafts["date"].min())
        periods.append((f"Since your first live draft ({live.date()})", df[df["start"] >= live]))
    for yr, g in df.groupby(df["patch"].map(lambda p: 2000 + int(client_patch(p).split(".")[0]))):
        periods.append((f"{yr} season", g))
    line = lambda n, s: [n, str(s["games"]), f"{s['wins']}-{s['losses']}", f"{s['win_rate'] * 100:.0f}% <small>{s['wr_lo'] * 100:.0f}-{s['wr_hi'] * 100:.0f}%</small>",
             f"{s['avg_deaths']:.1f}", f"{s['kda']:.1f}"]
    head = ["", "Games", "W-L", "Win rate, 95% range", "Deaths", "KDA"]
    out += _table(head, [line(n, stats(g)) for n, g in periods if len(g)], {0})
    drafts = drafts.merge(df, on="match_id", suffixes=("", "_game")) if len(drafts) else drafts
    if len(drafts):
        t1, t3 = (drafts[c].astype(str).str.lower().isin(["true", "1", "1.0"]) for c in ("followed_top1", "followed_top3"))
        drafts["win"] = drafts["win_game"].astype(bool)
        out += ("<h3 style='margin-top:16px'>Did you take the tool's advice?</h3>" + _table(["What you locked in"] + head[1:],
                [line(n, stats(drafts[m])) if m.any() else [n, "0", "", "", "", ""] for n, m in
                 (("Its #1 pick", t1), ("Its #2 or #3", t3 & ~t1), ("Something else", ~t3))], {0}))
        off = drafts[~t1].sort_values("draft_id", ascending=False).head(10)
        if len(off):
            out += ("<details><summary>Games where you didn't take its #1</summary>" + _table(["Date", "Role", "You picked", "Its #1", "Result", "K / D / A"],
                    [[str(r.date), POSITION_LABELS.get(r.role, r.role), html.escape(str(r.my_pick)), html.escape(str(r.top1)),
                      "Win" if r.win else "Loss", f"{r.kills} / {r.deaths} / {r.assists}"] for r in off.itertuples()], {0, 1, 2, 3, 4}) + "</details>")
    return ("<section><h2>Your progress</h2>" + out + "<p style='margin-top:10px'>The 95% ranges overlap a lot until there are "
            "a few hundred games on each side, so early differences may be luck.</p></section>"
            + (timeline_section(drafts, draft_timelines(ids)) if ids and len(drafts) else ""))


def load_ranked_events() -> list[dict]:
    out = []
    for f in sorted((BRONZE / "lobby_log").glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("event") == "ranked":
                out.append(e)
    return out


def target(events: list[dict], lp_win: float, lp_loss: float) -> dict:
    g, l = lp_changes(events)
    measured = len(g) >= MIN_LP_GAMES and len(l) >= MIN_LP_GAMES
    if measured:
        lp_win, lp_loss = statistics.mean(g), statistics.mean(l)
    return {"win": lp_win, "loss": lp_loss, "need": lp_loss / (lp_win + lp_loss), "measured": measured,
            "n_win": len(g), "n_loss": len(l)}


def stats(g: pd.DataFrame) -> dict:
    n, w = len(g), int(g["win"].sum())
    lo, hi = wilson(w, n)
    k, d, a = (g[c].sum() for c in ("kills", "deaths", "assists"))
    return {"games": n, "wins": w, "losses": n - w, "win_rate": w / n, "wr_lo": lo, "wr_hi": hi,
            "avg_kills": k / n, "avg_deaths": d / n, "avg_assists": a / n, "kda": (k + a) / max(1, d)}


def bucket(s: dict, need: float, ready: float, work: float, min_games: int) -> tuple[str, str]:
    if s["games"] < min_games:
        signal = s["games"] >= SIGNAL_GAMES and s["win_rate"] >= need
        return "Keep playing" if signal else "Too few games", f"{min_games - s['games']} more games to judge"
    if s["avg_deaths"] >= work:
        return "Needs work", "deaths" + ("" if s["win_rate"] >= need else " and win rate")
    if s["avg_deaths"] >= ready:
        return "Close", "deaths" + ("" if s["win_rate"] >= need else " and win rate")
    if s["win_rate"] < need:
        return "Close", "win rate"
    return "Ranked ready", "" if s["wr_lo"] >= need else "not proven yet: range dips below break-even"


def pool_table(df: pd.DataFrame, need: float, ready: float, work: float, min_games: int, ladder: dict,
               trust: float = 1.0) -> pd.DataFrame:
    rows = []
    for (champ, pos), g in df.groupby(["champion", "position"], observed=True):
        s = stats(g)
        b, why = bucket(s, need, ready, work, min_games)
        role = POSITION_LABELS.get(pos, pos)
        rows.append({"bucket": b, "champion": champ, "role": role, **s,
                     **pick_parts(ladder.get((champ, role)), s["wins"], s["games"], edge(*record(g)), trust),
                     "last10_deaths": g["deaths"].tail(10).mean(), "last10_wins": int(g["win"].tail(10).sum()),
                     "last_played": g["start"].max().date(), "fix": why})
    t = pd.DataFrame(rows)
    t["bucket"] = pd.Categorical(t["bucket"], BUCKETS, ordered=True)
    return t.sort_values(["bucket", "games"], ascending=[True, False]).reset_index(drop=True)


def load_ladder(label: str) -> tuple[dict, float]:
    """(champion, role label) -> champ_map's ladder numbers (empty until champ_map has run), and its tier_trust."""
    try:
        d = json.loads((GOLD / "players" / label / "champ_map" / "live.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, 1.0
    return ({(c["champion"], POSITION_LABELS.get(c["role"], c["role"])): c for c in d["champs"]},
            d.get("tier_trust", 1.0))


def pick_parts(c: dict | None, wins: int, games: int, my_edge: float, trust: float = 1.0) -> dict:
    if not c:
        return {"tier": "", "blind_safe": None, "pick_as": "", "pts_patch": None, "pts_blind": None, "pts_you": None,
                "pick_score": None, "ladder_games": None}
    patch = patch_points(c, trust)
    blind = (c["blind"] - 0.85) * 15 * 1.7   # the game plan's first-pick weight
    you = my_edge * 100
    losing = games >= PROVEN_GAMES and wins * 2 < games
    return {"tier": c["tier"], "blind_safe": c["blind"],
            "pick_as": "Work on it first" if losing else "Blind pick" if c["blind"] >= SAFE_BLIND else "Counterpick" if c["blind"] < RISKY_BLIND else "Either",
            "pts_patch": patch, "pts_blind": blind, "pts_you": you, "pick_score": patch + blind + you,
            "ladder_games": c["games"]}


def load_bar(path) -> int:
    try:
        return min(max(int(json.loads(path.read_text(encoding="utf-8"))["level"]), 0), len(BARS) - 1)
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def session_table(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for sid, g in df.groupby("session"):
        champs = ", ".join(f"{c} {int(x.sum())}-{int((~x).sum())}" for c, x in
                           sorted(((c, x["win"].astype(bool)) for c, x in g.groupby("champion")),
                                  key=lambda t: -len(t[1])))
        rows.append({"session": sid, "date": g["start"].iloc[0].date(), "day": g["start"].iloc[0].strftime("%a"),
                     "from": g["start"].iloc[0].strftime("%H:%M"), "to": g["end"].iloc[-1].strftime("%H:%M"),
                     **stats(g), "champions": champs})
    return pd.DataFrame(rows).iloc[::-1].reset_index(drop=True)


def splits(df: pd.DataFrame) -> dict[str, list[tuple[str, dict]]]:
    pick = lambda pairs: [(name, stats(df[m])) for name, m in pairs if m.any()]
    d, no, lb = df["deaths"], df["game_no"], df["losses_before"]
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    first = df.groupby("session")["start"].transform("min").dt.weekday
    return {
        "Win rate by deaths in the game": pick([("0-3 deaths", d <= 3), ("4 deaths", d == 4), ("5-6 deaths", d.between(5, 6)),
                                                ("7-8 deaths", d.between(7, 8)), ("9+ deaths", d >= 9)]),
        "By game number in the session": pick([(f"Game {i}", no == i) for i in range(1, 5)] + [("Game 5+", no >= 5)]),
        "After losses in a row (same session)": pick([("0", lb == 0), ("1", lb == 1), ("2", lb == 2), ("3+", lb >= 3)]),
        "By day the session started": pick([(n, first == i) for i, n in enumerate(days)]),
    }


# ---------------------------------------------------------------- page
CSS = """:root{color-scheme:dark;--bg:#0a0e13;--s1:#11161d;--line:#263240;--t:#eef1f4;--t2:#9aa6b2;--gold:#c8aa6e;
--good:#3fbf55;--mid:#d9a53a;--bad:#ef6a6a}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--t);
font:14px/1.45 "Segoe UI",system-ui,sans-serif}main,header{padding:16px 32px;max-width:1280px}h1{margin:12px 0 4px;
color:var(--gold);font-size:26px;font-weight:600}h2{font-size:17px;margin:0 0 4px}h3{font-size:14px;margin:0 0 6px}
p{color:var(--t2);margin:0 0 12px;max-width:85ch}section{background:var(--s1);border:1px solid var(--line);
border-radius:12px;padding:18px 20px;margin-top:18px}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{padding:5px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap;
font-variant-numeric:tabular-nums}th{color:var(--t2);font-weight:600;font-size:12px}.l{text-align:left}
td.wrap{white-space:normal;min-width:220px}small{color:var(--t2)}.tiles,.grid{display:grid;gap:18px 28px;
grid-template-columns:repeat(auto-fit,minmax(200px,1fr))}.grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,460px),1fr))}
.grid>*{min-width:0}.tile b{display:block;font-size:26px}.tile span{color:var(--t2);font-size:12.5px}.b0{color:var(--good)}
details{margin:6px 0}summary{cursor:pointer}.b1{color:#5aa9f5}.b2{color:var(--mid)}.b3{color:var(--bad)}.b4{color:var(--t2)}
@media(max-width:700px){main,header{padding:12px 16px}.grid{grid-template-columns:1fr}}"""


def _table(head: list[str], rows: list[list[str]], left: set[int], wrap: int = -1) -> str:
    cls = lambda i: " class='" + " ".join(["l"] * (i in left) + ["wrap"] * (i == wrap)) + "'" if i in left else ""
    return ("<div class='scroll'><table><tr>" + "".join(f"<th{cls(i)}>{h}</th>" for i, h in enumerate(head)) + "</tr>"
            + "".join("<tr>" + "".join(f"<td{cls(i)}>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
            + "</table></div>")


def pick_section(pool: pd.DataFrame, art: pool_art.Art, trust: float = 1.0) -> str:
    t = pool[pool["pick_score"].notna() & (pool["games"] >= SIGNAL_GAMES)]
    t = t.assign(work=t["pick_as"] == "Work on it first").sort_values(["work", "pick_score"], ascending=[True, False])
    if t.empty:
        return ""
    sg = lambda x: f"{x:+.1f}"
    out = ""
    for role in ["ADC", "Support", "Top", "Jungle", "Mid"]:
        rows = [[f"<b>{html.escape(r['champion'])}</b>", r["pick_as"], f"<b>{r['pick_score']:.1f}</b>", r["tier"],
                 f"{r['blind_safe'] * 100:.0f}%" , sg(r["pts_patch"]), sg(r["pts_blind"]), sg(r["pts_you"]),
                 f"{r['wins']}-{r['losses']}", str(r["bucket"]), "few ladder games" if r["ladder_games"] < 300 else ""]
                for r in t[t["role"] == role].to_dict("records")]
        if rows:
            out += f"<h3 style='margin-top:14px'>{role}</h3>" + _table(["Champion", "Pick as", "Pick score", "Tier", "Blind safe",
                   "Patch pts", "Blind pts", "Your pts", "You", "Pool", ""], rows, {0, 1, 9, 10})
    return ("<section><h2 class='big'>What to pick</h2>" + pool_art.top_picks(pool, art) + "<details><summary>Every pick, and how it's scored</summary><p>Champions you have 5+ games on. The score adds up the patch (tier and ladder win "
            "rate), blind-pick safety and your own record (against the ladder on the patches you played, older games counting less). Your record counts for little at 5 recent games and for half of the "
            "win-rate part at 25. A losing record over 30+ games shows Work on it first, whatever the tier. " + (f"<b>Early season: tiers count {trust:.0%} until there is enough new ladder data.</b> " 
            if trust < 1 else "") + "Read it as a ranking, not a promise. The pools below say how you're playing each one.</p>" + out + "</details></section>")


def render(df, pool, sess, tgt, args, events=()) -> str:
    pc = lambda x: f"{x * 100:.0f}%"
    rng = lambda s: f"{pc(s['win_rate'])} <small>{pc(s['wr_lo'])}-{pc(s['wr_hi'])}</small>"
    kda = lambda s: f"{s['avg_kills']:.1f} / {s['avg_deaths']:.1f} / {s['avg_assists']:.1f}"
    allg = stats(df)
    about = {"Ranked ready": f"Under {args.ready_deaths:g} deaths a game and winning at least {tgt['need'] * 100:.1f}%.",
             "Close": f"{args.ready_deaths:g} to {args.work_deaths:g} deaths a game, or low deaths without the wins.",
             "Needs work": f"{args.work_deaths:g} or more deaths a game.",
             "Keep playing": f"Winning so far, but under {args.min_games} games in that role. Signals to pursue in ranked, not proof yet.",
             "Too few games": f"Under {args.min_games} games in that role, so no verdict. None of these are ruled out."}
    score = lambda r: "" if pd.isna(r["pick_score"]) else f"{r['pick_score']:.1f}"
    art = pool_art.Art()
    ranked = [e for e in events if (e.get("RANKED_SOLO_5x5") or {}).get("tier") in TIERS]
    climb = tuple(rank_text(e).split(",")[0] for e in (ranked[0], ranked[-1])) if ranked else None
    top = pool_art.banner(df, pool, art, climb, PROJECT_START)
    top += pool_art.constellation(pool, art, {b: about[b] for b in BUCKETS}, tgt["need"], args.ready_deaths) + pool_art.highlights(df, pool, art)
    parts = []
    for i, b in enumerate(BUCKETS):
        t = pool[pool["bucket"] == b].to_dict("records")
        rows = [[f"<b>{html.escape(r['champion'])}</b>", r["role"], str(r["games"]), rng(r), kda(r), f"{r['kda']:.1f}",
                 f"{r['last10_deaths']:.1f}", f"{r['last10_wins']} of {min(10, r['games'])}", str(r["last_played"]), score(r),
                 r["pick_as"], r["fix"]]
                for r in t]
        body = _table(["Champion", "Role", "Games", "Win rate, 95% range", "Avg K / D / A", "KDA", "Deaths, last 10",
                       "Wins, last 10", "Last played", "Pick score", "Pick as", "What's holding it back"], rows, {0, 1, 11, 12}) if rows else "<p>None right now.</p>"
        if b == "Too few games" or not t:
            inner = f"<p>{about[b]}</p>{body}"
            inner = f"<details><summary>Show them</summary>{inner}</details>" if t else inner
        else:
            inner = (f"<p>{about[b]}</p>{pool_art.pool_cards(t, art, tgt['need'], args.ready_deaths)}"
                     f"<details><summary>All the numbers</summary>{body}</details>")
        parts.append(f"<section id='pool{i}'><h2 class='big b{i}'>{b} ({len(t)})</h2>{inner}</section>")
    parts.append(pick_section(pool, art, args.trust))
    lp = (f"Your logged average: +{tgt['win']:.1f} LP per win, -{tgt['loss']:.1f} per loss" if tgt["measured"] else
          f"Assumes +{tgt['win']:g} / -{tgt['loss']:g} LP. Logged so far: {tgt['n_win']} wins, {tgt['n_loss']} losses (needs 5 of each)")
    tiles = [("Win rate you need to climb", f"over {tgt['need'] * 100:.1f}%", lp),
             ("Your win rate", f"{allg['win_rate'] * 100:.1f}%", f"{allg['wins']}-{allg['losses']} in {allg['games']} games"),
             ("Deaths per game", f"{allg['avg_deaths']:.1f}", f"KDA {allg['kda']:.1f}"),
             ("Games per session", f"{len(df) / len(sess):.1f}", f"{len(sess)} sessions")]
    split = "".join(f"<div><h3>{n}</h3>" + _table(["", "Games", "Win rate, 95% range", "Deaths", "KDA"],
                    [[k, str(s["games"]), rng(s), f"{s['avg_deaths']:.1f}", f"{s['kda']:.1f}"] for k, s in v], {0}) + "</div>"
                    for n, v in splits(df).items())
    srows = [[f"{r['day']} {r['date']}", f"{r['from']}-{r['to']}", str(r["games"]), f"{r['wins']}-{r['losses']}",
              pc(r["win_rate"]), kda(r), f"{r['kda']:.1f}", html.escape(r["champions"])] for r in sess.head(40).to_dict("records")]
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Champion pool review</title><style>{CSS}{art.styles()}</style></head><body><header><h1>Champion pool review</h1>
<p>{args.queue_text}, {df['start'].min().date()} to {df['start'].max().date()}. Updated {datetime.now():%Y-%m-%d %H:%M}. {args.bar_text}</p></header><main>
{top}
{''.join(parts)}
<section class="tiles">{''.join(f"<div class='tile'><span>{a}</span><b>{b}</b><span>{c}</span></div>" for a, b, c in tiles)}</section>
{progress_section(df, list(events), args.label, args.ids)}
<section><h2>What goes with winning</h2><p>Deaths and losses feed each other: losing games also cause deaths, so read this as a
pattern, not proof. Where the 95% ranges overlap a lot, the difference may be luck.</p><div class="grid">{split}</div></section>
<section><h2>Sessions</h2><p>Newest {len(srows)} of {len(sess)}. A new session starts after a break of {args.gap_hours:g}+ hours. All of them are in sessions.csv.</p>
{_table(["Day", "Time", "Games", "W-L", "Win rate", "Avg K / D / A", "KDA", "Champions (W-L)"], srows, {0, 1, 7}, 7)}</section>
</main></body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me")
    ap.add_argument("--queue", choices=["all", "solo", "flex"], default="all")
    ap.add_argument("--since-days", type=int, default=0, help="only games from the last N days (0 = all)")
    ap.add_argument("--ready-deaths", type=float, help="try a bar for this run (default: your current one)")
    ap.add_argument("--work-deaths", type=float, help="as above, for needs work")
    ap.add_argument("--min-games", type=int, default=15)
    ap.add_argument("--gap-hours", type=float, default=2)
    ap.add_argument("--lp-win", type=float, default=20, help="LP per win until enough is logged")
    ap.add_argument("--lp-loss", type=float, default=20, help="LP per loss until enough is logged")
    args = ap.parse_args()
    out = GOLD / "players" / args.label
    level = load_bar(out / "pool_bar.json")
    full_run = args.ready_deaths is None and args.work_deaths is None and args.queue == "all" and not args.since_days \
        and args.min_games == ap.get_default("min_games")
    args.ready_deaths = BARS[level][0] if args.ready_deaths is None else args.ready_deaths
    args.work_deaths = BARS[level][1] if args.work_deaths is None else args.work_deaths
    if args.ready_deaths > args.work_deaths:
        raise SystemExit("--ready-deaths can't be above --work-deaths")
    src = SILVER / "players" / args.label / "my_games.parquet"
    if not src.exists():
        raise SystemExit(f"{src} not found: run my_history and my_comps with --label {args.label} first.")
    # sessions are cut on every ranked game first, so filtering to one queue can't split or renumber them
    df = add_sessions(add_times(with_expected(pd.read_parquet(src))), args.gap_hours)
    if args.queue != "all":
        df = df[df["queue"] == {"solo": "Solo/Duo", "flex": "Flex"}[args.queue]]
    if args.since_days:
        df = df[df["start"] >= pd.Timestamp.now() - pd.Timedelta(days=args.since_days)]
    if df.empty:
        raise SystemExit("No games match those filters.")
    args.queue_text = {"all": "Ranked solo and flex", "solo": "Ranked solo/duo", "flex": "Ranked flex"}[args.queue]

    # the LP log comes from this computer's League client, so it only describes your own label
    events = load_ranked_events() if args.label == "me" else []
    tgt = target(this_season(events), args.lp_win, args.lp_loss)
    ladder, args.trust = load_ladder(args.label)
    args.ids = {k: v["name"] for k, v in load_ddragon().items()}
    pool = pool_table(df, tgt["need"], args.ready_deaths, args.work_deaths, args.min_games, ladder, args.trust)
    out.mkdir(parents=True, exist_ok=True)
    n_ready = int((pool["bucket"] == "Ranked ready").sum())
    args.bar_text = f"Bar: ranked ready under {args.ready_deaths:g} deaths a game, needs work from {args.work_deaths:g}."
    if full_run:
        if n_ready >= STEP_UP_AT and level < len(BARS) - 1:
            level += 1
            args.ready_deaths, args.work_deaths = BARS[level]
            pool = pool_table(df, tgt["need"], args.ready_deaths, args.work_deaths, args.min_games, ladder, args.trust)
            args.bar_text = (f"New bar! {n_ready} picks cleared the last one, so ranked ready is now under "
                             f"{args.ready_deaths:g} deaths a game and needs work starts at {args.work_deaths:g}.")
        elif level < len(BARS) - 1:
            args.bar_text += (f" {n_ready} of {STEP_UP_AT} picks needed to move it to {BARS[level + 1][0]:g}.")
        (out / "pool_bar.json").write_text(json.dumps({"level": level, "ready_under": args.ready_deaths,
                                                       "needs_work_from": args.work_deaths}), encoding="utf-8")
    sess = session_table(df)
    pool.round(3).to_csv(out / "pool_review.csv", index=False)
    sess.round(3).to_csv(out / "sessions.csv", index=False)
    (out / "pool_review.html").write_text(render(df, pool, sess, tgt, args, events), encoding="utf-8")

    print(f"{len(df)} games, newest {df['start'].max():%Y-%m-%d %H:%M}. Win rate {df['win'].mean():.1%}; "
          f"break-even {tgt['need']:.1%} ({'from your logged LP' if tgt['measured'] else 'assumed LP'})\n{args.bar_text}\n")
    for b in BUCKETS[:-1]:
        print(b + ":")
        for r in pool[pool["bucket"] == b].to_dict("records"):
            print(f"  {r['champion']} {r['role']}: {r['games']} games, {r['win_rate']:.0%} wins, "
                  f"{r['avg_deaths']:.1f} deaths, {r['kda']:.1f} KDA" + (f" ({r['fix']})" if r["fix"] else "")
                  + ("" if pd.isna(r["pick_score"]) else f" | pick score {r['pick_score']:.1f}, {r['pick_as'].lower()}"))
    print(f"\nOpen {out / 'pool_review.html'}")


if __name__ == "__main__":
    main()
