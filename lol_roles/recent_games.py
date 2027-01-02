"""Recent games page: totals and highlights of your newest games, then every one of them in a table.

    python -m lol_roles.recent_games --label me     # redraw it from my_games.parquet (my_comps does this on every update)

The totals compare your newest games with all the ones before them. Highlights come from the newest games only, and each
single-game card shows a different game.
"""
from __future__ import annotations

import argparse
import html
from pathlib import Path

import pandas as pd

from .my_comps import GOLD, POSITION_LABELS, SILVER
from .pool_art import Art, card

N = 40                  # newest games on the page
FEW_DEATHS = 5          # "under 5 deaths", as on the dashboard
MIN_STREAK, MIN_PLAYED = 3, 3
GRADES = ["S+", "S", "S-", "A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-"]
E = html.escape
pct = lambda x: f"{x * 100:.0f}%"


def newest_first(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(_id=df["match_id"].str.extract(r"(\d+)$")[0].astype("int64")).sort_values("_id", ascending=False)


def record(g: pd.DataFrame) -> str:
    w = int(g["win"].sum())
    return f"{w}-{len(g) - w}"


def totals(new: pd.DataFrame, old: pd.DataFrame) -> list[tuple[str, str, str]]:
    """(number, what it is, the same number before these games) for each tile."""
    kda = lambda g: f"{(g['kills'].sum() + g['assists'].sum()) / max(1, g['deaths'].sum()):.1f}"
    line = lambda g: f"{g['kills'].mean():.1f} / {g['deaths'].mean():.1f} / {g['assists'].mean():.1f}"
    lane = lambda g: g[~g["position"].isin(["UTILITY", "JUNGLE"])]
    few = lambda g: g[g["deaths"] < FEW_DEATHS]
    many = lambda g: g[g["deaths"] >= FEW_DEATHS]
    out = []

    def add(num, what: str, frame=lambda g: g) -> None:
        if len(frame(new)):
            out.append((num(frame(new)), what, f"{num(frame(old))} before" if len(frame(old)) else ""))

    out.append((record(new), f"{pct(new['win'].mean())} wins", f"{pct(old['win'].mean())} before" if len(old) else ""))
    add(kda, "KDA overall")
    add(line, "kills / deaths / assists a game")
    add(lambda g: pct(g["kill_participation"].mean()), "of your team's kills involve you")
    add(lambda g: f"{g['cs_per_min'].mean():.1f}", "CS a minute in lane roles", lane)
    for part, what in ((few, f"with under {FEW_DEATHS} deaths"), (many, f"with {FEW_DEATHS}+ deaths")):
        if len(part(new)):
            out.append((record(part(new)), f"{pct(part(new)['win'].mean())} wins {what}",
                        f"{pct(part(old)['win'].mean())} before" if len(part(old)) else ""))
    graded = new[new["grade"].isin(GRADES)]
    if len(graded):
        good = int(graded["grade"].isin(GRADES[:6]).sum())
        out.append((f"{good} of {len(graded)}", "graded games were A- or better", ""))
    return out


def best_streak(new: pd.DataFrame) -> pd.DataFrame:
    """Your longest run of wins in a row (the newest one on a tie)."""
    run = (new["win"] != new["win"].shift()).cumsum()
    wins = [g for _, g in new.groupby(run) if g["win"].iloc[0]]
    return max(wins, key=len) if wins else new.iloc[:0]


def highlights(new: pd.DataFrame, art: Art) -> str:
    out, used = [], set()
    day = lambda d: f"{pd.Timestamp(d):%b} {pd.Timestamp(d).day}"
    how = lambda r: f"{'Win' if r['win'] else 'Loss'} on {day(r['game_date'])}" + (f", grade {r['grade']}" if r["grade"] else "")

    def one(t: pd.DataFrame, kick: str, num, sub=how) -> None:
        for r in t.to_dict("records"):
            if r["match_id"] not in used:
                used.add(r["match_id"])
                out.append(card(art, r["champion"], kick, num(r), sub(r)))
                return

    score = lambda r: f"{r['kills']}/{r['deaths']}/{r['assists']}"
    won = new[new["win"].astype(bool)]
    graded = won[won["grade"].isin(GRADES)]
    rank = graded["grade"].map(GRADES.index)
    one(graded.assign(rank=rank).sort_values(["rank", "kda"], ascending=[True, False], kind="stable"), "Best game", score)
    one(won.sort_values("kda", ascending=False, kind="stable"), "Best KDA", lambda r: f"{r['kda']:.1f}",
        lambda r: f"{score(r)} · {how(r)}")
    one(new.sort_values("kills", ascending=False, kind="stable"), "Most kills", lambda r: f"{r['kills']} kills",
        lambda r: f"{score(r)} · {how(r)}")
    one(new.sort_values("assists", ascending=False, kind="stable"), "Most assists", lambda r: f"{r['assists']} assists",
        lambda r: f"{score(r)} · {how(r)}")
    s = best_streak(new)
    if len(s) >= MIN_STREAK:
        first, last = day(s["game_date"].min()), day(s["game_date"].max())
        names = " and ".join(s["champion"].value_counts().index[:2])
        out.append(card(art, s["champion"].mode().iloc[0], "Longest win streak", f"{len(s)} wins",
                        f"{first if first == last else first + ' to ' + last}, mostly {names}"))
    top = new["champion"].value_counts()
    if top.iloc[0] >= MIN_PLAYED:
        g = new[new["champion"] == top.index[0]]
        out.append(card(art, top.index[0], "Most played", record(g), f"{pct(g['win'].mean())} wins in {len(g)} games"))
    return f"<div class='cards'>{''.join(out)}</div>"


def table(new: pd.DataFrame) -> str:
    rows = "".join(
        f"<tr class='{'w' if g.win else 'l'}'><td>{g.game_date}</td><td>{E(g.queue)}</td><td><b>{E(g.champion)}</b></td>"
        f"<td>{E(POSITION_LABELS.get(g.position, str(g.position)))}</td><td>{'Win' if g.win else 'Loss'}</td><td>{g.kills}/{g.deaths}/{g.assists}</td>"
        f"<td>{g.kda:.1f}</td><td>{g.gold_earned:,}</td><td>{g.gold_per_min:.0f}</td><td>{g.cs_per_min:.1f}</td>"
        f"<td>{pct(g.kill_participation)}</td><td>{pct(g.damage_share)}</td><td>{pct(g.gold_share)}</td>"
        f"<td>{g.vision_score}</td><td>{E(g.grade) or '–'}</td><td>{g.duration_min:.0f}m</td></tr>" for g in new.itertuples())
    heads = ("Date", "Queue", "Champion", "Role", "Result", "K/D/A", "KDA", "Gold", "Gold/min", "CS/min", "Kill part.",
             "Dmg share", "Gold share", "Vision", "Grade", "Length")
    return f"<div class='scroll'><table><tr>{''.join(f'<th>{h}</th>' for h in heads)}</tr>{rows}</table></div>"


PAGE_CSS = """:root{color-scheme:dark;--bg:#0a0e13;--s1:#11161d;--line:#263240;--t:#eef1f4;--t2:#9aa6b2;--gold:#c8aa6e;--good:#5fd39a;--bad:#ff8a80}
*{box-sizing:border-box}body{font:14px/1.45 "Segoe UI",system-ui,sans-serif;margin:0 auto;max-width:1280px;padding:24px;background:var(--bg);color:var(--t)}
h1{font-size:28px;margin:0 0 2px}.hint{color:var(--t2);margin:0 0 16px;max-width:90ch}section{margin:28px 0}
.tiles{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(200px,1fr))}.tile{background:var(--s1);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.tile b{display:block;font-size:26px;line-height:1.2;font-variant-numeric:tabular-nums}.tile span{display:block}.tile small{color:var(--t2);font-size:12.5px}
.cards{grid-template-columns:repeat(3,1fr)!important}@media(min-width:1150px){.cards{grid-template-columns:repeat(6,1fr)!important}}@media(max-width:600px){.cards{grid-template-columns:repeat(2,1fr)!important}}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:5px 9px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{color:var(--t2);font-weight:600}th:nth-child(-n+5),td:nth-child(-n+5){text-align:left}tr.w td:nth-child(5){color:var(--good)}tr.l td:nth-child(5){color:var(--bad)}"""


def write_recent(df: pd.DataFrame, out: Path, n: int = N) -> None:
    df = newest_first(df)
    new, old = df.head(n), df.iloc[n:]
    if new.empty:
        return
    art = Art()
    tiles = "".join(f"<div class='tile'><b>{E(a)}</b><span>{E(b)}</span><small>{E(c)}</small></div>" for a, b, c in totals(new, old))
    cards = highlights(new, art)
    before = f"“Before” is your {len(old)} earlier games. " if len(old) else ""
    out.write_text(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Your recent games</title><style>{PAGE_CSS}{art.styles()}</style></head><body><h1>Your last {len(new)} games</h1>
<p class="hint">{new['game_date'].min()} to {new['game_date'].max()}. {before}A few wins either way move {len(new)} games a lot.</p>
<div class="tiles">{tiles}</div><section><h2 class="big">Top highlights</h2>{cards}</section>
<section><h2 class="big">Every game</h2><p class="hint">Shares are of your own team's total. The grade comes from the client's
end-of-game screen, saved while live champ select is running; games without one show –.</p>{table(new)}</section></body></html>""",
                   encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me")
    a = ap.parse_args()
    out = GOLD / "players" / a.label / "recent_games.html"
    write_recent(pd.read_parquet(SILVER / "players" / a.label / "my_games.parquet"), out)
    print(out)


if __name__ == "__main__":
    main()
