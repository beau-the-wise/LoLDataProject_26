"""Champ select overlay: a slim always-on-top panel beside the League client, fed by live_lobby.

    python -m lol_roles.overlay                     # needs live_lobby (League Lab starts both for you)
    python -m lol_roles.overlay --demo --port 8834  # next to `live_lobby --demo --port 8834`, no client needed

In a role-queue lobby it shows the odds of each role and the best queues for you. In champ select: both teams' types, the
draft's win chance, your options with the odds next to each, and the few things worth changing. It hides during the
game, when the client is minimised and when another window is in front.

It is an ordinary window that only reads live_lobby's local page: nothing is injected into the client or the game, it
clicks nothing for you, and it shows no player names.

Drag the top bar, or Shift-drag or Ctrl-drag anywhere on it, to move it (it remembers where, relative to the client). "-" folds it, "All / Pool" switches the list.
League Lab's "Overlay" button turns it off and on.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.request
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "data" / "overlay.json"     # {dx, dy, folded, pool}: written here
OFF = ROOT / "data" / "overlay.off"           # exists = turned off (League Lab's button)
WIDTH = 250                                   # at 100% Windows scaling
GIVE_UP = 600                                 # seconds without live_lobby before the overlay closes itself
BG, PANEL, LINE, TEXT, MUTE, GOLD = "#0a0e13", "#151c25", "#263240", "#eef1f4", "#9aa6b2", "#c8aa6e"
GOOD, BAD = "#5fd39a", "#ff8a80"
ROLE = {"TOP": "Top", "JUNGLE": "Jungle", "MIDDLE": "Mid", "BOTTOM": "Bot", "UTILITY": "Support", "FILL": "Fill"}
SHORT_TYPE = {"Protect the carry": "Protect carry"}


# ---------------------------------------------------------------- what to show (no window needed: see the tests)
def reason(x: dict) -> str:
    """The most telling note on a pick: matchups, record and team fit before tier and blind safety."""
    plain = ("tier", "blind", "your pool", "mastery")
    best = [w for w in x.get("why", []) if not any(p in w for p in plain)]
    text = best[0] if best else next((w for w in x.get("why", []) if "blind" in w), x.get("slot_label") or x["tier"] + " tier")
    return text.split(" (")[0]


def options(d: dict, pool_only: bool, n: int = 5) -> list[dict]:
    """Your best picks in the tool's order, plus the champion you are hovering when it isn't among them."""
    rows = (d["pool"] if pool_only and d["pool"] else d["picks"])[:n]
    h = d.get("hover")
    if h and h["champion"] not in [x["champion"] for x in rows]:
        rows = rows[:n - 1] + [h]
    return rows


def team_line(t: dict) -> str:
    return f"{t['ap']} AP · {t['ad']} AD · {t['front']} front" if t["n"] else "no picks yet"


def type_name(t: dict) -> str:
    return SHORT_TYPE.get(t["type"], t["type"]) if t["type"] else "Too early"


def queue_name(r: dict) -> str:
    return "Fill" if r["first"] == "FILL" else f"{ROLE.get(r['first'], '?')} / {ROLE.get(r['second'], '?')}"


# ---------------------------------------------------------------- Windows
class Win:
    """The few Windows calls needed: find the client, place the panel, never take focus."""

    def __init__(self):
        u = self.u = ctypes.WinDLL("user32", use_last_error=True)
        u.FindWindowW.restype = u.GetForegroundWindow.restype = u.GetAncestor.restype = u.MonitorFromWindow.restype = wintypes.HANDLE
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.IsIconic.argtypes = u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindowLongPtrW.argtypes, u.GetWindowLongPtrW.restype = [wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]

    def client(self):
        """(handle, rect) of the League client (not the game: that window has another class), or None."""
        h = self.u.FindWindowW("RCLIENT", "League of Legends")
        if not h or self.u.IsIconic(h) or not self.u.IsWindowVisible(h):
            return None
        r = wintypes.RECT()
        self.u.GetWindowRect(h, ctypes.byref(r))
        return (h, (r.left, r.top, r.right, r.bottom)) if r.right - r.left > 400 else None

    def corner(self, h) -> tuple[int, int]:
        """Where the panel really is: Tk's own idea goes stale because it is shown and hidden without Tk."""
        r = wintypes.RECT()
        self.u.GetWindowRect(h, ctypes.byref(r))
        return r.left, r.top

    def work_area(self, h) -> tuple[int, int, int, int]:
        """The client's monitor without the taskbar."""
        buf = (wintypes.DWORD * 10)(40)      # MONITORINFO: size, monitor rect, work rect, flags
        self.u.GetMonitorInfoW(self.u.MonitorFromWindow(h, 2), ctypes.byref(buf))
        return tuple(ctypes.c_long(x).value for x in buf[5:9])

    def never_focus(self, h) -> None:
        # WS_EX_NOACTIVATE: clicks don't take focus from the client. WS_EX_TOOLWINDOW: no taskbar button
        self.u.SetWindowLongPtrW(h, -20, self.u.GetWindowLongPtrW(h, -20) | 0x08000000 | 0x80)

    def show(self, h) -> None:
        """Visible and on top without activating it (Tk's own deiconify takes focus from the client)."""
        self.u.ShowWindow(h, 4)                                     # SW_SHOWNOACTIVATE
        self.u.SetWindowPos(h, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)    # topmost; keep size, place and focus

    def hide(self, h) -> None:
        self.u.ShowWindow(h, 0)


def dock(client: tuple, area: tuple, w: int, h: int, dx: int = 0, dy: int = 0) -> tuple[int, int]:
    """Top-left corner: right of the client if it fits, else left of it, else over its right edge; then your own
    drag offset, kept on the client's monitor."""
    left, top, right, _ = client
    x = right + 4 if right + 4 + w <= area[2] else left - 4 - w if left - 4 - w >= area[0] else right - w
    return (max(area[0], min(x + dx, area[2] - w)), max(area[1], min(top + dy, area[3] - h)))


# ---------------------------------------------------------------- the panel
class Overlay:
    def __init__(self, port: int, demo: bool):
        self.port, self.demo, self.win = port, demo, Win()
        self.cfg = {"dx": 0, "dy": 0, "folded": False, "pool": False}
        try:
            self.cfg.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        self.root = r = tk.Tk()
        r.withdraw()
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.attributes("-alpha", 0.96)
        r.title("League Lab overlay")
        self.k = r.winfo_fpixels("1i") / 96
        self.w = self.px(WIDTH)
        self.c = tk.Canvas(r, width=self.w, height=10, bg=BG, highlightthickness=1, highlightbackground=GOLD)
        self.c.pack()
        font = lambda size, weight="normal": tkfont.Font(family="Segoe UI", size=-self.px(size), weight=weight)
        self.f = {"small": font(11), "text": font(12), "bold": font(13, "bold"), "head": font(14, "bold"), "big": font(28, "bold")}
        self.icons: dict[str, tk.PhotoImage | None] = {}
        self.art = None
        self.h, self.state, self.drawn, self.shown, self.drag = 10, None, None, False, None
        self.news: queue.Queue = queue.Queue()
        self.last_ok = time.time()
        # Tk has to show a window once itself, which takes focus: do it now, off screen, and give the focus back.
        # After that only Win.show and Win.hide are used.
        before = self.win.u.GetForegroundWindow()
        r.geometry("+-32000+-32000")
        r.deiconify()
        r.update()
        self.hwnd = self.win.u.GetAncestor(r.winfo_id(), 2)
        self.win.never_focus(self.hwnd)
        self.win.hide(self.hwnd)
        if before:
            self.win.u.SetForegroundWindow(before)
        self.c.bind("<Button-1>", self.press)
        self.c.bind("<B1-Motion>", self.move)
        self.c.bind("<ButtonRelease-1>", self.release)
        threading.Thread(target=self.poll, daemon=True).start()
        self.tick()

    def px(self, n: float) -> int:
        return round(n * self.k)

    def poll(self) -> None:
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/state", timeout=2) as r:
                    self.news.put(json.load(r))
            except (OSError, ValueError):
                self.news.put(None)
            time.sleep(0.7)

    def save(self) -> None:
        try:
            SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            SETTINGS.write_text(json.dumps(self.cfg), encoding="utf-8")
        except OSError:
            pass      # it just won't remember

    # --- showing and placing
    def tick(self) -> None:
        try:
            while True:
                self.state = self.news.get_nowait()
                if self.state:
                    self.last_ok = time.time()
        except queue.Empty:
            pass
        if time.time() - self.last_ok > GIVE_UP:
            self.root.destroy()
            return
        try:
            self.refresh()
        except Exception as e:      # an odd state must not kill the panel mid-draft
            print(f"overlay: {type(e).__name__}: {e}")
        self.root.after(250, self.tick)

    def refresh(self) -> None:
        s = self.state or {}
        place = None
        if (s.get("draft") or s.get("lobby")) and not OFF.exists():
            if self.demo:
                area = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
                place = ((0, 0, area[2] - self.w - self.px(40), area[3]), area)
            elif found := self.win.client():
                if self.win.u.GetForegroundWindow() in (found[0], self.hwnd) or self.drag:
                    place = (found[1], self.win.work_area(found[0]))
        if not place:
            if self.shown:
                self.win.hide(self.hwnd)
                self.shown = False
            return
        sig = json.dumps([s.get("draft"), s.get("lobby"), self.cfg["folded"], self.cfg["pool"]], sort_keys=True)
        if sig != self.drawn:
            self.draw(s)
            self.drawn = sig
        if not self.drag:
            x, y = self.base = dock(*place, self.w, self.h)
            x, y = dock(*place, self.w, self.h, self.cfg["dx"], self.cfg["dy"])
            self.root.geometry(f"{self.w}x{self.h}+{x}+{y}")
        if not self.shown:
            self.win.show(self.hwnd)
            self.shown = True

    def press(self, e) -> None:
        grab = bool(e.state & 0x5)          # Shift (1) or Ctrl (4) held: move it from anywhere, buttons included
        for name in () if grab else ("fold", "pool"):
            box = self.c.bbox(name)
            if box and box[0] - 6 <= e.x <= box[2] + 6 and box[1] - 4 <= e.y <= box[3] + 4:
                key = "folded" if name == "fold" else "pool"
                self.cfg[key] = not self.cfg[key]
                self.save()
                return
        if grab or e.y <= self.px(30):
            x, y = self.win.corner(self.hwnd)
            self.drag = (e.x_root - x, e.y_root - y)

    def move(self, e) -> None:
        if self.drag:
            self.root.geometry(f"+{e.x_root - self.drag[0]}+{e.y_root - self.drag[1]}")

    def release(self, e) -> None:
        if self.drag:
            self.cfg["dx"] = e.x_root - self.drag[0] - self.base[0]
            self.cfg["dy"] = e.y_root - self.drag[1] - self.base[1]
            self.drag = None
            self.save()

    # --- drawing: each part starts at y and returns where the next one starts
    def text(self, x, y, s, font="text", fill=TEXT, anchor="nw", width=None, tag=None) -> int:
        """One line cut to width. Returns the line's bottom."""
        f = self.f[font]
        if width and f.measure(s) > width:
            while s and f.measure(s + "…") > width:
                s = s[:-1]
            s = s.rstrip() + "…"
        self.c.create_text(x, y, text=s, font=f, fill=fill, anchor=anchor, tags=tag or ())
        return y + f.metrics("linespace")

    def icon(self, name: str) -> tk.PhotoImage | None:
        if name not in self.icons:
            self.icons[name] = None
            try:
                from .pool_art import Art
                self.art = self.art or Art()
                cid = self.art.ids.get(name)
                data = self.art._picture("icon", cid) if cid else None
                if data:
                    img = tk.PhotoImage(data=data)
                    self.icons[name] = img.subsample(max(1, round(img.width() / self.px(30))))
            except Exception as e:
                print(f"overlay icon {name}: {e}")
        return self.icons[name]

    def draw(self, s: dict) -> None:
        self.c.delete("all")
        d, lob = s.get("draft"), s.get("lobby")
        pad, right = self.px(10), self.w - self.px(10)
        title = f"{ROLE.get(d['role'], d['role'])} · {d['slot']}" if d else "Your queue"
        self.c.create_rectangle(0, 0, self.w, self.px(30), fill=PANEL, outline="")
        self.text(pad, self.px(6), title, "head", GOLD)
        self.text(right, self.px(6), "+" if self.cfg["folded"] else "–", "head", MUTE, "ne", tag="fold")
        if d and d.get("time_left") and not d["my_pick"]:
            self.text(right - self.px(22), self.px(6), f"{d['time_left']}s", "head", TEXT, "ne")
        y = self.px(36)
        if not self.cfg["folded"]:
            y = self.draft(d, pad, right, y) if d else self.lobby(lob, pad, right, y)
        elif d and d.get("odds"):
            y = self.text(pad, y, f"Draft {d['odds']['now']:.0%}  ·  vs {type_name(d['theirs'])}", "bold", width=right - pad)
        self.h = y + self.px(8)
        self.c.configure(height=self.h)

    def head(self, pad, y, s, note="") -> int:
        self.text(pad, y, s, "bold")
        if note:
            self.text(pad + self.f["bold"].measure(s) + self.px(6), y + self.px(2), note, "small", MUTE)
        return y + self.px(20)

    def types(self, d, pad, right, y) -> int:
        """Both teams' types side by side."""
        gap = self.px(6)
        half = (right - pad - gap) // 2
        for i, (who, t, col) in enumerate((("YOUR TEAM", d["ours"], GOOD), ("ENEMY", d["theirs"], BAD))):
            x = pad + i * (half + gap)
            self.c.create_rectangle(x, y, x + half, y + self.px(54), fill=PANEL, outline=LINE)
            self.c.create_rectangle(x, y, x + self.px(3), y + self.px(54), fill=col, outline="")
            inner, wide = x + self.px(8), half - self.px(11)
            so_far = "" if t["final"] or not t["type"] else " so far"
            self.text(inner, y + self.px(3), who + so_far, "small", MUTE, width=wide)
            self.text(inner, y + self.px(18), type_name(t), "bold", TEXT if t["type"] else MUTE, width=wide)
            self.text(inner, y + self.px(36), team_line(t), "small", MUTE, width=wide)
        return y + self.px(62)

    def draft(self, d, pad, right, y) -> int:
        odds = d.get("odds")
        if odds:
            p, low = odds["now"], self.text(pad, y, f"{odds['now']:.0%}", "big")
            x = pad + self.f["big"].measure(f"{p:.0%}") + self.px(10)
            self.text(x, y + self.px(6), "draft win chance", "text")
            lo, hi = odds["range90"]
            self.text(x, y + self.px(21), f"most drafts: {lo:.0%}–{hi:.0%}", "small", MUTE)
            y = low + self.px(4)
        y = self.types(d, pad, right, y)
        if d["my_pick"]:
            m = d.get("mine")
            y = self.row(m, pad, right, y) if m else y
        elif d["phase"] == "BAN" and d["bans_suggested"]:
            y = self.head(pad, y, "Ban", "strong in your lane")
            for b in d["bans_suggested"][:3]:
                self.picture(b["champion"], pad, y)
                self.text(pad + self.px(38), y + self.px(1), b["champion"], "bold", width=right - pad - self.px(38))
                hurt = f"costs your pool {b['hurt']:.1f} pts" if b["hurt"] >= 0.1 else f"{b['tier']} tier"
                self.text(pad + self.px(38), y + self.px(17), hurt, "small", MUTE)
                y += self.px(36)
        if not d["my_pick"]:
            pool = self.cfg["pool"] and bool(d["pool"])
            self.text(right, y + self.px(2), "Pool only" if pool else "All champions", "small", GOLD, "ne", tag="pool")
            y = self.head(pad, y, "Your options")
            n = 3 if d["phase"] == "BAN" else 5
            hover = (d.get("hover") or {}).get("champion")
            for x in options(d, pool, n):
                y = self.row(x, pad, right, y, x["champion"] == hover)
        if d.get("tips"):
            y = self.head(pad, y + self.px(2), "How to play it" if d["my_pick"] else "What matters")
            for t in d["tips"][:4 if d["my_pick"] else 3]:
                col = GOLD if t["kind"] == "measured" else MUTE
                self.c.create_rectangle(pad, y + self.px(5), pad + self.px(4), y + self.px(9), fill=col, outline="")
                i = self.c.create_text(pad + self.px(10), y, text=t["text"], font=self.f["text"], fill=TEXT, anchor="nw",
                                       width=right - pad - self.px(10))
                y = self.c.bbox(i)[3] + self.px(3)
        return y

    def picture(self, name, x, y) -> None:
        img = self.icon(name)
        if img:
            self.c.create_image(x, y, image=img, anchor="nw")
        else:
            self.c.create_rectangle(x, y, x + self.px(30), y + self.px(30), fill=LINE, outline="")

    def row(self, x, pad, right, y, hover=False) -> int:
        """Champion, the main reason, and the draft's win chance with it (and the change vs a usual pick)."""
        if hover:
            self.c.create_rectangle(pad - self.px(4), y - self.px(2), right + self.px(4), y + self.px(32), fill=PANEL, outline=GOLD)
        self.picture(x["champion"], pad, y)
        left, room = pad + self.px(38), right - pad - self.px(38)
        if "odds" in x:
            gain = x["odds_gain"] * 100
            self.text(right, y, f"{x['odds'] * 100:.1f}%", "bold", TEXT, "ne")
            self.text(right, y + self.px(17), f"{gain:+.1f}", "small", GOOD if gain >= 0.3 else BAD if gain <= -0.3 else MUTE, "ne")
            room -= self.px(48)
        self.text(left, y, x["champion"], "bold", GOLD if x["pool"] else TEXT, width=room)
        self.text(left, y + self.px(17), reason(x), "small", MUTE, width=room)
        return y + self.px(36)

    def lobby(self, L, pad, right, y) -> int:
        """Role odds for the queue you picked, then the queues that suit you best."""
        fill = "FILL" in (L["first"], L["second"])
        y = self.head(pad, y, queue_name(L), "" if fill else "chance of each role")
        if fill:
            y = self.text(pad, y, "No reliable odds for Fill", "small", MUTE)
        for r in [] if fill else L["odds"]:
            main = r["slot"] != "other"
            self.text(pad, y, r["role"], "text", TEXT if main else MUTE)
            x0, x1 = pad + self.px(58), right - self.px(42)
            self.c.create_rectangle(x0, y + self.px(5), x1, y + self.px(12), fill=PANEL, outline="")
            self.c.create_rectangle(x0, y + self.px(5), x0 + (x1 - x0) * r["est"], y + self.px(12), fill=GOLD if main else MUTE, outline="")
            self.text(right, y, f"{r['est']:.0%}", "bold", TEXT if main else MUTE, "ne")
            y += self.px(19)
        plan = L.get("plan")
        if plan:
            y = self.head(pad, y + self.px(6), "Best queues for you", "win rate")
            for r in plan["modes"]["next"]["rows"][:3]:
                self.text(pad, y, f"{r['rank']}. {queue_name(r)}" + (" (yours)" if r["current"] else ""), "text",
                          GOLD if r["current"] else TEXT)
                self.text(right, y, f"{r['ev'] * 100:.1f}%", "bold", TEXT, "ne")
                y += self.px(19)
        g = L.get("game_plan")
        if g and g.get("order"):
            y = self.head(pad, y + self.px(6), f"{ROLE.get(g['role'], g['role'])} pool", "in starting order")
            for o in g["order"][:3]:
                self.picture(o["champion"], pad, y)
                self.text(pad + self.px(38), y, o["champion"], "bold", GOLD, width=right - pad - self.px(38))
                self.text(pad + self.px(38), y + self.px(17), " · ".join(o["why"]), "small", MUTE, width=right - pad - self.px(38))
                y += self.px(36)
        return y


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8833, help="live_lobby's port")
    ap.add_argument("--demo", action="store_true", help="show it without a League client (pair with live_lobby --demo)")
    a = ap.parse_args()
    if os.name != "nt":
        raise SystemExit("The overlay is for Windows only.")
    ctypes.windll.kernel32.CreateMutexW(None, False, f"LeagueLabOverlay{a.port}")
    if ctypes.windll.kernel32.GetLastError() == 183:      # already running
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)    # sharp text, and real pixels for the client's position
    except OSError:
        pass
    Overlay(a.port, a.demo).root.mainloop()


if __name__ == "__main__":
    main()
