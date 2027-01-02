"""Unattended refresh, meant for Windows Task Scheduler (see schedule_refresh.ps1 in the repo root).

    python -m lol_roles.auto_refresh daily     # your games + mastery, then rebuild the pages (a few minutes)
    python -m lol_roles.auto_refresh weekly    # daily, plus a ladder crawl and a refit of the role model (an hour+)
    python -m lol_roles.auto_refresh auto      # what the scheduled task runs: weekly when it's due (7+ days since the
                                               # last one, 3+ early in a season) and it's night (00:00-08:00) or a
                                               # day overdue; otherwise daily

daily   needs the key for:  my_history (newest ranked games), mastery
        always runs:        Data Dragon check, my_comps, player_dash, champ_map, pool_slots, lobby, draft_eval, pool_review
weekly  adds with the key:  collect (ladder crawl), draft_data, build_tables, mixture (--jobs 4)
        the heavy steps are skipped while a League game is running, and run on the next weekly start.

Without a working key the key steps are skipped, the rest still rebuilds from local data, and the status says
so: data/gold/players/<label>/refresh_status.json (live_lobby shows it in its header). Each run's output goes
to data/logs/refresh_<date>_<mode>.log. A failed step is recorded and the run moves on to the next one, so one
problem doesn't leave every page stale.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from .collect import crawl_every
from .my_comps import BRONZE, GOLD
from .patch_update import key_ok, refresh_ddragon

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "data" / "logs"
DASH_ARGS = {"me": ["--title", "Beau's League Lab", "--spotlight", "Senna"]}   # other labels: player_dash's defaults


def riot_ids(label: str, platform: str) -> list[str]:
    files = sorted((BRONZE / "players" / label / platform).glob("*.json"))
    return [r for r in (json.loads(f.read_text(encoding="utf-8")).get("riot_id") for f in files) if r]


def in_game() -> bool:
    """A League match (not just the client) is running: don't load the CPU."""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq League of Legends.exe", "/NH"],
                             capture_output=True, text=True, timeout=20).stdout
        return "League of Legends.exe" in out
    except (OSError, subprocess.SubprocessError):
        return False


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["daily", "weekly", "auto"])
    ap.add_argument("--label", default="me")
    ap.add_argument("--platform", default="na1")
    a = ap.parse_args()

    out = GOLD / "players" / a.label / "refresh_status.json"
    prev = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    if a.mode == "auto":
        last = prev.get("last_weekly")
        days = (time.time() - time.mktime(time.strptime(last, "%Y-%m-%dT%H:%M:%S"))) / 86400 if last else 999
        night = time.localtime().tm_hour < 8
        a.mode = "weekly" if days > crawl_every() and (night or days > crawl_every() + 1) and not in_game() else "daily"

    LOGS.mkdir(parents=True, exist_ok=True)
    lock = LOGS / "refresh.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < 6 * 3600:
        return   # another refresh is still running
    lock.write_text(str(time.time()), encoding="utf-8")
    try:
        run(a, out, prev)
    finally:
        lock.unlink(missing_ok=True)


def run(a, out: Path, prev: dict) -> None:
    log_path = LOGS / f"refresh_{time.strftime('%Y-%m-%d_%H%M')}_{a.mode}.log"
    log = log_path.open("w", encoding="utf-8")
    steps: list[dict] = []

    def note(msg: str) -> None:
        log.write(msg + "\n")
        log.flush()

    def step(name: str, module: str | None, *args: str, needs_key: bool = False, skip: str | None = None) -> None:
        if needs_key and not have_key:
            skip = "key expired or missing"
        if skip:
            steps.append({"step": name, "status": "skipped", "why": skip})
            note(f"\n## {name}: skipped ({skip})")
            return
        note(f"\n## {name}: python -m lol_roles.{module} {' '.join(args)}")
        t0 = time.time()
        r = subprocess.run([sys.executable, "-u", "-m", f"lol_roles.{module}", *args], cwd=ROOT,
                           stdout=log, stderr=subprocess.STDOUT)
        steps.append({"step": name, "status": "ok" if r.returncode == 0 else "failed",
                      "seconds": round(time.time() - t0)})

    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    try:
        patch = refresh_ddragon()
        note(f"Data Dragon {patch}")
    except Exception as e:  # offline: keep going with what's cached
        note(f"Data Dragon check failed: {e}")
    try:
        have_key = key_ok()
    except Exception:
        have_key = False
    note(f"Riot key: {'ok' if have_key else 'expired or missing'}")

    if a.mode == "weekly":
        busy = "a League game was running" if in_game() else None
        step("ladder crawl", "collect", needs_key=True, skip=busy)
        step("draft table", "draft_data", skip=busy)
        step("draft win odds", "win_odds", skip=busy)
        step("role tables", "build_tables", skip=busy)
        step("role model refit", "mixture", "--min-games", "5", "--boot", "200", "--jobs", "4", skip=busy)
        step("Power BI ladder tables", "export_pbi", skip=busy)
    ids = riot_ids(a.label, a.platform)
    if ids:
        step("your games", "my_history", "--label", a.label, "--platform", a.platform, "--riot-id", *ids,
             needs_key=True)
    else:
        step("your games", None, skip=f"no accounts stored for {a.label}: run my_history --label {a.label} once")
    step("champion mastery", "mastery", "--label", a.label, "--platform", a.platform, needs_key=True)
    step("your win-rate tables", "my_comps", "--label", a.label, "--platform", a.platform)
    step("league dashboard", "player_dash", "--label", a.label, *DASH_ARGS.get(a.label, []))
    mine = sorted((BRONZE / "players" / a.label / a.platform).glob("*.json"))
    if a.label == "me" and len(mine) == 1:   # LoL_dash_v1.pbix reads the unlabelled tables, for one account
        step("Power BI games", "my_comps", "--history", str(mine[0]))
    step("champion map", "champ_map", "--label", a.label)
    step("pool slots", "pool_slots", "--label", a.label)
    step("lobby rubric", "lobby", "--label", a.label)
    step("draft tracking", "draft_eval", "--label", a.label)
    step("pool review", "pool_review", "--label", a.label)

    status = {"mode": a.mode, "started": started, "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
              "key": "ok" if have_key else "expired", "ok": all(s["status"] != "failed" for s in steps),
              "steps": steps, "log": str(log_path)}
    status["last_daily"] = status["finished"]
    # a crawl that was skipped or failed is still due
    if any(s["step"] == "ladder crawl" and s["status"] == "ok" for s in steps):
        status["last_weekly"] = status["finished"]
    for k in ("last_daily", "last_weekly"):
        status.setdefault(k, prev.get(k))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(status, indent=1), encoding="utf-8")
    note("\n" + json.dumps(status, indent=1))
    log.close()


if __name__ == "__main__":
    main()
