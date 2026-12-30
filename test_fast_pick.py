"""1.3.3: the weapon pick watches the menu - run against a pretend Rivals.

    python test_fast_pick.py [pictures.npz]

The real _pick, click and move_to run; only the screen, the cursor and the
mouse buttons are pretend, so nothing on this PC is touched. The pretend menu
shows the next tab a moment after a click (like a real recording: 1-3 frames),
or late, or it loses a click. Pictures: drawn here, or real ones from a file.
"""
import os
import sys
import tempfile
import threading
import time

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_fast_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                       # never post to Discord
import tests_guard                                           # noqa: E402
tests_guard.start()                     # never let a test window keep the keyboard
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fkeys as keyboard                                     # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None                   # never arm a real hotkey
keyboard.remove_hotkey = lambda *a, **k: None
import cv2                                                   # noqa: E402
import numpy as np                                           # noqa: E402
import glassmacro as G                                       # noqa: E402
G.latest_release = lambda *a, **k: None                      # no network
G.release_info = lambda *a, **k: None
G.ask_to_update = lambda *a, **k: None
G.ai_available = lambda: False
G.GlassMacro._update_worker = lambda self: None
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what, flush=True)


RANDOM, SPOT = (637, 480), (1272, 480)


def drawn():
    """Four tabs and the game behind them, as grey 1920x1080 pictures."""
    rng = np.random.default_rng(7)
    out = []
    for tab, tiles in enumerate((16, 11, 11, 11)):
        im = np.full((1080, 1920), 14, np.uint8)
        for n in range(tiles):
            cx, cy = 637 + 158 * (n % 5), 480 + 157 * (n // 5)
            cv2.rectangle(im, (cx - 60, cy - 60), (cx + 60, cy + 60), 45, -1)
            if n == 0:                       # Random: the same on every tab
                cv2.line(im, (cx - 25, cy - 20), (cx + 25, cy + 12), 95, 7)
                cv2.line(im, (cx - 25, cy + 12), (cx + 25, cy - 20), 95, 7)
                cv2.putText(im, "Random", (cx - 40, cy + 50), 0, .7, 235, 2)
            else:
                art = rng.integers(60, 250, (6, 6)).astype(np.uint8)
                im[cy - 48:cy + 48, cx - 48:cx + 48] = cv2.resize(
                    art, (96, 96), interpolation=cv2.INTER_CUBIC)
        out.append(im)
    game = cv2.GaussianBlur(rng.integers(20, 120, (1080, 1920)).astype(np.uint8),
                            (0, 0), 25)
    return out + [game]


PICS = list(np.load(sys.argv[1])["pics"]) if len(sys.argv) > 1 else drawn()
tile = PICS[0][RANDOM[1] - 55:RANDOM[1] + 55, RANDOM[0] - 55:RANDOM[0] + 55].copy()
gl = PICS[0][SPOT[1] - 55:SPOT[1] + 55, SPOT[0] - 55:SPOT[0] + 55].copy()


class Rivals:
    """The pretend game. lag: from a click to the next tab on screen. lose:
    clicks (1st = 1) it never notices. deaf: clicks this soon after a new tab
    are ignored. gain: what Windows does to a mouse step."""

    def __init__(self, lag=0.04, lose=(), deaf=0.0, gain=lambda d: d, tab=0,
                 look=0.025):
        self.lag, self.lose, self.deaf = lag, set(lose), deaf
        self.gain, self.look = gain, look
        self.x, self.y = 960.0, 760.0
        self.tab, self.changed = tab, 0.0
        self.old, self.shown = tab, 0.0
        self.presses, self.got, self.steps = [], [], 0

    def screen(self):
        time.sleep(self.look)                # what a real screenshot takes
        im = PICS[self.tab if time.perf_counter() >= self.shown else self.old]
        im = im.copy()
        x, y = int(self.x), int(self.y)
        im[max(0, y - 9):y + 9, max(0, x - 6):x + 6] = 250     # the cursor
        return im

    def move(self, dx, dy):
        self.steps += 1
        d = max(abs(dx), abs(dy))
        g = self.gain(d) / d if d else 1.0
        self.x = min(1919.0, max(0.0, self.x + dx * g))
        self.y = min(1079.0, max(0.0, self.y + dy * g))

    def press(self):
        now = time.perf_counter()
        self.presses.append(now)
        if len(self.presses) in self.lose or self.tab > 3:
            return
        if self.got and now - self.changed < self.deaf:
            return
        for n in range(16):
            cx, cy = 637 + 158 * (n % 5), 480 + 157 * (n // 5)
            if abs(self.x - cx) < 60 and abs(self.y - cy) < 60:
                self.got.append((self.tab, n))
                self.old, self.tab = self.tab, self.tab + 1
                self.changed, self.shown = now, now + self.lag
                return


game = None


def cursor(ref):
    ref._obj.x, ref._obj.y = int(round(game.x)), int(round(game.y))
    return 1


def send(inp):
    if inp.u.mi.dwFlags == G.MOUSEEVENTF_LEFTDOWN:
        game.press()


G._user32.GetCursorPos = cursor
G._move_rel = lambda dx, dy: game.move(dx, dy)
G._send = send
G.screen_scale = lambda: 1.0
G.focused = lambda: True
G.grab_gray = lambda: game.screen()
G.grab_bgr = lambda: cv2.cvtColor(game.screen(), cv2.COLOR_GRAY2BGR)

app = G.GlassMacro()
app.withdraw()
logs = []
app.log = lambda m: logs.append(str(m))
app._ui = lambda fn: fn()
app.tile = tile
app.running = True


def pick(**k):
    global game
    game = Rivals(**k)
    app.cal = {"gl_offset": [SPOT[0] - RANDOM[0], 0], "tab_offset": [158, -146],
               "randoms": 3, "nudge3": 20, "_gl_tile": gl,
               "anchor_offset": [55, 55]}
    app.running = True
    logs.clear()
    t = time.perf_counter()
    ok = app._pick(RANDOM)
    return ok, time.perf_counter() - t


WANT = [(0, 4), (1, 0), (2, 0), (3, 0)]     # the launcher, then Random x3
again = "that click did nothing - once more"

best = []
for _ in range(3):
    ok, took = pick()
    best.append(took)
    if not (ok and game.got == WANT and len(game.presses) == 4):
        check(False, f"a normal pick: launcher + Random x3 ({game.got}, {logs})")
took = sorted(best)[1]
check(took < 2.3, f"a normal pick takes {took:.2f} s (1.3.2: about 3.7) and is right 3 times")
check(game.changed - game.presses[0] < 1.4 and again not in "".join(logs),
      f"launcher to the last Random in {game.changed - game.presses[0]:.2f} s, no extra clicks")

ok, took = pick(lag=0.35, look=0.07)
check(ok and game.got == WANT and len(game.presses) == 4,
      f"a slow PC (0.35 s per tab, slow screenshots): right, just slower ({took:.2f} s)")
ok, took = pick(lag=0.15)
check(ok and game.got == WANT and len(game.presses) == 4,
      f"tabs 0.15 s late: right ({took:.2f} s)")
for n, name in ((1, "launcher"), (2, "1st Random"), (3, "2nd Random"), (4, "last Random")):
    ok, took = pick(lose=(n,))
    check(ok and game.got == WANT and len(game.presses) == 5
          and sum(again in m for m in logs) == 1,
          f"the game misses the {name} click: clicked again, right ({took:.2f} s)")
ok, took = pick(deaf=0.40)
check(ok and game.got == WANT,
      f"a game that ignores clicks for 0.4 s after each tab: still right "
      f"({len(game.presses)} clicks, {took:.2f} s)")
ok, took = pick(lose=range(1, 20))
check(took < 8 and len(game.presses) <= 8 and not game.got,
      f"a frozen game: gives up after {len(game.presses)} clicks ({took:.1f} s), never loops")

# the mouse: the same spot whatever Windows does to the steps
for name, gain in (("plain mouse", lambda d: d),
                   ("enhance pointer precision", lambda d: d * min(3.2, 0.5 + d / 25)),
                   ("slow mouse", lambda d: d * 0.35),
                   ("fast mouse", lambda d: d * 2.5)):
    game = Rivals(gain=gain)
    game.x, game.y = 637.0, 480.0
    ok = G.move_to(1272, 480, fast=True)
    fast, off = game.steps, max(abs(game.x - 1272), abs(game.y - 480))
    game = Rivals(gain=gain)
    game.x, game.y = 637.0, 480.0
    G.move_to(1272, 480)
    check(ok and off <= 3 and fast <= game.steps,
          f"{name}: lands within {off:.1f} px in {fast} steps (before: {game.steps})")

# F2 in the middle of a pick
game = None
threading.Timer(0.75, lambda: setattr(app, "running", False)).start()
ok, took = pick()
n = len(game.presses)
check(n < 4 and took < 1.6, f"F2 in the middle: stops after {n} click(s), {took:.2f} s")

# a screen that can't be read: the waits from before 1.3.3
real, G.menu_look = G.menu_look, lambda pos: None
ok, took = pick()
G.menu_look = real
check(ok and game.got == WANT and took > 2.5,
      f"no pictures to compare: waits like before, right ({took:.2f} s)")

# the pick's picture is written on the side
real, G.write_png = G.write_png, lambda p, im: time.sleep(1.5) or True
ok, took = pick()
G.write_png = real
check(ok and took < 2.5, f"a slow disk doesn't slow the pick down ({took:.2f} s)")

app.running = False
print("\nFAILED: %d" % fails if fails else "\nall passed")
sys.stdout.flush()
os._exit(1 if fails else 0)
