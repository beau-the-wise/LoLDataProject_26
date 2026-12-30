"""Champion art for the pages, and the pool review's showpiece parts: champion art, the banner, the constellation, the highlights and the champion cards.

Art is Riot's own, from Data Dragon. Each picture is downloaded once to data/bronze/ddragon/art/ and written into the
page itself, so the page still opens offline. A picture that can't be downloaded leaves a plain dark card.
"""
from __future__ import annotations

import base64
import html
import json
import math
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

from .my_comps import BRONZE, POSITION_LABELS

ART_URL = "https://ddragon.leagueoflegends.com/cdn/img/champion"
ROLES = ["ADC", "Support", "Top", "Jungle", "Mid"]
RECENT_DAYS = 30        # "right now" in the banner and the best recent game
FORM_DAYS = 60          # a hot streak has to be at least this fresh
MIN_GAMES = 15          # win rate and kills highlights need this many games

CSS = """
.hero{position:relative;overflow:hidden;border-radius:16px;border:1px solid #c8aa6e66;background:#141b24 center 20%/cover;
min-height:320px;display:flex;align-items:flex-end;margin-top:8px}.hero:before{content:"";position:absolute;inset:0;
background:linear-gradient(90deg,#0a0e13f2 0,#0a0e13b8 38%,#0a0e1300 75%),linear-gradient(0deg,#0a0e13d9 0,#0a0e1300 55%)}
.hero>div{position:relative;padding:28px 32px;width:100%}.kick{color:var(--gold);font-size:12.5px;font-weight:700;
letter-spacing:.12em;text-transform:uppercase}.hero h2{font-size:clamp(38px,6vw,68px);line-height:1;margin:6px 0 10px;
font-weight:800;letter-spacing:-.02em}.hero p{color:var(--t);font-size:16px;max-width:52ch}.wins{display:flex;flex-wrap:wrap;
gap:14px 36px;margin-top:18px}.wins b{display:block;font-size:24px;line-height:1.2}.wins span{color:#c3ccd5;font-size:12.5px}
.big{font-size:24px!important;font-weight:700;margin-bottom:12px!important}.cards{display:grid;gap:14px;
grid-template-columns:repeat(auto-fill,minmax(180px,1fr))}.card{position:relative;overflow:hidden;border-radius:12px;
border:1px solid var(--line);min-height:300px;display:flex;align-items:flex-end;background:#18202a}
.pic{position:absolute;inset:0;background-position:center 12%;background-size:cover;transition:transform .35s}.card:hover .pic{transform:scale(1.05)}
.card:hover{border-color:var(--gold)}.card:after{content:"";position:absolute;inset:0;
background:linear-gradient(0deg,#0a0e13fa 0,#0a0e13d9 34%,#0a0e1300 70%)}.card>div:last-child{position:relative;z-index:1;
padding:14px;width:100%}.card h3{font-size:19px;line-height:1.15;margin:2px 0 0;font-weight:700}.card .num{font-size:30px;
font-weight:800;line-height:1.1;margin-top:4px}.card .sub{color:#c3ccd5;font-size:12.5px;margin-top:3px}
.card .next{color:var(--gold);font-size:12.5px;font-weight:600;margin-top:6px}.pool .card{min-height:290px}.card .kick{text-shadow:0 0 5px #000,0 1px 3px #000,0 0 10px #000}
.pool .num{font-size:24px}section details{margin-top:14px}
.sky{background:radial-gradient(ellipse at 50% 0,#1b2a3d 0,#0d131b 65%);border-color:#c8aa6e55}
.groups{display:flex;flex-wrap:wrap;justify-content:space-evenly;align-items:flex-start;gap:26px 30px;margin:18px 0 10px}
.group{text-align:center}.group>a{font-size:16px;font-weight:700;text-decoration:none}.group>a:hover{text-decoration:underline}
.group>small{display:block;margin-bottom:8px}.field{position:relative;margin:0 auto}.field svg{position:absolute;inset:0;
width:100%;height:100%;stroke:#c8aa6e;stroke-opacity:.4;stroke-width:1.5}.orb{position:absolute;padding:0;border-radius:50%;
border:3px solid var(--ring);background:#18202a center 9%/135%;cursor:pointer;box-shadow:0 0 16px -2px var(--ring);
transition:transform .2s,opacity .2s}.orb span{position:absolute;top:calc(100% + 4px);left:50%;transform:translateX(-50%);
white-space:nowrap;font:600 11.5px "Segoe UI",system-ui,sans-serif;color:var(--t);text-shadow:0 1px 3px #000,0 0 3px #000}
.orb.star{border:0;background:var(--ring);box-shadow:0 0 8px var(--ring)}.orb:hover,.orb:focus-visible{transform:scale(1.14);z-index:2}
.orb:focus-visible{outline:2px solid #fff;outline-offset:3px}.groups:has(.orb:hover) .orb:not(:hover){opacity:.5}
.key{display:flex;flex-wrap:wrap;gap:6px 20px;color:#c3ccd5;font-size:12.5px;justify-content:center}.key i{display:inline-block;
width:11px;height:11px;border-radius:50%;margin-right:6px;vertical-align:-1px}#tip{position:fixed;z-index:9;pointer-events:none;
background:#0a0e13f7;border:1px solid var(--gold);border-radius:10px;padding:12px 14px;width:230px;box-shadow:0 8px 30px #000a}
#tip[hidden]{display:none}#tip b{font-size:16px}#tip div{white-space:pre-line;color:#c3ccd5;font-size:13px;margin-top:4px}
#tip em{display:block;color:var(--gold);font-style:normal;font-weight:600;font-size:13px;margin-top:6px}
@media(max-width:700px){.field{zoom:.85}.hero{min-height:320px}.hero>div{padding:20px}.cards{grid-template-columns:repeat(2,1fr);gap:10px}
.card .num{font-size:24px}}@media(prefers-reduced-motion:reduce){.orb{transition:none}.card .pic{transition:none}.card:hover .pic{transform:none}}"""


class Art:
    """Pictures the page uses. Each one is stored once, as a CSS class, however many cards show it."""

    def __init__(self):
        self.css: dict[str, str] = {}
        self.offline = False
        self.version = ""
        files = sorted((BRONZE / "ddragon").glob("*/champion.json"),
                       key=lambda p: [int(x) for x in p.parent.name.split(".") if x.isdigit()])
        data = json.loads(files[-1].read_text(encoding="utf-8"))["data"] if files else {}
        self.version = files[-1].parent.name if files else ""
        self.ids = {v["name"]: k for k, v in data.items()} | {k: k for k in data}

    def _picture(self, kind: str, cid: str) -> bytes | None:
        icon = kind == "icon"
        path = BRONZE / "ddragon" / "art" / kind / f"{cid}.{'png' if icon else 'jpg'}"
        if path.exists():
            return path.read_bytes()
        if self.offline:
            return None
        url = (ART_URL.replace("/cdn/", f"/cdn/{self.version}/") + f"/{cid}.png") if icon else f"{ART_URL}/{kind}/{cid}_0.jpg"
        try:
            r = requests.get(url, timeout=10)
        except requests.RequestException:
            self.offline = True         # don't wait for a timeout on every champion
            return None
        if not r.ok or not r.headers.get("Content-Type", "").startswith("image/"):
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
        return r.content

    def cls(self, champion: str, kind: str = "loading") -> str:
        """CSS class that shows this champion: "loading" is the tall portrait, "splash" the wide picture."""
        cid = self.ids.get(champion)
        if not cid:
            return ""
        name = f"{kind}-{cid}"
        if name not in self.css:
            pic = self._picture(kind, cid)
            self.css[name] = (f".{name}{{background-image:url(data:image/jpeg;base64,{base64.b64encode(pic).decode()})}}"
                              if pic else "")
        return name

    def icons(self, champions: list[str]) -> dict[str, str]:
        """champion -> its square icon as a data: address, for pages that show nearly everyone (the champion map)."""
        known = [c for c in champions if c in self.ids]
        with ThreadPoolExecutor(8) as pool:
            pics = pool.map(lambda c: self._picture("icon", self.ids[c]), known)
        return {c: f"data:image/png;base64,{base64.b64encode(p).decode()}" for c, p in zip(known, pics) if p}

    def splash(self, champion: str, kind: str = "splash") -> str:
        """The champion's wide picture ("loading": the tall portrait) as a data: address, or "" without one."""
        pic = self._picture(kind, self.ids[champion]) if champion in self.ids else None
        return f"data:image/jpeg;base64,{base64.b64encode(pic).decode()}" if pic else ""

    def styles(self) -> str:
        return CSS + "\n".join(self.css.values())


def card(art: Art, champion: str, kick: str, num: str, sub: str, following: str = "") -> str:
    return (f"<div class='card'><div class='pic {art.cls(champion)}'></div><div><span class='kick'>{html.escape(kick)}</span>"
            f"<h3>{html.escape(champion)}</h3><div class='num'>{num}</div><div class='sub'>{html.escape(sub)}</div>"
            + (f"<div class='next'>{html.escape(following)}</div>" if following else "") + "</div></div>")


def ranked_picks(pool: pd.DataFrame, min_games: int = 5) -> pd.DataFrame:
    """Best pick score first, without the ones to work on first."""
    t = pool[pool["pick_score"].notna() & (pool["games"] >= min_games) & (pool["pick_as"] != "Work on it first")]
    return t.sort_values("pick_score", ascending=False)


def banner(df: pd.DataFrame, pool: pd.DataFrame, art: Art, climb: tuple[str, str] | None, since: str) -> str:
    """Your best pick in the role you've played most lately, over its splash art."""
    t = ranked_picks(pool)
    if t.empty:
        return ""
    now = df[df["start"] >= df["start"].max() - pd.Timedelta(days=RECENT_DAYS)]
    main = now["position"].map(lambda p: POSITION_LABELS.get(p, p)).mode().iloc[0]
    r = (t[t["role"] == main] if (t["role"] == main).any() else t).iloc[0]
    facts = [f"<div><b>{r['wins']}-{r['losses']}</b><span>your record on it</span></div>"]
    if climb and climb[0] != climb[1]:
        facts.append(f"<div><b>{html.escape(climb[0])} → {html.escape(climb[1])}</b><span>first logged rank to now</span></div>")
    old, new = df[df["start"] < since], df[df["start"] >= since]
    if len(old) and len(new) and new["win"].mean() > old["win"].mean():
        facts.append(f"<div><b>{old['win'].mean():.0%} → {new['win'].mean():.0%}</b><span>win rate since "
                     f"{pd.Timestamp(since):%b} {pd.Timestamp(since).day} ({len(new)} games)</span></div>")
    tier = f"{r['tier']} tier this patch. " if r["tier"] else ""
    how = {"Blind pick": "Safe to pick first.", "Counterpick": "Best saved as a counterpick."}.get(r["pick_as"], "")
    return (f"<div class='hero {art.cls(r['champion'], 'splash')}'><div><span class='kick'>Your top {html.escape(r['role'])} pick "
            f"right now</span><h2>{html.escape(r['champion'])}</h2><p>{html.escape(tier + how)}</p>"
            f"<div class='wins'>{''.join(facts)}</div></div></div>")


def highlights(df: pd.DataFrame, pool: pd.DataFrame, art: Art) -> str:
    """The best true things about your pool, each on a different champion. Sample sizes stay on the card."""
    newest = df["start"].max()
    used, out = set(), []

    def add(t: pd.DataFrame, kick: str, num, sub) -> None:
        for r in t.to_dict("records"):
            if r["champion"] not in used:
                used.add(r["champion"])
                out.append(card(art, r["champion"], kick, num(r), sub(r)))
                return

    games = df[(df["start"] >= newest - pd.Timedelta(days=RECENT_DAYS)) & df["win"].astype(bool)]
    games = games.assign(k=(games["kills"] + games["assists"]) / games["deaths"].clip(lower=1))
    add(games.sort_values("k", ascending=False), "Best recent game", lambda r: f"{r['kills']}/{r['deaths']}/{r['assists']}",
        lambda r: f"Win on {r['start']:%b} {r['start'].day}, {r['k']:.1f} KDA")
    fresh = pd.to_datetime(pool["last_played"]) >= newest - pd.Timedelta(days=FORM_DAYS)
    add(pool[fresh & (pool["games"] >= 10) & (pool["last10_wins"] >= 6)].sort_values("last10_wins", ascending=False),
        "On fire", lambda r: f"{r['last10_wins']} of 10", lambda r: f"won in your last 10 as {r['role']}")
    enough = pool[pool["games"] >= MIN_GAMES]
    add(enough.sort_values("wins", ascending=False), "Most wins", lambda r: f"{r['wins']} wins",
        lambda r: f"in {r['games']} {r['role']} games")
    add(enough[enough["win_rate"] > 0.5].sort_values("win_rate", ascending=False), "Best win rate",
        lambda r: f"{r['win_rate']:.0%}", lambda r: f"{r['wins']}-{r['losses']} as {r['role']}")
    add(enough.sort_values("avg_kills", ascending=False), "Biggest carry", lambda r: f"{r['avg_kills']:.1f} kills",
        lambda r: f"a game over {r['games']} {r['role']} games")
    gems = ranked_picks(pool[pool["bucket"] == "Keep playing"])
    add(gems, "One to watch", lambda r: f"{r['wins']}-{r['losses']}",
        lambda r: f"as {r['role']}. Early days, strong pick score")
    return f"<section><h2 class='big'>Highlights</h2><div class='cards'>{''.join(out)}</div></section>" if out else ""


def top_picks(pool: pd.DataFrame, art: Art) -> str:
    """One card a role: the best pick score."""
    t, out = ranked_picks(pool), ""
    for role in ROLES:
        for r in t[t["role"] == role].head(1).to_dict("records"):
            sub = " · ".join(x for x in (f"{r['tier']} tier" if r["tier"] else "", f"{r['wins']}-{r['losses']}") if x)
            out += card(art, r["champion"], role, f"{r['pick_score']:.1f}", f"pick score · {sub}", r["pick_as"])
    return f"<div class='cards'>{out}</div>" if out else ""


def next_step(r: dict, need: float, ready: float) -> str:
    """The table's "What's holding it back", as something to do."""
    fix = r["fix"]
    if "more games" in fix:
        n = fix.split()[0]
        return f"{n} more game{'' if n == '1' else 's'} to a verdict"
    if fix.startswith("not proven"):
        return "Keep winning to prove it"
    todo = ([f"get deaths under {ready:g}"] if "deaths" in fix else []) + ([f"win over {need:.1%}"] if "win rate" in fix else [])
    return " and ".join(todo).capitalize() if todo else "Take it to ranked"


def pool_cards(rows: list[dict], art: Art, need: float, ready: float) -> str:
    return "<div class='cards pool'>" + "".join(
        card(art, r["champion"], r["role"], f"{r['win_rate']:.0%} wins", f"{r['wins']}-{r['losses']} · {r['avg_deaths']:.1f} deaths a game",
             next_step(r, need, ready)) for r in rows) + "</div>"


ORB_MAX, ORB_MIN, STAR_MIN = 62, 24, 5      # radius in pixels; the area follows games played above the minimum
LOW_WIN_RATE = 0.45
GAP = 22                                    # room between portraits, for the name under each one


def pack(radii: list[float], gap: float) -> list[tuple[float, float]]:
    """A centre for each circle, in the order given: the first free spot on a spiral out from the middle."""
    spots: list[tuple[float, float]] = []
    for r in radii:
        a = 0.0
        while True:
            x, y = 1.3 * a * math.cos(a), 1.1 * a * math.sin(a)
            if all(math.hypot(x - u, y - v) >= r + q + gap for (u, v), q in zip(spots, radii)):
                spots.append((x, y))
                break
            a += 0.12
    return spots


def constellation(pool: pd.DataFrame, art: Art, about: dict[str, str], need: float, ready: float) -> str:
    """Your pool as portraits grouped by verdict: size is games played, ring colour is win rate, hover for the rest.
    Picks with too few games are small grey stars, because their win rates mean little yet."""
    scale = ORB_MAX / math.sqrt(max(int(pool["games"].max()), 1))
    out = ""
    for i, (bucket, note) in enumerate(about.items()):
        rows = pool[pool["bucket"] == bucket].sort_values("games", ascending=False).to_dict("records")
        if not rows:
            continue
        star = bucket == "Too few games"
        radii = [max(scale * math.sqrt(r["games"]) * (0.55 if star else 1), STAR_MIN if star else ORB_MIN) for r in rows]
        spots = pack(radii, 7 if star else GAP)
        pad = 6 if star else 24
        left, top = (min(c[k] - q for c, q in zip(spots, radii)) - pad for k in (0, 1))
        wide, high = (max(c[k] + q for c, q in zip(spots, radii)) + pad - o for k, o in ((0, left), (1, top)))
        spots = [(x - left, y - top) for x, y in spots]
        lines = "" if star else "".join(
            "<line x1='{:.0f}' y1='{:.0f}' x2='{:.0f}' y2='{:.0f}'/>".format(*spots[j], *min(
                spots[:j], key=lambda c: math.dist(c, spots[j]))) for j in range(1, len(spots)))
        orbs = ""
        for r, (x, y), q in zip(rows, spots, radii):
            wr = r["win_rate"]
            ring = "#7d8b99" if star else "var(--good)" if wr >= need else "var(--mid)" if wr >= LOW_WIN_RATE else "var(--bad)"
            facts = (f"{r['wins']}-{r['losses']}, {wr:.0%} wins\n{r['kda']:.1f} KDA, {r['avg_deaths']:.1f} deaths a game\n"
                     f"Won {r['last10_wins']} of the last {min(10, r['games'])}")
            name, esc = f"{r['champion']} {r['role']}", lambda t: html.escape(t, quote=True)
            orbs += (f"<button class='orb {'star' if star else art.cls(r['champion'])}' style='left:{x - q:.0f}px;top:{y - q:.0f}px;"
                     f"width:{2 * q:.0f}px;height:{2 * q:.0f}px;--ring:{ring}' data-name=\"{esc(name)}\" data-facts=\"{esc(facts)}\" "
                     f"data-next=\"{esc(next_step(r, need, ready))}\" aria-label=\"{esc(name + ': ' + facts)}\""
                     f"{' tabindex=-1' if star else ''}>{'' if star else '<span>' + html.escape(r['champion']) + '</span>'}</button>")
        out += (f"<div class='group'><a class='b{i}' href='#pool{i}' title=\"{html.escape(note, quote=True)}\">{bucket}</a>"
                f"<small>{len(rows)} pick{'' if len(rows) == 1 else 's'}</small><div class='field' style='width:{wide:.0f}px;"
                f"height:{high:.0f}px'><svg aria-hidden='true'>{lines}</svg>{orbs}</div></div>")
    key = "".join(f"<span><i style='background:var(--{c})'></i>{t}</span>" for c, t in (
        ("good", f"Winning enough to climb ({need:.1%}+)"), ("mid", f"{LOW_WIN_RATE:.0%} to {need:.1%}"), ("bad", f"Under {LOW_WIN_RATE:.0%}")))
    return (f"<section class='sky'><h2 class='big'>Your champion constellation</h2><p>Who's ready, and who needs work. Hover or tap "
            f"a champion for the story.</p><div class='groups'>{out}</div><div class='key'><span>Bigger = more games</span>{key}</div>"
            f"<div id='tip' role='status' hidden><b></b><div></div><em></em></div></section>{TIP_JS}")


TIP_JS = """<script>(()=>{const tip=document.getElementById("tip"),[a,b,c]=tip.children;
function show(o){a.textContent=o.dataset.name;b.textContent=o.dataset.facts;c.textContent=o.dataset.next;tip.hidden=false;
const r=o.getBoundingClientRect(),w=tip.offsetWidth,h=tip.offsetHeight,W=document.documentElement.clientWidth;
tip.style.left=Math.max(8,Math.min(W-w-8,r.left+r.width/2-w/2))+"px";tip.style.top=(r.top-h-10>8?r.top-h-10:r.bottom+24)+"px"}
const hide=()=>{tip.hidden=true};for(const o of document.querySelectorAll(".orb")){o.onmouseenter=o.onfocus=o.onclick=()=>show(o);
o.onmouseleave=o.onblur=hide}addEventListener("scroll",hide,{passive:true});
addEventListener("keydown",e=>{if(e.key==="Escape")hide()})})()</script>"""
