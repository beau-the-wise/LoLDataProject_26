"""Live champ select: reads the League client while you draft and re-ranks your picks as champions lock in.

    python -m lol_roles.live_lobby                 # start, then open http://127.0.0.1:8833 next to the client
    python -m lol_roles.live_lobby --demo          # replay a scripted ranked draft (no client needed)
    python -m lol_roles.live_lobby --demo --cell 4 --role utility --speed 2

How it connects: the League client runs a local HTTPS API (the "LCU" API that Porofessor, Mobalytics and Blitz
read). Its port and password are in the `lockfile` next to the client while it is open. This script only reads
from 127.0.0.1 (champ select, lobby, queue search, game phase, end-of-game screen, mastery notification): no Riot
servers, no key, nothing sent anywhere, no player names used.

What it keeps (all under data/, git-ignored):
  data/gold/players/<label>/draft_log.jsonl  one record per draft: the tool's ranking at lock and at the end, plus
                                             queued roles, assigned role, filled, and gameId (joins to match-v5)
  data/bronze/lobby_log/<date>.jsonl         the whole process as events, written only on change: lobby queue
                                             choices and party, queue search and ready check, game phase (dodges,
                                             game start), every champ select change with the tool's top 3 then,
                                             and rank / LP (solo and flex) whenever it changes.
                                             Chat logins and tokens are stripped. --no-lobby-log turns it off.
  data/bronze/eog/<gameId>.json              end-of-game screen plus the game grade

Scoring (points, added up; read it as a ranking, not a promise). Inputs come from champ_map's live.json:
  tier      SkillCapped's tier where listed (else the data tier) and the champion's win rate in your role.
  blind     blind-pick safety, weighted by the chance your lane opponent still picks after you.
  matchup   once your lane opponent is locked: your shrunk win rate against them minus your usual one.
  pool      +1.5 for champions in your pool (comfort). Your pool is this session's focus list from the Pool tab
            (data/gold/players/<label>/session_pool.json, started from lobby_pool.csv) for any role that has one,
            else the champion map's pool (10+ games, or a lobby_pool.csv row).
  comp      measured win-rate changes for enemy situations that are already true (enemy has 3+ melee, ...).
  team mix  what your pick does to your team's finished damage mix and frontline (champ_map's fitted terms: no AP
            at all, 4+ AD, 0-1 tank/bruiser). Teammates count as locked, else as hovered, else as their role's
            usual pick; points are relative to an average pick in your role. The "needs" flags come from it too.
  team plan builds on (or over-stacks) a plan your locked/hovered teammates started: dive, poke, protect, teamfight,
            split (comp_traits.py's measured win rate by count, the step shrunk by K_PLAN teams, capped at PLAN_CAP).
  you vs    once your lane opponent is locked: your own games of that champion against them (my_comps), shrunk
            towards the ladder matchup the same way your champion record is.
Pool slots (pool_slots.py), shown but not scored (the scores above already count AP/AD and frontline):
  game plan     before a draft, your session pool in order (tier, blind safety at a first pick, mastery, your
                record, minus UNAVAIL_W per share of drafts the champion is gone) and a main pick plus backup per slot.
  replacements  when a pool champion is banned or taken, the best pick left in its slot (pool first).
  your pool has when the team needs AP, AD or a frontline, or the enemy is melee-heavy or has 2+ tanks, which pool
                champions bring it.
Shown but not scored: your record against the enemy's comp class (my_comps' classes, once all 5 enemies are in),
since a few hundred games split eight ways can't separate one class from another yet.

Win chance (win_odds.py), shown but not part of the ranking: each option's and the whole draft's odds for an average
ladder team, from champion strength, lane matchups and team mix. Team types and tips come from draft_read.py. overlay.py
draws all of it beside the client.

Between drafts, in a role-queue lobby, it reads your primary and secondary role and shows how often each lands,
from the role-queue model (mixture.py -> data/gold/model_odds.json), fitted for your solo/duo tier where possible.
Enemy roles aren't shown in champ select, so each enemy champion is assigned the role it is most played in.
"""
from __future__ import annotations

import argparse
import base64
import itertools
import json
import os
import re
import ssl
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .my_comps import EOG, GOLD, SILVER, classify, find_grade, load_ddragon, wilson
from .comp_traits import IDENTITIES
from . import draft_read, win_odds
from .champ_map import TIER_STEP
from .personal_edge import edge, record, with_expected
from .pool_slots import (OUT_JSON as SLOTS_JSON, load_session, load_slots, long_term_pool, save_all_long_term,
                         save_long_term, save_session)

# Per-champion situations that came true in unseen games (leave-one-patch-out, 23k games, 26.19-26.23; slope 1 =
# real, 0 = noise): vs_ad 1.5 (CI 1.2-1.8), ally_ad 0.45 (0.2-0.7). The rest (enemy 3+ melee/ranged, AP-heavy,
# 2+ tanks, dive, poke; no tank, ally AP-heavy) scored 0 or below, so they are no longer scored or shown.
SCORED_SITUATIONS = {"vs_ad", "ally_ad"}
K_PLAN = 400     # team identity: each count's win rate is shrunk towards 50% by this many teams
PLAN_CAP = 3.0     # most points a pick gets (or loses) for building towards a plan

HERE = Path(__file__).resolve().parent
PAGE = HERE / "live_template.html"
ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
POS = {"top": "TOP", "jungle": "JUNGLE", "middle": "MIDDLE", "bottom": "BOTTOM", "utility": "UTILITY"}
SCORING_VERSION = "v3"   # v3 (2026-12-28): your record vs each game's own patch, old games fade, half-size tier steps
TIER_PTS = {"OP": 5, "S": 4, "A": 3, "B": 2, "C": 1, "D": 0}   # tier steps
B_TIER = 6         # points a B tier gets; the others sit TIER_STEP apart around it
UNAVAIL_W = 10     # game plan: points off per share of drafts a champion is banned or taken before you
POOL_BONUS = 1.5   # comfort: a champion you know plays better than its crawl numbers say
# Mastery comfort (on top of the pool bonus): from Riot's all-time mastery (since 2016, lol_roles.mastery),
# 0 at MASTERY_LO points rising to MASTERY_MAX at MASTERY_HI on a log scale, halved for every MASTERY_HALF_LIFE
# days since you last played the champion. The size is a judgement call, not fitted: your record on the
# champion (personal_edge) is the measured part.
MASTERY_MAX, MASTERY_LO, MASTERY_HI, MASTERY_HALF_LIFE = 1.5, 5_000, 1_000_000, 365
W_PERSONAL = 1.0   # weight on shrunk personal win-rate delta (in points)
W_SYN = 0.5        # weight on ally bot/support lane synergy (in points)
PARTNER = {"BOTTOM": "UTILITY", "UTILITY": "BOTTOM"}
ODDS = GOLD / "model_odds.json"
LCU_ROLES = {"TOP": 0, "JUNGLE": 1, "MIDDLE": 2, "BOTTOM": 3, "UTILITY": 4}
LOCKFILES = [Path(r"C:\Riot Games\League of Legends\lockfile"), Path(r"D:\Riot Games\League of Legends\lockfile"),
             Path(r"C:\Program Files\Riot Games\League of Legends\lockfile")]


# ---------------------------------------------------------------- League client (LCU) connection
EOG_SECRETS = ("mucJwtDto", "multiUserChatId", "multiUserChatPassword")   # post-game chat login: never keep


def save_eog(client) -> Path | None:
    """Save the client's end-of-game screen once per game (data/bronze/eog/<gameId>.json). Riot's match data
    has no game grade (S+, A-, ...). The end-of-game screen doesn't either: the grade comes with the champion
    mastery notification for the same game (`playerGrade`), which can arrive a little later, so a saved file
    without a grade is topped up on a later check. my_comps adds the grade to your games from there."""
    try:
        note, nstatus = client.get("/lol-champion-mastery/v1/notifications")
        if nstatus != "ok" or not isinstance(note, dict) or not note.get("gameId"):
            note = None
        block, status = client.get("/lol-end-of-game/v1/eog-stats-block")
        if status != "ok" or not isinstance(block, dict) or not block.get("gameId"):
            block = None                             # screen closed: the notification can still top up a file
        game_id = (block or note or {}).get("gameId")
        if not game_id:
            return None
        out = EOG / f"{game_id}.json"
        if out.exists():
            block = json.loads(out.read_text(encoding="utf-8"))
            if block.get("playerGrade"):
                return None
        if block is None:
            return None                              # notification for a game whose screen was never saved
        if note and note["gameId"] == block["gameId"]:
            block["playerGrade"] = note.get("playerGrade") or ""
            block["masteryNotification"] = note
        elif out.exists():
            return None                              # no grade yet: try again on the next check
        for k in EOG_SECRETS:
            block.pop(k, None)
        EOG.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(block), encoding="utf-8")
        print(f"saved end-of-game screen {out.name} (grade: {find_grade(block) or 'not found yet'})")
        return out
    except Exception as e:   # never let this stop the draft helper
        print(f"end-of-game save skipped: {e}")
        return None


class Client:
    def __init__(self, lockfile: str | None):
        self.lockfile = Path(lockfile) if lockfile else None
        self.base = self.auth = None
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False          # the client serves a self-signed certificate on 127.0.0.1 only
        self.ctx.verify_mode = ssl.CERT_NONE

    def _find(self) -> tuple[str, str] | None:
        for p in ([self.lockfile] if self.lockfile else LOCKFILES):
            if p and p.exists():
                parts = p.read_text().split(":")    # LeagueClient:pid:port:password:https
                return parts[2], parts[3]
        try:  # client installed elsewhere: read the port and token from its command line
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe'\").CommandLine"],
                                 capture_output=True, text=True, timeout=10).stdout
            port, token = re.search(r"--app-port=(\d+)", out), re.search(r"--remoting-auth-token=([\w-]+)", out)
            if port and token:
                return port.group(1), token.group(1)
        except (OSError, subprocess.SubprocessError):
            pass
        return None

    def get(self, path: str):
        if not self.base:
            found = self._find()
            if not found:
                return None, "client"
            port, pw = found
            self.base = f"https://127.0.0.1:{port}"
            self.auth = "Basic " + base64.b64encode(f"riot:{pw}".encode()).decode()
        req = urllib.request.Request(self.base + path, headers={"Authorization": self.auth})
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=3) as r:
                return json.loads(r.read() or b"null"), "ok"
        except urllib.error.HTTPError as e:
            return None, "idle" if e.code == 404 else f"http {e.code}"
        except OSError:
            self.base = None                         # client closed or restarted: look for it again next time
            return None, "client"


# ---------------------------------------------------------------- scripted draft for --demo
def demo_sessions(ids: dict, cell: int, role: str):
    nid = {v: int(k) for k, v in ids.items()}
    roles = ["top", "jungle", "middle", "bottom", "utility"]
    picks = {0: "Ornn", 5: "Sion", 6: "Nautilus", 1: "Lillia", 2: "Ahri", 7: "Ekko", 8: "Darius",
             3: "Jinx", 4: "Nami", 9: "Caitlyn"}
    my_roles = roles[:]
    my_roles[cell], my_roles[roles.index(role)] = role, my_roles[cell]
    bans = [("Zed", 0), ("Briar", 5), ("Yasuo", 1), ("Smolder", 6), ("Kayle", 2), ("Galio", 7), ("Teemo", 3),
            ("Malphite", 8), ("Senna", 4), ("Lux", 9)]
    order = [0, 5, 6, 1, 2, 7, 8, 3, 4, 9]   # B1, R1-R2, B2-B3, R3-R4, B4-B5, R5
    for b_done, p_done in [(0, 0)] + [(min(i + 1, 10), max(0, i + 1 - 10)) for i in range(20)]:
        actions = [[{"actorCellId": c, "championId": nid.get(n, 0) if i < b_done else 0, "type": "ban",
                     "completed": i < b_done, "isInProgress": i == b_done} for i, (n, c) in enumerate(bans)]]
        for i, c in enumerate(order):
            done = i < p_done
            actions.append([{"actorCellId": c, "championId": nid.get(picks[c], 0) if done else 0, "type": "pick",
                             "completed": done, "isInProgress": b_done >= 10 and i == p_done}])
        team = lambda cells, mine: [{"cellId": c, "assignedPosition": my_roles[c] if mine else "",
                                     "championId": next((a["championId"] for g in actions for a in g
                                                         if a["actorCellId"] == c and a["type"] == "pick"
                                                         and a["completed"]), 0),
                                     "championPickIntent": 0} for c in cells]
        yield {"localPlayerCellId": cell, "myTeam": team(range(5), True), "theirTeam": team(range(5, 10), False),
               "actions": actions, "timer": {"phase": "BAN_PICK" if p_done < 10 else "FINALIZATION",
                                             "adjustedTimeLeftInPhase": 30000}}


# ---------------------------------------------------------------- your own games (my_comps)
class Personal:
    """Your records from my_comps' my_games.parquet: by lane opponent and by enemy comp class."""

    def __init__(self, label: str):
        self.vs_opp, self.champ_vs_opp, self.vs_comp, self.champ_vs_comp = {}, {}, {}, {}
        self.opp_record = {}   # the champ_vs_opp games, faded: (wins, games, wins the ladder expected on their patches)
        self.n = self.w = 0
        self.mastery = {}
        mp = SILVER / "players" / label / "mastery.json" if label else None
        if mp and mp.exists():
            self.mastery = json.loads(mp.read_text(encoding="utf-8")).get("champions", {})
        path = SILVER / "players" / label / "my_games.parquet"
        if not path.exists():
            return
        import pandas as pd
        g = pd.read_parquet(path, columns=["champion", "position", "patch", "lane_opponent", "enemy_comp", "win"])
        g["win"] = g["win"].astype(int)
        self.n, self.w = len(g), int(g["win"].sum())
        rec = lambda by: {k: (len(x), int(x["win"].sum())) for k, x in g.groupby(by)}
        self.vs_opp = rec(["position", "lane_opponent"])
        by_opp = ["position", "champion", "lane_opponent"]
        self.champ_vs_opp = rec(by_opp)
        self.opp_record = {k: record(x) for k, x in with_expected(g).groupby(by_opp)}
        self.vs_comp = rec("enemy_comp")
        self.champ_vs_comp = rec(["champion", "enemy_comp"])

    def comfort(self, champ: str) -> tuple[float, str]:
        """Mastery comfort points and a short reason, faded by time since you last played the champion."""
        import math
        m = self.mastery.get(champ)
        if not m or m["points"] <= MASTERY_LO:
            return 0.0, ""
        size = min(1.0, math.log(m["points"] / MASTERY_LO) / math.log(MASTERY_HI / MASTERY_LO))
        days = max(0.0, (time.time() * 1000 - m["last_play"]) / 86_400_000) if m.get("last_play") else 3650
        pts = MASTERY_MAX * size * 0.5 ** (days / MASTERY_HALF_LIFE)
        ago = f"{int(days)}d ago" if days < 60 else f"{days / 30.4:.0f} mo ago" if days < 730 else f"{days / 365:.0f} yr ago"
        return pts, f"+{pts:.1f} mastery ({m['points'] / 1000:.0f}k, last played {ago})"

    def comp_note(self, comp: str, champ: str | None) -> dict:
        n, w = self.vs_comp.get(comp, (0, 0))
        out = {"comp": comp, "n": n, "w": w}
        if n:
            lo, hi = wilson(w, n)
            base = self.w / self.n
            out["verdict"] = "about your usual" if lo <= base <= hi else ("better than usual" if lo > base else "worse than usual")
        if champ and (champ, comp) in self.champ_vs_comp:
            out["champ"], (out["cn"], out["cw"]) = champ, self.champ_vs_comp[(champ, comp)]
        return out


# ---------------------------------------------------------------- role-queue odds (mixture.py's model)
class RoleOdds:
    """Chance each role lands for a queued primary/secondary, as role-odds.html computes it (pairDist)."""

    NAMES = ["Top", "Jungle", "Mid", "Bot", "Support"]

    def __init__(self, path: Path = ODDS):
        self.D = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def group(self, tier: str | None) -> dict:
        gs = self.D["groups"]
        return next((g for g in gs if tier and g["key"] == tier.upper()), gs[0])

    def lobby(self, first: str, second: str, tier: str | None) -> dict | None:
        if not self.D or first not in LCU_ROLES and first != "FILL":
            return None
        M = self.group(tier)
        a = M["autofill"]
        out = {"first": first, "second": second, "tier": tier, "group": M["label"], "players": M["players"],
               "games": M["games"], "note": None}
        if first == "FILL":
            if "flex_mix" in M:   # where the model's spread-out players land
                out["odds"] = [{"role": n, **{k: f[k] for k in ("est", "lo", "hi")}, "slot": "other"}
                               for n, f in zip(self.NAMES, M["flex_mix"])]
                out["note"] = ("Fill estimate: Riot never records what was queued, so this is where players whose "
                               "roles are spread out end up. That group also holds people who keep changing roles.")
            else:
                out["odds"] = [{"role": n, "est": 0.2, "lo": None, "hi": None, "slot": "other"} for n in self.NAMES]
                out["note"] = "No Fill fit in model_odds.json yet: rerun mixture.py. Shown as an even split."
            return out
        p, g = LCU_ROLES[first], M["get_primary"][LCU_ROLES[first]]
        rows = [{"role": n, "est": a["est"] / 3, "lo": a["lo"] / 3, "hi": a["hi"] / 3} for n in self.NAMES]
        rows[p] = {"role": self.NAMES[p], "est": g["est"], "lo": g["lo"], "hi": g["hi"]}
        if second in LCU_ROLES and second != first:
            s_ = LCU_ROLES[second]
            rows[s_] = {"role": self.NAMES[s_], "est": 1 - a["est"] - g["est"],
                        "lo": max(0.0, 1 - a["est"] - g["hi"]), "hi": 1 - a["est"] - g["lo"]}
        elif "single_autofill" in M:
            # secondary Fill: the model's one-role players, who get their role except for a spread of autofills
            a1 = M["single_autofill"]
            rows = [{"role": n, "est": a1["est"] / 4, "lo": a1["lo"] / 4, "hi": a1["hi"] / 4} for n in self.NAMES]
            rows[p] = {"role": self.NAMES[p], "est": 1 - a1["est"], "lo": 1 - a1["hi"], "hi": 1 - a1["lo"]}
            out["note"] = ("Fill estimate: from players who play one role almost every game. That group also holds "
                           "mains of roles few people queue, so it may run a little high.")
        else:
            rest = (1 - g["est"]) / 4
            for i in range(5):
                if i != p:
                    rows[i] = {"role": self.NAMES[i], "est": rest, "lo": None, "hi": None}
            out["note"] = "Rough: no Fill fit in model_odds.json yet (rerun mixture.py), so the rest is spread evenly."
        for i, r in enumerate(rows):
            r["slot"] = "primary" if i == p else "secondary" if second in LCU_ROLES and i == LCU_ROLES[second] else "other"
        out["odds"] = rows
        return out


class RolePlanner:
    """Rank queue choices by the win rate you'd expect: role odds x your shrunk win rate in each role.

    Two readings of "your win rate in a role":
      next       what the next game would give as you play today. A role you rarely play starts from your
                 main-role win rate plus the drop ladder players show on roles they play that little (mostly
                 autofill: no prep, no planned pool), measured from the crawl (player_games.parquet).
      committed  you queue that role on purpose with your pool for it. The queued roles start from your main-role
                 win rate plus the drop for a role played 15-35% of the time, plus how much stronger or weaker
                 your 3 strongest pool champions there are on the ladder than the champions you play on your main
                 role. Roles you only reach through autofill keep the "next" reading.
    Either way your own games in the role then pull it towards your record, K games' worth of weight for the prior.
    """

    K = 50
    POOL_N = 3            # committed: the pool you'd lean on in a role
    BANDS = [(0.5, "main"), (0.35, "near-equal"), (0.15, "some"), (0.0, "rare")]
    FALLBACK = {"main": 0.0, "near-equal": -0.018, "some": -0.035, "rare": -0.082}   # 2026-12-18 crawl
    # The ladder bands are shares of a player's last 10-20 games, so "rare" there means 1-3 games: autofills. Your
    # share is over your whole history, where 11% can be 67 games of a role you clearly play on purpose. A role with
    # this many of your own games is therefore at least "some", never "rare" (2026-12-21: Support 33-34 was
    # starting from the autofill drop, -9.6 pts, and showed 44.9%).
    NOT_RARE_GAMES = 30

    def __init__(self, label: str, odds: RoleOdds, live: dict | None = None):
        self.odds, self.ready = odds, False
        self.drop = self.ladder_drop()
        path = SILVER / "players" / label / "my_games.parquet"
        if not path.exists():
            return
        import pandas as pd
        m = pd.read_parquet(path, columns=["position", "champion", "win"])
        m = m[m["position"].isin(ROLES)].assign(win=lambda d: d["win"].astype(int))
        rec = m.groupby("position")["win"].agg(["size", "sum"]).reindex(ROLES, fill_value=0)
        n, w = rec["size"].to_numpy(), rec["sum"].to_numpy()
        if n.sum() < 20:
            return
        main = int(n.argmax())
        self.main = main
        skill = w[main] / n[main]
        share = n / n.sum()
        bands = [self.band(share[i]) for i in range(5)]
        bands = ["some" if b == "rare" and n[i] >= self.NOT_RARE_GAMES else b for i, b in enumerate(bands)]
        self.bands = bands
        prior_next = [skill + (0.0 if i == main else self.drop[bands[i]]) for i in range(5)]

        # pool strength: ladder strength of your 3 strongest pool champions per role (missing slots count as an
        # average champion); on your main role, the champions you actually played, weighted by games
        champs = (live or {}).get("champs", [])
        strength = {(c["role"], c["champion"]): c["strength"] for c in champs}
        role_avg = [sum(c["strength"] for c in champs if c["role"] == r) / max(1, sum(1 for c in champs if c["role"] == r))
                    if champs else 0.5 for r in ROLES]
        self.pool = []
        pool_str = []
        for i, r in enumerate(ROLES):
            mine = sorted((c for c in champs if c["role"] == r and c.get("in_pool")), key=lambda c: -c["strength"])
            top = mine[:self.POOL_N]
            vals = [c["strength"] for c in top] + [role_avg[i]] * (self.POOL_N - len(top))
            pool_str.append(sum(vals) / self.POOL_N)
            self.pool.append([c["champion"] for c in top])
        played = m[m["position"] == ROLES[main]]
        sv = [strength.get((ROLES[main], c)) for c in played["champion"]]
        sv = [x for x in sv if x is not None]
        main_str = sum(sv) / len(sv) if sv else pool_str[main]
        self.pool_adj = [0.0 if i == main or not champs else pool_str[i] - main_str for i in range(5)]
        prior_commit = [skill if i == main else skill + self.drop["some"] + self.pool_adj[i] for i in range(5)]

        shrink = lambda pr: [float((w[i] + self.K * pr[i]) / (n[i] + self.K)) for i in range(5)]
        self.est = {"next": shrink(prior_next), "committed": shrink(prior_commit)}
        self.se = {k: [(e * (1 - e) / (n[i] + self.K)) ** 0.5 for i, e in enumerate(v)] for k, v in self.est.items()}
        self.games, self.wins = [int(x) for x in n], [int(x) for x in w]
        self.raw_ci = [[round(x, 4) for x in wilson(int(w[i]), int(n[i]))] if n[i] else [0.0, 1.0] for i in range(5)]
        self.ready = True

    @classmethod
    def band(cls, share: float) -> str:
        return next(b for cut, b in cls.BANDS if share >= cut)

    @classmethod
    def ladder_drop(cls) -> dict:
        """Win-rate change on a non-main role vs the same player's main role, by how often they play it."""
        path = SILVER / "player_games.parquet"
        try:
            import numpy as np
            import pandas as pd
            g = pd.read_parquet(path, columns=["puuid", "team_position", "win"])
            g = g[g["team_position"].isin(ROLES)].assign(win=lambda d: d["win"].astype(int))
            pr = g.groupby(["puuid", "team_position"])["win"].agg(k="size", w="sum").reset_index()
            pr["n"] = pr.groupby("puuid")["k"].transform("sum")
            pr = pr[pr["n"] >= 10]
            top = pr.loc[pr.groupby("puuid")["k"].idxmax()].set_index("puuid")
            off = pr.drop(index=pr.groupby("puuid")["k"].idxmax())
            off = off.assign(diff=off["w"] / off["k"] - off["puuid"].map(top["w"] / top["k"]),
                             band=(off["k"] / off["n"]).map(cls.band))
            out = dict(cls.FALLBACK)
            for b, x in off.groupby("band"):
                if x["k"].sum() >= 300:
                    out[b] = float(np.average(x["diff"], weights=x["k"]))
            out["main"] = 0.0
            return out
        except Exception:
            return dict(cls.FALLBACK)

    # Fill choices are left out of the ranking (2026-12-21): the model's Fill estimate is its weakest part (built
    # from one-role and spread-out players, not from anyone seen queuing Fill) and tends to float to the top. If you
    # did queue Fill, your queue is still shown under the ranking, unranked. True puts them back in the ranking.
    RANK_FILL = False

    def _rank(self, mode: str, tier: str | None, first: str, second: str) -> dict:
        has_fill = "single_autofill" in self.odds.group(tier)
        roles = list(LCU_ROLES)
        choices = [(f, s_) for f in roles for s_ in roles if s_ != f]
        fill_choices = [(f, "FILL") for f in roles] + [("FILL", "")] if has_fill else []
        if self.RANK_FILL:   # Fill options only once mixture.py has fitted them
            choices += fill_choices
        mine_fill = has_fill and not self.RANK_FILL and "FILL" in (first, second)
        if mine_fill:   # scored like the rest so the gap to #1 can be shown, then kept out of the ranking
            choices.append(("FILL", "") if first == "FILL" else (first, "FILL"))
        nxt, se_n = self.est["next"], self.se["next"]
        rows = []
        for f, s_ in choices:
            L = self.odds.lobby(f, s_, tier)
            mix = [r["est"] for r in L["odds"]]
            queued = {LCU_ROLES[x] for x in (f, s_) if x in LCU_ROLES} if mode == "committed" else set()
            est = [self.est["committed"][i] if i in queued else nxt[i] for i in range(5)]
            se = [self.se["committed"][i] if i in queued else se_n[i] for i in range(5)]
            rows.append({"first": f, "second": s_, "ev": sum(p * e for p, e in zip(mix, est)), "mix": mix, "se": se})
        unranked = None
        if mine_fill:
            unranked = rows.pop()
        rows.sort(key=lambda r: -r["ev"])
        best = rows[0]
        for r in rows + ([unranked] if unranked else []):
            # spread of the gap to the best choice, from your per-role uncertainty (prior uncertainty ignored)
            sd = sum((a * sa - b * sb) ** 2 for a, b, sa, sb in zip(r["mix"], best["mix"], r["se"], best["se"])) ** 0.5
            r["gap"] = float(best["ev"] - r["ev"])
            r["tied"] = bool(r["gap"] <= sd)
            r["ev"] = float(r["ev"])
        for r in rows + ([unranked] if unranked else []):
            del r["se"]
        mine = None if mine_fill else next((i for i, r in enumerate(rows) if r["first"] == first and (
            r["second"] == second or (second not in LCU_ROLES and r["second"] == ("FILL" if has_fill else None)))), None)
        out = [dict(r, rank=i + 1, current=i == mine) for i, r in enumerate(rows[:3])]
        if mine is not None and mine >= 3:
            out.append(dict(rows[mine], rank=mine + 1, current=True))
        if unranked:
            out.append(dict(unranked, rank=None, current=True))
        return {"rows": out, "of": len(rows), "role_wr": [round(x, 4) for x in self.est[mode]]}

    def plan(self, tier: str | None, first: str, second: str) -> dict | None:
        if not self.ready:
            return None
        return {"modes": {m: self._rank(m, tier, first, second) for m in ("next", "committed")},
                "games": self.games, "wins": self.wins, "raw_ci": self.raw_ci, "main": self.main,
                "pool": self.pool, "pool_adj": [round(x, 4) for x in self.pool_adj],
                "drop": {k: round(v, 3) for k, v in self.drop.items()}, "k": self.K,
                "not_rare": self.NOT_RARE_GAMES}


def read_lobby(client: "Client", odds: RoleOdds, tier_arg: str | None, cache: dict,
               planner: "RolePlanner | None" = None) -> dict | None:
    """Your queued roles from the client's lobby (role queue only), with their odds."""
    lob, st = client.get("/lol-lobby/v2/lobby")
    if st != "ok" or not lob or not (lob.get("gameConfig") or {}).get("showPositionSelector"):
        return None
    me = lob.get("localMember") or {}
    first, second = me.get("firstPositionPreference") or "", me.get("secondPositionPreference") or ""
    tier = tier_arg
    if not tier:
        if "tier" not in cache:   # ask once per run; rank rarely changes mid-session
            ranked, _ = client.get("/lol-ranked/v1/current-ranked-stats")
            solo = ((ranked or {}).get("queueMap") or {}).get("RANKED_SOLO_5x5") or {}
            cache["tier"] = solo.get("tier") or None
        tier = cache["tier"]
    out = odds.lobby(first, second, tier)
    if out and planner:
        out["plan"] = planner.plan(tier, first, second)
    return out


# ---------------------------------------------------------------- scoring
def patch_points(c: dict, trust: float = 1.0) -> float:
    """Tier and ladder win rate, in points. trust (champ_map's tier_trust) is below 1 early in a season, while tier
    lists are mostly guesses: it pulls every champion towards a B-tier, 50% one, so blind safety and your own
    record count for relatively more. pool_review uses this too."""
    s = B_TIER + (TIER_PTS.get(c["tier"], 2) - TIER_PTS["B"]) * TIER_STEP + (1 if c["tier_src"] == "SkillCapped" else 0) + (c["strength"] - 0.5) * 100
    s = B_TIER + trust * (s - B_TIER)
    if c.get("small_sample") and c["tier_src"] != "SkillCapped":
        s -= 2
    return s


def record_points(c: dict) -> float:
    """Your record on a champion, in points: wins above what the ladder had on the patches you played, older
    games counting less, shrunk (champ_map works it out). A live.json from before v3 has no my_edge: every game
    against today's strength stands in until champ_map runs again."""
    if "my_edge" in c:
        return c["my_edge"]
    return edge(c["my_wins"], c["my_games"], c["my_games"] * c["strength"]) * 100


class Scorer:
    def __init__(self, live: dict, me: Personal | None = None):
        self.L = live
        self.ids = live["ids"]
        self.by_role = {r: {c["champion"]: c for c in live["champs"] if c["role"] == r} for r in ROLES}
        self.me = me or Personal("")
        self.ddragon = None
        try:
            self.ddragon = load_ddragon()   # archetypes for the enemy comp class; cached under data/bronze/ddragon
        except Exception:
            pass
        self.nid = {v: int(k) for k, v in self.ids.items()}
        self.load_slot_data()
        self.odds = win_odds.load()
        # team identities: measured win rate by how many of a plan's champions a team has (comp_traits.py)
        self.plan_wr = {}
        try:
            ct = json.loads((GOLD / "comp_traits.json").read_text(encoding="utf-8"))
            for t in ct["traits"]:
                if t["key"].startswith("id_"):
                    self.plan_wr[t["key"][3:]] = {r["count"]: (r["wr"], r["teams"]) for r in t["rows"]}
        except (OSError, ValueError, KeyError):
            pass

    def load_slot_data(self) -> None:
        S = load_slots() or {}
        self.slot_data = S
        self.slot_of = {(r["role"], r["champion"]): r for r in S.get("champions", [])}
        self.avail = S.get("availability", {})

    def slot_label(self, role: str, key: str) -> str:
        return self.slot_data.get("slots", {}).get(role, {}).get(key, {}).get("label", key)

    def game_plan(self, role: str) -> dict | None:
        """Your pool for a role in starting order, and a main pick + backup per slot (before any draft)."""
        if role not in self.by_role or not self.slot_data:
            return None
        rows = []
        for name, c in self.by_role[role].items():
            if not c["in_pool"]:
                continue
            sl = self.slot_of.get((role, name), {})
            un = self.avail.get(name, {}).get("unavailable", 0.0)
            parts = {"tier": self.base(c), "blind": (c["blind"] - 0.85) * 15 * 1.7,
                     "mastery": self.me.comfort(name)[0], "avail": -un * UNAVAIL_W}
            if c["my_games"] >= 5:
                parts["record"] = record_points(c)
            why = [f"{c['tier']} tier"]
            if c["blind"] >= 0.9: why.append("safe blind")
            if c["blind"] < 0.8: why.append("risky blind")
            if parts.get("record", 0) >= 0.5: why.append(f"you {c['my_wins']}-{c['my_games'] - c['my_wins']}")
            if parts["mastery"] >= 0.3: why.append("mastery")
            if un >= 0.15: why.append(f"gone in {un:.0%} of drafts")
            rows.append({"champion": name, "score": round(sum(parts.values()), 2), "tier": c["tier"],
                         "sc": c["tier_src"] == "SkillCapped", "slot": sl.get("slot"), "slot2": sl.get("slot2"),
                         "slot_label": self.slot_label(role, sl.get("slot", "")), "unavailable": round(un, 3),
                         "why": why})
        rows.sort(key=lambda x: -x["score"])
        slots = []
        for key, s in self.slot_data.get("slots", {}).get(role, {}).items():
            fit = [r["champion"] for r in rows if r["slot"] == key] + [r["champion"] for r in rows if r["slot2"] == key]
            slots.append({"key": key, "label": s["label"], "main": fit[0] if fit else None, "backup": fit[1:3]})
        return {"role": role, "order": rows, "slots": slots, "first": rows[0]["champion"] if rows else None}

    def apply_session(self, session: dict[str, list[str]]) -> None:
        """Your pool = the session's focus list for each role that has one; other roles keep the champion map's."""
        for role, champs in self.by_role.items():
            focus = set(session.get(role) or [])
            for name, c in champs.items():
                c.setdefault("in_pool_map", c["in_pool"])
                c["in_pool"] = (name in focus) if focus else c["in_pool_map"]

    def pool_view(self, session: dict[str, list[str]], role_hint: str | None) -> dict:
        """Everything the Pool tab draws: slots, every champion's slot/tags/availability/tier, your session."""
        S = load_slots()
        if not S:
            return {"error": "no pool slot data: run python -m lol_roles.pool_slots"}
        roles = {r: [] for r in ROLES}
        for row in S["champions"]:
            c = self.by_role.get(row["role"], {}).get(row["champion"])
            if not c:
                continue
            roles[row["role"]].append({**row, "tier": c["tier"], "sc": c["tier_src"] == "SkillCapped",
                                       "strength": c["strength"], "games": c["games"], "dmg": c["dmg"],
                                       "my_games": c["my_games"], "my_wins": c["my_wins"]})
        return {"slots": S["slots"], "tags": S["tags"], "availability": S["availability"],
                "tier_step": TIER_STEP, "availability_meta": S.get("availability_meta"), "thin_cover": S.get("thin_cover", 0.85),
                "roles": roles, "session": session, "long_term": long_term_pool(), "role": role_hint,
                "plans": {r: self.game_plan(r) for r in ROLES}}

    def plan_step(self, plan: str, k: int) -> float:
        """Win-rate points from going to k+1 champions of a plan from k. The step is shrunk towards 0 by the
        smaller of the two counts' team numbers, so a rare count can't swing a pick on noise."""
        w = self.plan_wr.get(plan, {})
        if k not in w or k + 1 not in w:
            return 0.0
        (a, na), (b, nb) = w[k], w[k + 1]
        n = min(na, nb)
        return (b - a) * 100 * n / (n + K_PLAN)

    def name(self, cid) -> str | None:
        return self.ids.get(str(cid)) if cid else None

    def base(self, c: dict) -> float:
        return patch_points(c, self.L.get("tier_trust", 1.0))

    def assign_enemy_roles(self, names: list[str]) -> dict[str, str]:
        """Most likely role for each enemy champion: best joint assignment by role share."""
        share = self.L["role_share"]
        names = names[:5]
        best, best_p = {}, -1.0
        for perm in itertools.permutations(ROLES, len(names)):
            p = 1.0
            for n, r in zip(names, perm):
                p *= share.get(n, {}).get(r, 0.01)
            if p > best_p:
                best, best_p = dict(zip(names, perm)), p
        return best

    def counts(self, names: list[str]) -> dict:
        info = self.L["info"]
        g = lambda n, k: info.get(n, {}).get(k)
        return {"melee": sum(1 for n in names if g(n, "ranged") is False), "tank": sum(1 for n in names if g(n, "tank")),
                "ap": sum(1 for n in names if g(n, "dmg") == "AP"), "ad": sum(1 for n in names if g(n, "dmg") == "AD"),
                "n": len(names)}

    MIX_TEXT = {"ap0": ("team needs AP", "team still needs AP"), "ap1": ("team needs more AP", "team still light on AP"),
                "ad4": ("keeps the team from going all AD", "too much AD on the team"),
                "front01": ("team needs a frontline", "team still needs a frontline"),
                "front0": ("team has no frontline at all", "team still has no frontline")}

    def team_mix(self, known: list[str], open_roles: list[str | None]):
        """The rest of your team as a spread of (AP, AD, frontline) counts: champions locked or hovered count as
        they are, each teammate still to pick counts as that role's usual spread. Returns a function giving a pick's
        expected team-mix points, split by term, or None without a fitted model."""
        mix = self.L.get("mix")
        if not mix:
            return None
        info, pts, prior = self.L["info"], mix["pts"], mix["role_prior"]
        every = [c for cells in prior.values() for c in cells]
        avg = {}
        for d, f, p in every:
            avg[(d, f)] = avg.get((d, f), 0) + p / len(prior)
        dist = {(sum(info.get(n, {}).get("dmg") == "AP" for n in known),
                 sum(info.get(n, {}).get("dmg") == "AD" for n in known),
                 sum(bool(info.get(n, {}).get("front")) for n in known)): 1.0}
        for role in open_roles:
            cells = prior.get(role) or [[d, f, p] for (d, f), p in avg.items()]
            nxt = {}
            for (a, d_, f_), p0 in dist.items():
                for d, f, p in cells:
                    k = (a + (d == "AP"), d_ + (d == "AD"), f_ + f)
                    nxt[k] = nxt.get(k, 0) + p0 * p
            dist = nxt
        terms = {"ap0": lambda a, d, f: a == 0, "ap1": lambda a, d, f: a == 1,
                 "ad4": lambda a, d, f: d >= 4, "front01": lambda a, d, f: f <= 1, "front0": lambda a, d, f: f == 0}

        self._mix_dist = dist   # kept for the page's Team mix panel

        def expected(dmg: str, front: bool) -> dict:
            out = {k: 0.0 for k in pts}
            for (a, d, f), p in dist.items():
                a2, d2, f2 = a + (dmg == "AP"), d + (dmg == "AD"), f + int(front)
                for k, v in pts.items():
                    if terms[k](a2, d2, f2):
                        out[k] += p * v
            return out
        return expected

    def win_chance(self, role: str, allies: dict[str, str], enemy: dict[str, str], mix_e):
        """Returns odds(champion) for your role: the ladder's win chance for the whole draft with that pick, or with a
        typical pick in your role for None. allies and enemy are role -> champion, known ones only (an unknown one
        counts as its role's usual pick). None without a fit."""
        if not self.odds:
            return None
        edge_of = lambda r, n: self.by_role.get(r, {}).get(n, {}).get("strength", 0.5) - 0.5
        info, mu = self.L["info"], self.L["matchups"]

        def lane(r, a, b):
            m, back = mu.get(r, {}).get(a, {}).get(b), mu.get(r, {}).get(b, {}).get(a)
            return (m[0] - 0.5 - edge_of(r, a) if m else 0.0) - (back[0] - 0.5 - edge_of(r, b) if back else 0.0)

        champ = sum(edge_of(r, n) for r, n in allies.items()) - sum(edge_of(r, n) for r, n in enemy.items())
        lanes = sum(lane(r, n, enemy[r]) for r, n in allies.items() if r in enemy)
        kept = getattr(self, "_mix_dist", None)
        enemy_mix = self.team_mix(list(enemy.values()), [r for r in ROLES if r not in enemy])
        self._mix_dist = kept       # the Team mix panel is about your team
        theirs = sum(enemy_mix("", False).values()) if enemy_mix else 0.0
        ours = lambda dmg, front: sum(mix_e(dmg, front).values()) if mix_e else 0.0
        usual = sum(p * ours(d, bool(f)) for d, f, p in (self.L.get("mix") or {}).get("role_prior", {}).get(role, []))

        def odds(name: str | None) -> float:
            if not name:
                return win_odds.chance(self.odds["weights"], champ, lanes, (usual - theirs) / 100)
            i = info.get(name, {})
            mine = lane(role, name, enemy[role]) if role in enemy else 0.0
            return win_odds.chance(self.odds["weights"], champ + edge_of(role, name), lanes + mine,
                                   (ours(i.get("dmg", "Mixed"), bool(i.get("front"))) - theirs) / 100)
        return odds

    def evaluate(self, s: dict, role_override: str | None) -> dict:
        me = s["localPlayerCellId"]
        mine = {p["cellId"]: p for p in s["myTeam"]}
        my_role = POS.get((mine.get(me, {}).get("assignedPosition") or "").lower()) or role_override or "BOTTOM"
        picks, bans, order = {}, [], []
        for grp in s["actions"]:
            for a in grp:
                if a["type"] == "pick":
                    order.append(a)
                    if a["completed"] and a["championId"]:
                        picks[a["actorCellId"]] = self.name(a["championId"])
                elif a["type"] == "ban" and a["completed"] and a["championId"]:
                    bans.append(self.name(a["championId"]))
        ally_cells = set(mine)
        allies = {c: picks.get(c) for c in ally_cells if c != me}
        enemy = [picks[c] for c in picks if c not in ally_cells]
        my_idx = next((i for i, a in enumerate(order) if a["actorCellId"] == me), 0)
        my_pick = picks.get(me)
        e_roles = self.assign_enemy_roles(enemy)
        opp = next((n for n, r in e_roles.items() if r == my_role), None)
        enemy_after = sum(1 for a in order[my_idx + 1:] if a["actorCellId"] not in ally_cells and not a["completed"])
        enemy_left = 5 - len(enemy)
        # chance the enemy laner is still unknown when you lock: share of remaining enemy picks that come after you
        p_blind = 0.0 if opp else (min(1.0, enemy_after / enemy_left) if enemy_left else 0.0)
        allies_after = sum(1 for a in order[my_idx + 1:] if a["actorCellId"] in ally_cells)
        ac = self.counts([n for n in allies.values() if n])
        ec = self.counts(enemy)
        active = []   # situations already true
        if ec["melee"] >= 3: active.append("vs_melee")
        if ec["n"] - ec["melee"] >= 3: active.append("vs_ranged")
        if ec["ap"] >= 3: active.append("vs_ap")
        if ec["ad"] >= 4: active.append("vs_ad")
        if ec["tank"] >= 2: active.append("vs_engage")
        if ac["tank"] == 0 and ac["n"] >= 3 and allies_after <= 1: active.append("no_tank")
        if ac["ad"] >= 3: active.append("ally_ad")
        if ac["ap"] >= 3: active.append("ally_ap")
        active = [k for k in active if k in SCORED_SITUATIONS]
        # team mix: allies locked, then hovered, then each open role's usual pick
        known, open_roles, mix_rows = [], [], []
        for c in sorted(allies):
            n = picks.get(c) or self.name(mine[c].get("championPickIntent"))
            r = POS.get((mine[c].get("assignedPosition") or "").lower())
            if n and n in self.L["info"]:
                known.append(n)
                ci = self.L["info"][n]
                mix_rows.append({"role": r or "?", "champion": n, "src": "locked" if picks.get(c) else "hover",
                                 "dmg": ci.get("dmg"), "front": bool(ci.get("front"))})
            else:
                open_roles.append(r)
                mix_rows.append({"role": r or "?", "champion": None, "src": "open"})
        mix_e = self.team_mix(known, open_roles)
        # team identity: the plan your locked/hovered teammates are building
        plan_n = {k: [n for n in known if n in s] for k, (_, _, s) in IDENTITIES.items()}
        lead = max(plan_n, key=lambda k: (len(plan_n[k]), self.plan_step(k, len(plan_n[k]))))
        lead = lead if len(plan_n[lead]) >= 2 else None
        mix_base, front_of = None, (lambda c: bool(self.L["info"].get(c["champion"], {}).get(
            "front", c["tank"] or c.get("archetype") in ("Tank", "Fighter"))))
        if mix_e:
            # the team-mix model replaces the per-champion "your team" situations, so they aren't counted twice
            active = [k for k in active if k not in ("no_tank", "ally_ad", "ally_ap")]
            mix_base = {k: 0.0 for k in self.L["mix"]["pts"]}
            for d, f, p in self.L["mix"]["role_prior"].get(my_role, []):
                for k, v in mix_e(d, bool(f)).items():
                    mix_base[k] += p * v
        taken = set(bans) | set(picks.values())
        mu = self.L["matchups"].get(my_role, {})
        syn_role = self.L.get("synergy", {}).get(my_role, {})
        partner_role = PARTNER.get(my_role)
        partner = next((picks.get(c) for c in allies if POS.get((mine[c].get("assignedPosition") or "").lower()) == partner_role and picks.get(c)), None) if partner_role else None
        out = []
        for name, c in self.by_role[my_role].items():
            if name in taken and name != my_pick:
                continue
            why, s_ = [], self.base(c)
            why.append(f"{c['tier']} tier{' (SkillCapped)' if c['tier_src'] == 'SkillCapped' else ''}")
            w_blind = 0.3 + 1.4 * p_blind
            b = (c["blind"] - 0.85) * 15 * w_blind
            s_ += b
            if p_blind >= 0.5 and c["blind"] >= 0.9: why.append(f"safe blind ({round(c['blind'] * 100)}%)")
            if p_blind >= 0.5 and c["blind"] < 0.8: why.append("risky blind")
            if opp:
                m = mu.get(name, {}).get(opp)
                if m:
                    d = (m[0] - c["strength"]) * 100
                    s_ += d
                    if abs(d) >= 0.8: why.append(f"{'+' if d > 0 else ''}{d:.1f} vs {opp} ({m[1]} games)")
                n_o, w_o = self.me.champ_vs_opp.get((my_role, name, opp), (0, 0))
                if n_o >= 2:
                    # what the ladder had on those games' patches, plus what this matchup usually adds
                    w_f, n_f, exp = self.me.opp_record[(my_role, name, opp)]
                    exp += n_f * (m[0] - c["strength"]) if m else 0.0
                    d_o = edge(w_f, n_f, exp) * 100 * W_PERSONAL
                    s_ += d_o
                    if abs(d_o) >= 0.5:
                        why.append(f"{'+' if d_o > 0 else ''}{d_o:.1f} you vs {opp} ({w_o}-{n_o - w_o})")
            if partner:
                sy = syn_role.get(name, {}).get(partner)
                if sy:
                    d_syn = (sy[0] - c["strength"]) * 100 * W_SYN
                    s_ += d_syn
                    if abs(d_syn) >= 0.5: why.append(f"{'+' if d_syn > 0 else ''}{d_syn:.1f} with {partner} ({sy[1]} games)")
            if c["in_pool"]:
                s_ += POOL_BONUS
                why.append(f"your pool (+{POOL_BONUS})")
            m_pts, m_why = self.me.comfort(name)
            if m_pts >= 0.05:
                s_ += m_pts
                if m_pts >= 0.3:
                    why.append(m_why)
            if c["my_games"] >= 5:
                d_me = record_points(c) * W_PERSONAL
                s_ += d_me
                if abs(d_me) >= 0.5:
                    why.append(f"{'+' if d_me > 0 else ''}{d_me:.1f} your record ({c['my_wins']}-{c['my_games'] - c['my_wins']}, old games count less)")
            for k in active:
                d = c["sits"].get(k)
                if d:
                    s_ += d
                    if abs(d) >= 1: why.append(f"{'+' if d > 0 else ''}{d:.1f} {self.L['situations'][k].lower()}")
            fits = [k for k, (_, _, s) in IDENTITIES.items() if name in s]
            if self.plan_wr and fits:
                # only plans your team has started (1+ champion): building on them, or stacking them too far
                steps = {k: self.plan_step(k, len(plan_n[k])) for k in fits if plan_n[k]}
                if steps:
                    d_plan = max(-PLAN_CAP, min(PLAN_CAP, sum(steps.values())))
                    s_ += d_plan
                    k = max(steps, key=lambda k: abs(steps[k]))
                    if abs(d_plan) >= 0.5:
                        lbl = IDENTITIES[k][0].lower()
                        why.append(f"{d_plan:+.1f} {'builds your ' + lbl + ' plan' if d_plan > 0 else 'too much ' + lbl}")
            if mix_e:
                e = mix_e(c["dmg"], front_of(c))
                parts = {k: e[k] - mix_base[k] for k in e}
                d_mix = sum(parts.values())
                s_ += d_mix
                if abs(d_mix) >= 0.8:
                    k = max(parts, key=lambda k: abs(parts[k]))
                    why.append(f"{d_mix:+.1f} {self.MIX_TEXT[k][0 if d_mix > 0 else 1]}")
            out.append({"champion": name, "score": round(s_, 2), "tier": c["tier"], "sc": c["tier_src"] == "SkillCapped",
                        "wr": c["wr_raw"], "blind": c["blind"], "dmg": c["dmg"], "tank": c["tank"], "pool": c["in_pool"],
                        "me": [c["my_games"], c["my_wins"]], "why": why, "plans": fits,
                        "slot": self.slot_of.get((my_role, name), {}).get("slot"),
                        "slot2": self.slot_of.get((my_role, name), {}).get("slot2"),
                        "tags": self.slot_of.get((my_role, name), {}).get("tags", [])})
        out.sort(key=lambda x: -x["score"])
        for x in out:
            x["slot_label"] = self.slot_label(my_role, x["slot"]) if x["slot"] else None
        # replacements: a pool champion banned or taken -> the best pick left in its slot, pool champions first
        replacements = []
        if not my_pick:
            ally_picked = {picks.get(c) for c in allies if picks.get(c)}
            for name, c in self.by_role[my_role].items():
                if not c["in_pool"] or name not in taken:
                    continue
                key = self.slot_of.get((my_role, name), {}).get("slot")
                if not key:
                    continue
                cands = [x for x in out if key in (x["slot"], x["slot2"])]
                pick = next((x for x in cands if x["pool"]), None) or (cands[0] if cands else None)
                replacements.append({"lost": name, "how": "banned" if name in bans else
                                     "taken by your team" if name in ally_picked else "taken by the enemy",
                                     "slot": self.slot_label(my_role, key),
                                     "with": pick["champion"] if pick else None, "pool": bool(pick and pick["pool"]),
                                     "tier": pick["tier"] if pick else None, "sc": bool(pick and pick["sc"])})
        # bans: champions in your lane weighted by how often they appear and how much they hurt your pool
        pool = [x for x in out if x["pool"]][:4]
        threats = []
        for name, c in self.by_role[my_role].items():
            if name in taken or not pool or c["in_pool"]:
                continue
            hurt = sum(
                max(0.0, self.by_role[my_role][p["champion"]]["strength"]
                    - mu.get(p["champion"], {}).get(name, [self.by_role[my_role][p["champion"]]["strength"]])[0])
                for p in pool
            ) / len(pool) * 100
            p_enemy = 0.5 * c["pick_rate"]
            tier_threat = TIER_PTS.get(c["tier"], 2) * 0.5
            ban_score = p_enemy * (max(0.0, (c["strength"] - 0.5) * 100) + hurt + tier_threat) * 10
            threats.append({"champion": name, "score": round(ban_score, 2),
                            "hurt": round(hurt, 1), "tier": c["tier"]})
        threats.sort(key=lambda x: -x["score"])
        needs, mix_panel = [], None
        if mix_e:
            # flags come from the same numbers: what an AP pick, or a frontline pick, is worth over the alternative
            tot = lambda dmg, fr: sum(mix_e(dmg, fr).values())
            ap_gain = tot("AP", False) - tot("AD", False)
            shares = {}
            for d, f, p in self.L["mix"]["role_prior"].get(my_role, []):
                shares[d] = shares.get(d, 0) + p
            fr_gain = sum(p * (tot(d, True) - tot(d, False)) for d, p in shares.items())
            if ap_gain >= 1.5: needs.append(f"Team needs AP damage: an AP pick is worth about +{ap_gain:.1f}")
            if ap_gain <= -1.5: needs.append(f"Team needs AD damage: an AD pick is worth about +{-ap_gain:.1f}")
            if fr_gain >= 1.0:
                needs.append(f"{'Frontline falls to you' if not open_roles else 'Team needs a frontline'}: "
                             f"a tank or bruiser is worth about +{fr_gain:.1f}")
            dist = self._mix_dist
            ev = lambda i: sum(k[i] * p for k, p in dist.items())
            pr = lambda test: sum(p for k, p in dist.items() if test(*k))
            for row in mix_rows:   # what an open role usually brings
                if row["src"] == "open":
                    cells = self.L["mix"]["role_prior"].get(row["role"], [])
                    tot_p = sum(p for _, _, p in cells) or 1
                    row["usual"] = {d: round(sum(p for d_, _, p in cells if d_ == d) / tot_p, 2) for d in ("AP", "AD", "Mixed")}
                    row["usual"]["front"] = round(sum(p for _, f, p in cells if f) / tot_p, 2)
            mix_panel = {"rows": mix_rows, "ap": round(ev(0), 1), "ad": round(ev(1), 1), "front": round(ev(2), 1),
                         "p_no_ap": round(pr(lambda a, d, f: a == 0), 2), "p_ad3": round(pr(lambda a, d, f: d >= 3), 2),
                         "p_front0": round(pr(lambda a, d, f: f == 0), 2),
                         "worth_ap": round(ap_gain, 1), "worth_front": round(fr_gain, 1), "pts": self.L["mix"]["pts"]}
        else:
            if ac["tank"] == 0 and ec["n"] + ac["n"] >= 3: needs.append("No tank on your team yet")
            if ac["ad"] >= 3: needs.append("Team is AD-heavy: AP helps")
            if ac["ap"] >= 3: needs.append("Team is AP-heavy: AD helps")
        # which pool champions bring what the team needs (shown with the pool; the mix score already counts it)
        need_keys = []
        if mix_e:
            if ap_gain >= 1.5: need_keys.append(("AP", "AP damage"))
            if ap_gain <= -1.5: need_keys.append(("AD", "AD damage"))
            if fr_gain >= 1.0: need_keys.append(("frontline", "a frontline"))
        else:
            if ac["tank"] == 0 and ec["n"] + ac["n"] >= 3: need_keys.append(("frontline", "a frontline"))
            if ac["ad"] >= 3: need_keys.append(("AP", "AP damage"))
            if ac["ap"] >= 3: need_keys.append(("AD", "AD damage"))
        if ec["melee"] >= 3: need_keys.append(("vs_melee", "something good vs melee-heavy teams"))
        if ec["tank"] >= 2: need_keys.append(("anti_tank", "something that shreds tanks"))
        pool_needs = [{"need": lbl, "champs": [x["champion"] for x in out if x["pool"] and k in x["tags"]][:3]}
                      for k, lbl in need_keys] if not my_pick else []
        if ec["melee"] >= 3: needs.append("Enemy is melee-heavy")
        if ec["tank"] >= 2: needs.append("Enemy has 2+ tanks")
        opp_rec = None
        if opp and (my_role, opp) in self.me.vs_opp:
            n_o, w_o = self.me.vs_opp[(my_role, opp)]
            opp_rec = {"n": n_o, "w": w_o}
        comp = None
        if len(enemy) == 5 and self.ddragon:
            sup = next((n for n, r in e_roles.items() if r == "UTILITY"), None)
            cls, _, _ = classify([self.nid.get(n, 0) for n in enemy], self.ddragon, self.nid.get(sup))
            comp = self.me.comp_note(cls, my_pick)
        plan = None
        if any(plan_n.values()):
            rows_p = []
            for k, (lbl, expl, _) in IDENTITIES.items():
                if plan_n[k]:
                    n = len(plan_n[k])
                    w = self.plan_wr.get(k, {})
                    rows_p.append({"key": k, "label": lbl, "explain": expl, "members": plan_n[k], "n": n,
                                   "step": round(self.plan_step(k, n), 1),
                                   "wr_next": round(w[n + 1][0] * 100, 1) if n + 1 in w else None})
            rows_p.sort(key=lambda r: (-r["n"], -r["step"]))
            fit = [{"champion": x["champion"], "tier": x["tier"], "sc": x["sc"], "pool": x["pool"], "score": x["score"]}
                   for x in out if lead and lead in x["plans"]][:4]
            lead_step = self.plan_step(lead, len(plan_n[lead])) if lead else 0.0
            plan = {"lead": lead, "label": IDENTITIES[lead][0] if lead else None, "rows": rows_p,
                    "fit": fit if lead_step > -0.5 else [], "full": lead_step <= -0.5}
        # win chance per option and for the whole draft, both teams' types, and what to do about them
        role_of = lambda c: POS.get((mine[c].get("assignedPosition") or "").lower())
        ally_by_role = {role_of(c): n for c in sorted(allies)
                        if (n := picks.get(c) or self.name(mine[c].get("championPickIntent"))) and role_of(c)}
        enemy_by_role = {r: n for n, r in e_roles.items()}
        odds = self.win_chance(my_role, ally_by_role, enemy_by_role, mix_e)
        draft_odds = None
        if odds:
            usual = odds(None)
            for x in out:
                x["odds"] = round(odds(x["champion"]), 4)
                x["odds_gain"] = round(x["odds"] - usual, 4)
            draft_odds = {"now": round(odds(my_pick), 4), "range90": self.odds["check"]["range90"],
                          "games": self.odds["check"]["games"]}
        hover = next((self.name(a["championId"]) for g in s["actions"] for a in g if a["actorCellId"] == me
                      and a["type"] == "pick" and not a["completed"] and a["championId"]), None) \
            or self.name(mine.get(me, {}).get("championPickIntent"))
        ours = draft_read.team_type(known + ([my_pick] if my_pick else []), self.L["info"], self.nid, self.ddragon,
                                    my_pick if my_role == "UTILITY" else ally_by_role.get("UTILITY"))
        theirs = draft_read.team_type(enemy, self.L["info"], self.nid, self.ddragon, enemy_by_role.get("UTILITY"))
        slot = (["B1", "R1", "R2", "B2", "B3", "R3", "R4", "B4", "B5", "R5"][my_idx] if my_idx < 10 else "?")
        phase = s.get("timer", {}).get("phase", "")
        in_ban = any(a["type"] == "ban" and a.get("isInProgress") for g in s["actions"] for a in g)
        return {"role": my_role, "slot": slot, "phase": "BAN" if in_ban else phase, "my_pick": my_pick,
                "intent": self.name(mine.get(me, {}).get("championPickIntent")),
                "opp": opp, "opp_rec": opp_rec, "enemy_comp": comp, "p_blind": round(p_blind, 2), "enemy_after": enemy_after,
                "allies": [{"role": POS.get((mine[c].get("assignedPosition") or "").lower(), "?"), "champion": allies.get(c),
                            "intent": self.name(mine[c].get("championPickIntent"))} for c in sorted(allies)],
                "enemy": [{"champion": n, "role": e_roles.get(n, "?")} for n in enemy],
                "bans": bans, "active": [self.L["situations"][k] for k in active], "needs": needs,
                "picks": out[:10], "pool": [x for x in out if x["pool"]][:10], "bans_suggested": threats[:5],
                "replacements": replacements, "pool_needs": pool_needs,
                # once you've locked: your champion's own row (its notes still follow the enemy picks)
                "mine": next((x for x in out if x["champion"] == my_pick), None) if my_pick else None,
                "mix": mix_panel, "plan": plan, "odds": draft_odds, "ours": ours, "theirs": theirs,
                "hover": next((x for x in out if x["champion"] == hover), None) if hover and not my_pick else None,
                "tips": draft_read.tips(ours, theirs, enemy, mix_panel, bool(my_pick)),
                "all_ranked": [(x["champion"], x["score"]) for x in out],
                "time_left": round(s.get("timer", {}).get("adjustedTimeLeftInPhase", 0) / 1000)}


class DraftLogger:
    """Persist one record per real champ-select session so draft_eval.py can track post-game win rates."""

    def __init__(self, path: Path, patch: str):
        self.path = path
        self.patch = patch
        self.session_id: str | None = None
        self.locked: dict | None = None
        self.last_sig: tuple | None = None
        self.records: list[dict] = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.records.append(json.loads(line))

    def _snapshot(self, d: dict, all_ranked: list[tuple[str, float]]) -> dict:
        my_pick = d["my_pick"]
        names = [n for n, _ in all_ranked]
        scores = dict(all_ranked)
        rank = (names.index(my_pick) + 1) if my_pick in scores else None
        pool_names = [x["champion"] for x in d["pool"]]
        pool_rank = (pool_names.index(my_pick) + 1) if my_pick in pool_names else None
        return {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "slot": d["slot"],
            "opp": d["opp"],
            "p_blind": d["p_blind"],
            "active": d["active"],
            "top3": [x["champion"] for x in d["picks"][:3]],
            "top3_scores": [x["score"] for x in d["picks"][:3]],
            "pool_top1": pool_names[0] if pool_names else None,
            "my_pick": my_pick,
            "my_pick_rank": rank,
            "my_pick_pool_rank": pool_rank,
            "my_pick_score": scores.get(my_pick),
            "draft_odds": (d.get("odds") or {}).get("now"),
        }

    def update(self, draft: dict | None, extra: dict | None = None) -> None:
        """extra: fields added to the record as they are (LobbyRecorder.draft_fields: queued, assigned, game_id)."""
        if not draft:
            self.session_id = None
            self.locked = None
            self.last_sig = None
            return
        all_ranked = draft.get("all_ranked", [])
        if not draft["my_pick"]:
            self.locked = None
            return
        if not self.session_id:
            self.session_id = f"{time.strftime('%Y%m%d_%H%M%S')}_{draft['role']}"
        if not self.locked or self.locked["my_pick"] != draft["my_pick"]:
            self.locked = self._snapshot(draft, all_ranked)
        allies = sorted([a["champion"] for a in draft["allies"] if a["champion"]] + [draft["my_pick"]])
        enemies = sorted(e["champion"] for e in draft["enemy"] if e["champion"])
        sig = (self.session_id, draft["my_pick"], tuple(allies), tuple(enemies), tuple(draft["bans"]))
        if sig == self.last_sig:
            return
        self.last_sig = sig
        rec = {
            "draft_id": self.session_id,
            "date": time.strftime("%Y-%m-%d"),
            "patch": self.patch,
            "scoring_version": SCORING_VERSION,
            "role": draft["role"],
            **(extra or {}),
            "my_pick": draft["my_pick"],
            "at_lock": self.locked,
            "final": {
                **self._snapshot(draft, all_ranked),
                "allies": allies,
                "enemy": enemies,
                "bans": draft["bans"],
                "bans_suggested": [b["champion"] for b in draft["bans_suggested"]],
            },
        }
        idx = next((i for i, r in enumerate(self.records) if r.get("draft_id") == self.session_id), None)
        if idx is None:
            self.records.append(rec)
        else:
            self.records[idx] = rec
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\n".join(json.dumps(r) for r in self.records) + "\n", encoding="utf-8")


LOBBY_LOG = EOG.parent / "lobby_log"   # data/bronze/lobby_log/<date>.jsonl (git-ignored with the rest of data/)
SECRET_WORDS = ("password", "jwt", "token", "chatdetails")


def scrub(x):
    """A copy without chat logins or tokens (the client puts them in lobby and champ select payloads)."""
    if isinstance(x, dict):
        return {k: scrub(v) for k, v in x.items() if not any(w in k.lower() for w in SECRET_WORDS)}
    if isinstance(x, list):
        return [scrub(v) for v in x]
    return x


class LobbyRecorder:
    """The whole queue → champ select → game process, as an append-only event log per day, so it can be combed
    through later: which roles you queued (and how: two roles, primary Fill, secondary Fill), what the queue did
    (search state, dodges), every change in champ select (hovers, bans, locks, trades and swaps, with the tool's
    top 3 at that moment), and the game it became (gameId, which joins to match-v5 as NA1_<gameId>).
    Events are written only when something changes; the timer alone never counts as a change."""

    SESSION_KEYS = ("gameId", "localPlayerCellId", "myTeam", "theirTeam", "actions", "bans", "trades",
                    "pickOrderSwaps", "positionSwaps", "benchChampions", "isCustomGame", "allowRerolling")

    def __init__(self, folder: Path = LOBBY_LOG):
        self.folder = folder
        self.last: dict[str, str] = {}      # event kind -> signature of what was written last
        self.queue: dict | None = None      # your latest queued roles: {queue_id, first, second}
        self.game_id: int | None = None
        self.last_ranked = 0.0

    def _write(self, kind: str, body: dict, sig_body=None) -> bool:
        sig = json.dumps(sig_body if sig_body is not None else body, sort_keys=True, default=str)
        if self.last.get(kind) == sig:
            return False
        self.last[kind] = sig
        self.folder.mkdir(parents=True, exist_ok=True)
        ev = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": kind, **body}
        with (self.folder / f"{time.strftime('%Y-%m-%d')}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, default=str) + "\n")
        return True

    def tick(self, client: "Client", sess: dict | None, evaluated: dict | None) -> None:
        try:
            phase, st = client.get("/lol-gameflow/v1/gameflow-phase")
            if st == "ok" and isinstance(phase, str):
                body = {"phase": phase}
                if phase in ("InProgress", "WaitingForStats", "PreEndOfGame", "EndOfGame"):
                    gs, gst = client.get("/lol-gameflow/v1/session")
                    gid = ((gs or {}).get("gameData") or {}).get("gameId") if gst == "ok" else None
                    if gid:
                        self.game_id = gid
                    body["game_id"] = self.game_id
                self._write("phase", body, phase)
            if phase in ("Lobby", "Matchmaking", "ReadyCheck"):
                self.game_id = None                  # a new game is coming: forget the last one
                self._lobby(client)
            if phase in ("None", "Lobby", "EndOfGame") and time.time() - self.last_ranked > 20:
                self.last_ranked = time.time()
                self._ranked(client)
            if phase in ("Matchmaking", "ReadyCheck"):
                srch, sst = client.get("/lol-matchmaking/v1/search")
                if sst == "ok" and isinstance(srch, dict):
                    body = {k: srch.get(k) for k in ("searchState", "estimatedQueueTime", "timeInQueue",
                                                       "dodgeData", "lowPriorityData", "errors")}
                    rc = srch.get("readyCheck") or {}
                    body["ready_check"] = {k: rc.get(k) for k in ("state", "playerResponse")} if rc else None
                    self._write("search", body, {k: body[k] for k in ("searchState", "dodgeData", "errors",
                                                                      "ready_check")})
            if sess:
                self._champ_select(sess, evaluated)
        except Exception as e:   # never let logging stop the draft helper
            print(f"lobby log skipped: {e}")

    def _lobby(self, client: "Client") -> None:
        lob, st = client.get("/lol-lobby/v2/lobby")
        if st != "ok" or not isinstance(lob, dict):
            return
        me = lob.get("localMember") or {}
        cfg = lob.get("gameConfig") or {}
        q = {"queue_id": cfg.get("queueId"), "first": me.get("firstPositionPreference") or "",
             "second": me.get("secondPositionPreference") or "", "role_queue": bool(cfg.get("showPositionSelector"))}
        self.queue = q if q["role_queue"] else None
        members = [{"first": m.get("firstPositionPreference"), "second": m.get("secondPositionPreference"),
                    "me": m.get("puuid") == me.get("puuid"), "leader": m.get("isLeader")}
                   for m in lob.get("members") or []]
        self._write("lobby", {**q, "party_size": len(members), "party": members})

    def _ranked(self, client: "Client") -> None:
        """Rank and LP for solo/duo and flex, written when they change: one event per LP change (a game, a dodge,
        decay), the raw material for LP gains/losses per game (MMR vs rank) and the dodge advisor."""
        d, st = client.get("/lol-ranked/v1/current-ranked-stats")
        if st != "ok" or not isinstance(d, dict):
            return
        keys = ("tier", "division", "leaguePoints", "wins", "losses", "miniSeriesProgress", "isProvisional",
                "provisionalGamesRemaining")
        qm = d.get("queueMap") or {}
        body = {q: {k: (qm.get(q) or {}).get(k) for k in keys} for q in ("RANKED_SOLO_5x5", "RANKED_FLEX_SR")}
        self._write("ranked", body)

    def _champ_select(self, sess: dict, evaluated: dict | None) -> None:
        raw = scrub({k: sess.get(k) for k in self.SESSION_KEYS})
        if sess.get("gameId"):
            self.game_id = sess["gameId"]
        cell = sess.get("localPlayerCellId")
        mine = next((p for p in sess.get("myTeam") or [] if p.get("cellId") == cell), {})
        timer = sess.get("timer") or {}
        body = {"game_id": sess.get("gameId"), "queued": self.queue, "assigned": mine.get("assignedPosition"),
                "timer_phase": timer.get("phase"), "time_left_s": round((timer.get("adjustedTimeLeftInPhase") or 0) / 1000),
                "tool_top3": [x["champion"] for x in (evaluated or {}).get("picks", [])[:3]],
                "tool_pool_top3": [x["champion"] for x in (evaluated or {}).get("pool", [])[:3]],
                "session": raw}
        self._write("champ_select", body, {"s": raw, "p": timer.get("phase"), "top": body["tool_top3"]})

    def draft_fields(self, assigned: str | None) -> dict:
        """queued / assigned / got for the draft_log record. got: "primary" or "secondary" (the role you named),
        "fill" (a role you didn't name, through the Fill you queued), "autofill" (a role you didn't name, with
        no Fill queued), or None when the queued roles weren't seen (live_lobby started mid-queue)."""
        q = self.queue or {}
        first, second = (q.get("first") or "").upper(), (q.get("second") or "").upper()
        a = POS.get((assigned or "").lower())
        got = None
        if q and a:
            got = ("primary" if a == first else "secondary" if a == second
                   else "fill" if "FILL" in (first, second) else "autofill")
        return {"queued": [first, second] if q else None, "queue_id": q.get("queue_id"), "assigned": a,
                "got": got, "game_id": self.game_id}


def is_role_draft(sess: dict | None, role_override: str | None) -> bool:
    """True for a Summoner's Rift draft with roles. ARAM modes (Mayhem included) give nobody a position and have
    a champion bench: no suggestions and no draft_log record for those. A blind or custom game without positions
    counts only when --role says which role you play."""
    if not sess or sess.get("benchEnabled") or sess.get("benchChampions"):
        return False
    return bool(role_override) or any(p.get("assignedPosition") for p in sess.get("myTeam") or [])


# ---------------------------------------------------------------- server
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me")
    ap.add_argument("--port", type=int, default=8833)
    ap.add_argument("--lockfile", help="path to the client's lockfile if League is installed somewhere unusual")
    ap.add_argument("--role", choices=list(POS), help="your role when the client gives none (blind or normal draft)")
    ap.add_argument("--tier", help="rank tier for the role odds (e.g. GOLD); default: your solo/duo tier from the client")
    ap.add_argument("--no-lobby-log", action="store_true",
                    help="don't keep the queue / champ select event log (data/bronze/lobby_log/)")
    ap.add_argument("--demo", action="store_true", help="replay a scripted ranked draft instead of reading the client")
    ap.add_argument("--cell", type=int, default=3, help="demo: your pick slot cell 0-4 (3 = B4)")
    ap.add_argument("--speed", type=float, default=3.0, help="demo: seconds per draft step")
    a = ap.parse_args()

    live_path = GOLD / "players" / a.label / "champ_map" / "live.json"
    if not live_path.exists():
        raise SystemExit(f"{live_path} not found: run python -m lol_roles.champ_map --label {a.label} first.")
    # Files the scoring is built from. auto_refresh (or a manual run) rewrites them; the page reloads them between
    # drafts, so it never needs a restart to pick up new data.
    watched = [live_path, SILVER / "players" / a.label / "my_games.parquet", SILVER / "players" / a.label / "mastery.json",
               ODDS, SILVER / "player_games.parquet", SLOTS_JSON, win_odds.OUT]
    status_path = GOLD / "players" / a.label / "refresh_status.json"
    sig = lambda: tuple(f.stat().st_mtime if f.exists() else 0 for f in watched)

    session = load_session(a.label)

    def load():
        sc = Scorer(json.loads(live_path.read_text(encoding="utf-8")), Personal(a.label))
        sc.apply_session(session)
        od = RoleOdds()
        return sc, od, RolePlanner(a.label, od, sc.L)

    def refresh_info() -> dict | None:
        try:
            r = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return {"at": r.get("finished"), "mode": r.get("mode"), "key": r.get("key"), "ok": r.get("ok"),
                "failed": [x["step"] for x in r.get("steps", []) if x["status"] == "failed"]}

    scorer, odds, planner = load()
    role = POS.get(a.role) if a.role else None
    state = {"status": "starting", "patch": scorer.L["patch"], "built": scorer.L["built"], "demo": a.demo,
             "refresh": refresh_info()}
    lock = threading.Lock()
    logger = None if a.demo else DraftLogger(GOLD / "players" / a.label / "draft_log.jsonl", scorer.L["patch"])
    recorder = None if a.demo or a.no_lobby_log else LobbyRecorder()

    def poll():
        nonlocal scorer, odds, planner
        loaded, last_check, last_eog = sig(), time.time(), 0.0
        client = Client(a.lockfile)
        # demo: a few seconds in a Bot/Support lobby, then the scripted draft
        demo = itertools.cycle([None] * 3 + list(demo_sessions(scorer.ids, a.cell, a.role or "bottom"))) if a.demo else None
        cache: dict = {}
        while True:
            lobby = None
            if demo:
                sess, status = next(demo), "ok"
                if not sess:
                    status, lobby = "idle", odds.lobby("BOTTOM", "UTILITY", a.tier or "GOLD")
                    if lobby:
                        lobby["plan"] = planner.plan(a.tier or "GOLD", "BOTTOM", "UTILITY")
                        lobby["game_plan"] = scorer.game_plan("BOTTOM")
            else:
                sess, status = client.get("/lol-champ-select/v1/session")
                if not sess and status == "idle":
                    lobby = read_lobby(client, odds, a.tier, cache, planner)
                    if lobby and lobby.get("first") in ROLES:
                        lobby["game_plan"] = scorer.game_plan(lobby["first"])
            if not demo and not sess and time.time() - last_eog > 15:   # after a game: keep the end-of-game screen
                last_eog = time.time()
                save_eog(client)
            if not sess and time.time() - last_check > 60:   # between drafts: pick up refreshed data
                last_check = time.time()
                now = sig()
                if now != loaded:
                    try:
                        scorer, odds, planner = load()
                        loaded = now
                        if logger:
                            logger.patch = scorer.L["patch"]
                        with lock:
                            state.update(patch=scorer.L["patch"], built=scorer.L["built"], reloaded=time.strftime("%H:%M"))
                    except Exception as e:   # a refresh mid-write: keep the old data, try again next minute
                        print(f"reload skipped: {e}")
                with lock:
                    state["refresh"] = refresh_info()
            role_draft = is_role_draft(sess, role)
            evaluated = scorer.evaluate(sess, role) if role_draft else None
            if recorder:
                recorder.tick(client, sess, evaluated)
            if logger:
                mine = next((p for p in (sess or {}).get("myTeam") or []
                             if p.get("cellId") == (sess or {}).get("localPlayerCellId")), {})
                logger.update(evaluated, recorder.draft_fields(mine.get("assignedPosition")) if recorder else None)
            if evaluated:
                evaluated.pop("all_ranked", None)
            with lock:
                state["status"] = status if status != "ok" else "draft" if role_draft else "norole"
                state["draft"] = evaluated
                state["lobby"] = lobby
                state["at"] = time.strftime("%H:%M:%S")
            time.sleep(a.speed if a.demo else 1.0)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/state"):
                with lock:
                    body, ctype = json.dumps(state).encode(), "application/json"
            elif self.path.startswith("/pool"):
                with lock:
                    d = state.get("draft") or {}
                    lob = state.get("lobby") or {}
                    hint = d.get("role") or lob.get("first") or role
                    body, ctype = json.dumps(scorer.pool_view(session, hint)).encode(), "application/json"
            elif self.path in ("/", "/index.html"):
                body, ctype = PAGE.read_bytes(), "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            """Pool tab edits: {role, champion, on} toggles one champion; {role, reset: true} goes back to
            lobby_pool.csv for that role; {role, clear: true} empties it (the champion map's pool is used);
            {role, save: true} writes the role's session list into lobby_pool.csv (your long-term pool);
            {save_all: true} does that for every role that differs from lobby_pool.csv."""
            if not self.path.startswith("/pool"):
                self.send_error(404)
                return
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                r = "ALL" if req.get("save_all") else req["role"]
                if r not in ROLES and r != "ALL":
                    raise ValueError(r)
            except (ValueError, KeyError, TypeError):
                self.send_error(400)
                return
            saved = None
            with lock:
                if r == "ALL":
                    saved = save_all_long_term(session, scorer.slot_of)
                elif req.get("save"):
                    if not session[r]:
                        self.send_error(400, "nothing to save")
                        return
                    saved = save_long_term(r, session[r], scorer.slot_of)
                elif req.get("reset"):
                    session[r] = long_term_pool()[r]
                elif req.get("clear"):
                    session[r] = []
                else:
                    name = req.get("champion")
                    if name not in scorer.by_role[r]:
                        self.send_error(400)
                        return
                    cur = [c for c in session[r] if c != name]
                    session[r] = cur + [name] if req.get("on") else cur
                save_session(a.label, session)
                scorer.apply_session(session)
                body = json.dumps({"session": session, "saved": saved}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        # Windows lets a second copy share the port when SO_REUSEADDR is on, and then a demo can answer
        # the browser instead of the real draft. Refuse to share the port instead.
        allow_reuse_address = False

    try:
        srv = Server(("127.0.0.1", a.port), Handler)
    except OSError:
        raise SystemExit(f"Port {a.port} is already in use: live_lobby (or its demo) is probably already running in "
                         f"another terminal. Stop that one with Ctrl+C, or start this one with --port {a.port + 1}.")
    threading.Thread(target=poll, daemon=True).start()
    print(f"Live champ select on http://127.0.0.1:{a.port}  ({'demo draft' if a.demo else 'waiting for the League client'})"
          f"  patch {scorer.L['patch']}. Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
