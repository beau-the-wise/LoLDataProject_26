"""League Lab: every tool in one window. Double-click "League Lab.cmd" in the project folder (no terminal needed).

    python -m lol_roles.app              # what the .cmd runs
    python -m lol_roles.app --no-window  # server only, then open http://127.0.0.1:8830 yourself

Tabs: live champ select (started for you, with its overlay beside the League client), pool review, champion map and the other pages, reloaded when they are rebuilt.
Buttons: update your games (auto_refresh daily), run the ladder crawl (auto_refresh weekly), save a new Riot key.

It runs on this computer only (127.0.0.1). Close the window and it shuts down about 10 minutes later, once any
update has finished. Log: data/logs/app.log.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from dotenv import dotenv_values

from .check_key import KEY_PATTERN
from .collect import crawl_every

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GOLD, LOGS, ENV = ROOT / "data" / "gold", ROOT / "data" / "logs", ROOT / ".env"
PORT, LIVE_PORT = 8830, 8833
OVERLAY_OFF = ROOT / "data" / "overlay.off"   # exists = overlay hidden (overlay.py checks it)
PBIX = ROOT / "LoL_dash_v1.pbix"
IDLE_EXIT = 600                      # seconds without the window asking for news before the app shuts down
APP_ID = "league-lab"
# First-run guess for a crawl, in minutes: 150 players at up to 21 requests each on a 100-requests-per-2-minutes key,
# then the rebuild. Finished crawls replace it (data/logs/crawl_times.json).
CRAWL_GUESS, REBUILD_GUESS, CRAWL_TIERS = 63, 15, 5
KEY_TRIES, KEY_WAIT = 6, 4           # a brand-new key can be refused at first: test it for about 20 seconds
HIDE = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # Windows: no console windows popping up


def pages(label: str) -> list[dict]:
    """Every tool page that exists, in tab order. "url" pages are other local servers, the rest are files."""
    p = GOLD / "players" / label
    found = [("live", "Live draft", None),
             ("pool", "Pool review", p / "pool_review.html"),
             ("map", "Champion map", p / f"{label}_champ_map.html"),
             ("rubric", "Lobby rubric", p / f"{label}_lobby_rubric.html"),
             ("dash", "My dashboard", p / f"{label}_league_dashboard.html"),
             ("recent", "Recent games", p / "recent_games.html"),
             ("comps", "Team comps", GOLD / "comp_traits.html"),
             ("odds", "Role odds", ROOT / "role-odds.html")]
    for f in sorted((GOLD / "players").glob("*/*_league_dashboard.html")):
        if f.parent.name != label:
            found.append((f"dash-{f.parent.name}", f"{f.parent.name.title()}'s dashboard", f))
    for f in sorted((GOLD / "teams").glob("*/*_team_prep.html")):
        found.append((f"team-{f.parent.name}", f"Team prep: {f.parent.name.replace('_', ' ')}", f))
    return [{"key": k, "title": t, "file": f} for k, t, f in found if f is None or f.exists()]


def python_exe() -> str:
    """python.exe next to pythonw.exe: with HIDE its children share one hidden console, so nothing flashes up."""
    exe = Path(sys.executable)
    plain = exe.with_name("python.exe")
    return str(plain if exe.name.lower() == "pythonw.exe" and plain.exists() else exe)


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


class Lab:
    def __init__(self, label: str):
        self.label = label
        self.live: subprocess.Popen | None = None
        self.overlay: subprocess.Popen | None = None
        self.job: dict | None = None        # {mode, proc, started}
        self.last_job: dict | None = None
        self.key = {"status": "checking", "at": 0.0}
        self.seen = time.time()
        self.lock = threading.Lock()

    # --- live champ select -------------------------------------------------
    def start_live(self) -> None:
        if port_open(LIVE_PORT) or (self.live and self.live.poll() is None):
            return
        with (LOGS / "live_lobby.log").open("w", encoding="utf-8") as log:
            self.live = subprocess.Popen([python_exe(), "-u", "-m", "lol_roles.live_lobby", "--label", self.label], cwd=ROOT,
                                         stdout=log, stderr=subprocess.STDOUT, creationflags=HIDE)

    def start_overlay(self) -> None:
        """The panel beside the League client. It stays hidden until there is a lobby or a draft to show."""
        if os.name != "nt" or (self.overlay and self.overlay.poll() is None):
            return
        with (LOGS / "overlay.log").open("w", encoding="utf-8") as log:
            self.overlay = subprocess.Popen([python_exe(), "-u", "-m", "lol_roles.overlay", "--port", str(LIVE_PORT)], cwd=ROOT,
                                            stdout=log, stderr=subprocess.STDOUT, creationflags=HIDE)

    def toggle_overlay(self) -> str:
        try:
            if OVERLAY_OFF.exists():
                OVERLAY_OFF.unlink()
                self.start_overlay()
            else:
                OVERLAY_OFF.touch()
        except OSError:
            return "Couldn't change the overlay setting."
        return ""

    # --- Riot key ----------------------------------------------------------
    @staticmethod
    def try_key(key: str) -> str:
        try:
            r = requests.get("https://na1.api.riotgames.com/lol/status/v4/platform-data",
                             headers={"X-Riot-Token": key}, timeout=15)
        except requests.RequestException:
            return "offline"
        return "ok" if r.status_code == 200 else "expired" if r.status_code in (401, 403) else "offline"

    def check_key(self) -> None:
        # read the file, never os.environ: updates start as child processes and must see the newest key
        key = (dotenv_values(ENV).get("RIOT_API_KEY") or "").strip() if ENV.exists() else ""
        self.key = {"status": self.try_key(key) if key else "missing", "at": time.time()}

    def save_key(self, key: str) -> str:
        key = key.strip()
        if not re.fullmatch(KEY_PATTERN, key):
            return "That doesn't look like a Riot key. It should start with RGAPI-."
        for i in range(KEY_TRIES):
            status = self.try_key(key)
            if status != "expired":
                break
            if i < KEY_TRIES - 1:
                time.sleep(KEY_WAIT)
        if status != "ok":
            return ("Riot is still refusing that key. If you just made it, wait a minute and try again; otherwise make a "
                    "new one.") if status == "expired" else "Couldn't reach Riot to test it. Try again."
        lines = ENV.read_text(encoding="utf-8-sig").splitlines() if ENV.exists() else []
        lines = [x for x in lines if not re.match(r"\s*RIOT_API_KEY\s*=", x)] + [f"RIOT_API_KEY={key}"]
        tmp = ENV.with_name(".env.tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(ENV)
        self.key = {"status": "ok", "at": time.time()}
        return ""

    # --- updates -----------------------------------------------------------
    def other_refresh(self) -> bool:
        f = LOGS / "refresh.lock"
        return f.exists() and time.time() - f.stat().st_mtime < 6 * 3600

    def start_job(self, mode: str) -> str:
        with self.lock:
            if self.job or self.other_refresh():
                return "An update is already running."
            self.check_key()
            if self.key["status"] == "offline":
                return "Can't reach Riot right now. Try again in a minute."
            if self.key["status"] != "ok":
                return "Your Riot key isn't working. Add a new one first."
            proc = subprocess.Popen([python_exe(), "-m", "lol_roles.auto_refresh", mode, "--label", self.label], cwd=ROOT,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDE)
            self.job = {"mode": mode, "proc": proc, "started": time.time()}
        return ""

    def stop_job(self) -> None:
        with self.lock:
            if not self.job:
                return
            proc = self.job["proc"]
            if os.name == "nt":   # the update runs each step as its own process: stop them all
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=HIDE)
            else:
                proc.terminate()
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                pass
            (LOGS / "refresh.lock").unlink(missing_ok=True)
            self.last_job = {"mode": self.job["mode"], "ok": False, "text": "stopped"}
            self.job = None

    @staticmethod
    def crawl_times() -> list[dict]:
        """Past full crawls: [{total, crawl}] in minutes, newest last."""
        try:
            return json.loads((LOGS / "crawl_times.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def remember_crawl(self, started: float, steps: list[dict]) -> None:
        crawl = next((s for s in steps if s["step"] == "ladder crawl" and s["status"] == "ok"), None)
        if crawl:
            row = {"total": round((time.time() - started) / 60, 1), "crawl": round(crawl["seconds"] / 60, 1)}
            (LOGS / "crawl_times.json").write_text(json.dumps((self.crawl_times() + [row])[-10:]), encoding="utf-8")

    def expected(self) -> tuple[float, float]:
        """(minutes a whole crawl takes, minutes of that spent after the download), from your last 3 crawls."""
        past = self.crawl_times()[-3:]
        if not past:
            return CRAWL_GUESS + REBUILD_GUESS, REBUILD_GUESS
        return (sum(p["total"] for p in past) / len(past), sum(p["total"] - p["crawl"] for p in past) / len(past))

    def minutes_left(self, started: float, step: str, text: str) -> int | None:
        gone = (time.time() - started) / 60
        total, after = self.expected()
        if step != "ladder crawl":
            return None if step == "starting" else max(1, round(after - (gone - (self.job or {}).get("crawl_end", gone))))
        sampled = [int(n) for n in re.findall(r"^\[[A-Z]+\] sampled (\d+) players", text, re.M)]
        done = re.findall(r"^\s*(\d+)/\d+ \d+ games", text, re.M)
        if len(done) < 5:           # too early to measure the speed
            return max(1, round(total - gone))
        players = sum(sampled) + sampled[-1] * max(0, CRAWL_TIERS - len(sampled))
        return max(1, round(gone / len(done) * (players - len(done)) + after))

    def refresh_status(self) -> dict:
        try:
            return json.loads((GOLD / "players" / self.label / "refresh_status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def job_view(self) -> dict | None:
        with self.lock:
            j = self.job
            if j and j["proc"].poll() is not None:
                r = self.refresh_status()
                failed = [s["step"] for s in r.get("steps", []) if s["status"] == "failed"]
                skipped = [f"{s['step']} ({s.get('why')})" for s in r.get("steps", []) if s["status"] == "skipped"]
                ok = j["proc"].returncode == 0 and not failed
                text = ("failed: " + ", ".join(failed) if failed else "finished" if ok else "stopped early, see data/logs")
                if ok and j["mode"] == "weekly":
                    self.remember_crawl(j["started"], r.get("steps", []))
                self.last_job = {"mode": j["mode"], "ok": ok, "text": text + ("; skipped " + ", ".join(skipped) if skipped else "")}
                self.job = j = None
            if not j:
                return None
            out = {"mode": j["mode"], "minutes": int((time.time() - j["started"]) / 60), "step": "starting", "line": "",
                   "left": None}
            logs = [f for f in LOGS.glob(f"refresh_*_{j['mode']}.log") if f.stat().st_mtime >= j["started"] - 60]
            if logs:
                text = max(logs, key=lambda f: f.stat().st_mtime).read_text(encoding="utf-8", errors="replace")
                steps = re.findall(r"^## ([^:\n]+):", text, re.M)
                out["step"] = steps[-1] if steps else "starting"
                tiers = re.findall(r"^\[([A-Z]+)\]", text, re.M)
                last = next((x.strip() for x in reversed(text.splitlines()) if x.strip()), "")
                m = re.match(r"(\d+)/(\d+) ", last)
                if out["step"] == "ladder crawl" and tiers and m:
                    last = f"{tiers[-1].title()}: player {m[1]} of {m[2]}"
                if j["mode"] == "weekly":
                    if out["step"] not in ("starting", "ladder crawl"):
                        j.setdefault("crawl_end", (time.time() - j["started"]) / 60)
                    out["left"] = self.minutes_left(j["started"], out["step"], text)
                out["line"] = "" if last.startswith("## ") else last[:140]
            return out

    def view(self) -> dict:
        r = self.refresh_status()
        if time.time() - self.key["at"] > 900 and self.key["status"] != "checking":
            self.key["at"] = time.time()
            threading.Thread(target=self.check_key, daemon=True).start()
        job = self.job_view()
        return {"pages": [{"key": p["key"], "title": p["title"],
                           "url": f"http://127.0.0.1:{LIVE_PORT}/" if p["key"] == "live" else f"/page/{p['key']}",
                           "v": int(p["file"].stat().st_mtime) if p["file"] else 0} for p in pages(self.label)],
                "live": port_open(LIVE_PORT), "key": self.key["status"], "job": job, "last_job": self.last_job,
                "busy_elsewhere": not job and self.other_refresh(),
                "last_daily": r.get("last_daily"), "last_weekly": r.get("last_weekly"),
                "crawl_every": crawl_every(), "crawl_minutes": round(self.expected()[0]), "crawl_timed": bool(self.crawl_times()),
                "power_bi": PBIX.exists(), "overlay": not OVERLAY_OFF.exists()}


def add_shortcut() -> str:
    """A League Lab icon on the desktop. Paths go through the environment, so no quoting can break them."""
    if os.name != "nt":
        return "Shortcuts are for Windows only."
    exe = Path(sys.executable).with_name("pythonw.exe")
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) "
              "'League Lab.lnk'));$s.TargetPath=$env:LL_EXE;$s.Arguments='-m lol_roles.app';$s.WorkingDirectory=$env:LL_ROOT;"
              "$s.IconLocation=$env:LL_ICO;$s.Save()")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, creationflags=HIDE,
                       env={**os.environ, "LL_EXE": str(exe), "LL_ROOT": str(ROOT), "LL_ICO": str(HERE / "league_lab.ico")})
    return "" if r.returncode == 0 else "Windows wouldn't create the shortcut."


def open_power_bi() -> str:
    if os.name != "nt" or not PBIX.exists():
        return f"{PBIX.name} isn't in the project folder."
    try:
        os.startfile(PBIX)
    except OSError:
        return "Windows couldn't open the report. Is Power BI Desktop installed?"
    return ""


def open_window() -> None:
    """Edge or Chrome in app mode (its own window, no address bar), else the default browser."""
    url = f"http://127.0.0.1:{PORT}/"
    for base in (os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")):
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            exe = Path(base or "", rel)
            if base and exe.exists():
                subprocess.Popen([str(exe), f"--app={url}", "--window-size=1500,950"])
                return
    webbrowser.open(url)


def make_handler(lab: Lab):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, body: bytes, ctype: str = "application/json", code: int = 200) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def allowed(self) -> bool:
            """Only this app's own address: stops other websites reaching it through a borrowed host name."""
            if self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
                return True
            self.reply(b"{}", code=403)
            return False

        def do_GET(self):
            if not self.allowed():
                return
            path = self.path.split("?")[0]
            if path == "/":
                self.reply((HERE / "app_template.html").read_bytes(), "text/html; charset=utf-8")
            elif path == "/icon.ico":
                self.reply((HERE / "league_lab.ico").read_bytes(), "image/x-icon")
            elif path == "/api/ping":
                self.reply(json.dumps({"app": APP_ID}).encode())
            elif path == "/api/status":
                lab.seen = time.time()
                self.reply(json.dumps(lab.view()).encode())
            elif path == "/page/model_odds.json" and (GOLD / "model_odds.json").exists():   # role-odds.html loads it
                self.reply((GOLD / "model_odds.json").read_bytes())
            elif path.startswith("/page/"):
                f = next((p["file"] for p in pages(lab.label) if p["key"] == path[6:]), None)
                self.reply(f.read_bytes(), "text/html; charset=utf-8") if f else self.reply(b"{}", code=404)
            else:
                self.reply(b"{}", code=404)

        def do_POST(self):
            # the custom header makes browsers ask first, and this server never says yes to other sites
            if not self.allowed():
                return
            if self.headers.get("X-League-Lab") != "1":
                self.reply(b"{}", code=403)
                return
            try:
                req = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 4096)) or b"{}")
            except ValueError:
                req = {}
            err = ""
            if self.path == "/api/run" and req.get("mode") in ("daily", "weekly"):
                err = lab.start_job(req["mode"])
            elif self.path == "/api/stop":
                lab.stop_job()
            elif self.path == "/api/key":
                err = lab.save_key(str(req.get("key", "")))
            elif self.path == "/api/live":
                lab.start_live()
            elif self.path == "/api/overlay":
                err = lab.toggle_overlay()
            elif self.path == "/api/powerbi":
                err = open_power_bi()
            elif self.path == "/api/shortcut":
                err = add_shortcut()
            else:
                self.reply(b"{}", code=404)
                return
            self.reply(json.dumps({"error": err}).encode())

        def log_message(self, *args):
            pass

    return Handler


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"   # on Windows it would let two copies share the port
    daemon_threads = True


def already_running() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/ping", timeout=2) as r:
            return json.load(r).get("app") == APP_ID
    except (OSError, ValueError):
        return False


def watch(lab: Lab, srv: Server) -> None:
    last = time.time()
    while True:
        time.sleep(20)
        now = time.time()
        if now - last > 120:      # the computer slept: give the window time to check in again
            lab.seen = now
        last = now
        if lab.job_view() is None and now - lab.seen > IDLE_EXIT:
            srv.shutdown()
            return


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="me")
    ap.add_argument("--no-window", action="store_true")
    a = ap.parse_args()
    if already_running():
        if not a.no_window:
            open_window()
        return
    lab = Lab(a.label)
    srv = Server(("127.0.0.1", PORT), make_handler(lab))
    lab.start_live()
    lab.start_overlay()
    threading.Thread(target=lab.check_key, daemon=True).start()
    threading.Thread(target=watch, args=(lab, srv), daemon=True).start()
    if not a.no_window:
        open_window()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for proc in (lab.live, lab.overlay):
            if proc and proc.poll() is None:
                proc.terminate()


def start() -> None:
    """Started without a terminal there is nowhere to print, so problems go to a log and a message box."""
    LOGS.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:
        sys.stdout = sys.stderr = (LOGS / "app.log").open("w", encoding="utf-8", buffering=1)
    try:
        main()
    except Exception:
        traceback.print_exc()
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, "League Lab couldn't start. Details are in data\\logs\\app.log.", "League Lab", 0x10)
        raise


if __name__ == "__main__":
    start()
