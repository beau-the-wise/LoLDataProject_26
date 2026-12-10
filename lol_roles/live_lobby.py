"""Live champ select: reads the League client while you draft and re-ranks your picks as champions lock in.

    python -m lol_roles.live_lobby                 # start, then open http://127.0.0.1:8833 next to the client
    python -m lol_roles.live_lobby --demo          # replay a scripted ranked draft (no client needed)
    python -m lol_roles.live_lobby --demo --cell 4 --role utility --speed 2

How it connects: the League client runs a local HTTPS API (the "LCU" API that Porofessor, Mobalytics and Blitz
read). Its port and password are in the `lockfile` next to the client while it is open. This script only reads
/lol-champ-select/v1/session from 127.0.0.1: no Riot servers, no key, nothing sent anywhere, no player names used.

Scoring (points, added up; read it as a ranking, not a promise). Inputs come from champ_map's live.json:
  tier      SkillCapped's tier where listed (else the data tier) and the champion's win rate in your role.
  blind     blind-pick safety, weighted by the chance your lane opponent still picks after you.
  matchup   once your lane opponent is locked: your shrunk win rate against them minus your usual one.
  pool      +1.5 for champions in your pool (comfort).
  comp      measured win-rate changes for situations that are already true (enemy has 3+ melee, your team has
            no other tank with at most one ally left to pick, ...).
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

from .my_comps import GOLD

HERE = Path(__file__).resolve().parent
PAGE = HERE / "live_template.html"
ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
POS = {"top": "TOP", "jungle": "JUNGLE", "middle": "MIDDLE", "bottom": "BOTTOM", "utility": "UTILITY"}
TIER_PTS = {"OP": 5, "S": 4, "A": 3, "B": 2, "C": 1, "D": 0}
POOL_BONUS = 1.5   # comfort: a champion you know plays better than its crawl numbers say
LOCKFILES = [Path(r"C:\Riot Games\League of Legends\lockfile"), Path(r"D:\Riot Games\League of Legends\lockfile"),
             Path(r"C:\Program Files\Riot Games\League of Legends\lockfile")]


# ---------------------------------------------------------------- League client (LCU) connection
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


# ---------------------------------------------------------------- scoring
class Scorer:
    def __init__(self, live: dict):
        self.L = live
        self.ids = live["ids"]
        self.by_role = {r: {c["champion"]: c for c in live["champs"] if c["role"] == r} for r in ROLES}

    def name(self, cid) -> str | None:
        return self.ids.get(str(cid)) if cid else None

    def base(self, c: dict) -> float:
        s = TIER_PTS.get(c["tier"], 2) * 3 + (1 if c["tier_src"] == "SkillCapped" else 0)
        s += (c["strength"] - 0.5) * 100
        if c.get("small_sample") and c["tier_src"] != "SkillCapped":
            s -= 2
        return s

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
        enemy_after = sum(1 for a in order[my_idx + 1:] if a["actorCellId"] not in ally_cells)
        enemy_left = 5 - len(enemy)
        # chance the enemy laner is still unknown when you lock: share of remaining enemy picks that come after you
        p_blind = 0.0 if opp else (enemy_after / enemy_left if enemy_left else 0.0)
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
        taken = set(bans) | set(picks.values())
        mu = self.L["matchups"].get(my_role, {})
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
                    if abs(d) >= 1: why.append(f"{'+' if d > 0 else ''}{d:.1f} vs {opp} ({m[1]} games)")
            if c["in_pool"]:
                s_ += POOL_BONUS
                why.append(f"your pool (+{POOL_BONUS})")
            for k in active:
                d = c["sits"].get(k)
                if d:
                    s_ += d
                    if abs(d) >= 1: why.append(f"{'+' if d > 0 else ''}{d:.1f} {self.L['situations'][k].lower()}")
            out.append({"champion": name, "score": round(s_, 2), "tier": c["tier"], "sc": c["tier_src"] == "SkillCapped",
                        "wr": c["wr_raw"], "blind": c["blind"], "dmg": c["dmg"], "tank": c["tank"], "pool": c["in_pool"],
                        "me": [c["my_games"], c["my_wins"]], "why": why})
        out.sort(key=lambda x: -x["score"])
        # bans: champions in your lane that hurt your pool most, while bans are still open
        pool = [x for x in out if x["pool"]][:4]
        threats = []
        for name, c in self.by_role[my_role].items():
            if name in taken or not pool or c["in_pool"]:
                continue
            hurt = sum(max(0.0, self.by_role[my_role][p["champion"]]["strength"] - mu.get(p["champion"], {}).get(name, [0.5])[0])
                       for p in pool) / len(pool) * 100
            threats.append({"champion": name, "score": round((c["strength"] - 0.5) * 100 + hurt + c["pick_rate"] * 20, 2),
                            "hurt": round(hurt, 1), "tier": c["tier"]})
        threats.sort(key=lambda x: -x["score"])
        needs = []
        if ac["tank"] == 0 and ec["n"] + ac["n"] >= 3: needs.append("No tank on your team yet")
        if ac["ad"] >= 3: needs.append("Team is AD-heavy: AP helps")
        if ac["ap"] >= 3: needs.append("Team is AP-heavy: AD helps")
        if ec["melee"] >= 3: needs.append("Enemy is melee-heavy")
        if ec["tank"] >= 2: needs.append("Enemy has 2+ tanks")
        slot = (["B1", "R1", "R2", "B2", "B3", "R3", "R4", "B4", "B5", "R5"][my_idx] if my_idx < 10 else "?")
        phase = s.get("timer", {}).get("phase", "")
        in_ban = any(a["type"] == "ban" and a.get("isInProgress") for g in s["actions"] for a in g)
        return {"role": my_role, "slot": slot, "phase": "BAN" if in_ban else phase, "my_pick": my_pick,
                "intent": self.name(mine.get(me, {}).get("championPickIntent")),
                "opp": opp, "p_blind": round(p_blind, 2), "enemy_after": enemy_after,
                "allies": [{"role": POS.get((mine[c].get("assignedPosition") or "").lower(), "?"), "champion": allies.get(c),
                            "intent": self.name(mine[c].get("championPickIntent"))} for c in sorted(allies)],
                "enemy": [{"champion": n, "role": e_roles.get(n, "?")} for n in enemy],
                "bans": bans, "active": [self.L["situations"][k] for k in active], "needs": needs,
                "picks": out[:10], "pool": [x for x in out if x["pool"]][:6], "bans_suggested": threats[:5],
                "time_left": round(s.get("timer", {}).get("adjustedTimeLeftInPhase", 0) / 1000)}


# ---------------------------------------------------------------- server
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me")
    ap.add_argument("--port", type=int, default=8833)
    ap.add_argument("--lockfile", help="path to the client's lockfile if League is installed somewhere unusual")
    ap.add_argument("--role", choices=list(POS), help="your role when the client gives none (blind or normal draft)")
    ap.add_argument("--demo", action="store_true", help="replay a scripted ranked draft instead of reading the client")
    ap.add_argument("--cell", type=int, default=3, help="demo: your pick slot cell 0-4 (3 = B4)")
    ap.add_argument("--speed", type=float, default=3.0, help="demo: seconds per draft step")
    a = ap.parse_args()

    live_path = GOLD / "players" / a.label / "champ_map" / "live.json"
    if not live_path.exists():
        raise SystemExit(f"{live_path} not found: run python -m lol_roles.champ_map --label {a.label} first.")
    scorer = Scorer(json.loads(live_path.read_text(encoding="utf-8")))
    role = POS.get(a.role) if a.role else None
    state = {"status": "starting", "patch": scorer.L["patch"], "built": scorer.L["built"], "demo": a.demo}
    lock = threading.Lock()

    def poll():
        client = Client(a.lockfile)
        demo = itertools.cycle(list(demo_sessions(scorer.ids, a.cell, a.role or "bottom"))) if a.demo else None
        while True:
            if demo:
                sess, status = next(demo), "ok"
            else:
                sess, status = client.get("/lol-champ-select/v1/session")
            with lock:
                state["status"] = status if status != "ok" else "draft"
                state["draft"] = scorer.evaluate(sess, role) if sess else None
                state["at"] = time.strftime("%H:%M:%S")
            time.sleep(a.speed if a.demo else 1.0)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/state"):
                with lock:
                    body, ctype = json.dumps(state).encode(), "application/json"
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

        def log_message(self, *args):
            pass

    threading.Thread(target=poll, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"Live champ select on http://127.0.0.1:{a.port}  ({'demo draft' if a.demo else 'waiting for the League client'})"
          f"  patch {scorer.L['patch']}. Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
