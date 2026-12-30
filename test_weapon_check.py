"""1.3.3: right after the click it looks whether it really is the Grenade Launcher.

    python test_weapon_check.py

A pretend Rivals in colour: the picked weapon shows up in the loadout slot, like
in the real menu. The real _pick runs; nothing on this PC is touched.
"""
import os
import sys
import tempfile
import threading
import time

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_weapon_")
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


RANDOM, SPOT, SLOT = (637, 480), (1269, 480), (800, 340)
AT = lambda n: (637 + 158 * (n % 5), 480 + 158 * (n // 5))
rng = np.random.default_rng(11)
COUNT = (16, 11, 11, 11)


def weapon():
    """A made-up weapon: colour and where it is, bigger than half its tile."""
    art = cv2.resize(rng.integers(40, 256, (5, 5, 3)).astype(np.uint8), (112, 112),
                     interpolation=cv2.INTER_CUBIC)
    shape = np.zeros((112, 112), np.uint8)
    for _ in range(4):
        a, b = rng.integers(8, 104, 2), rng.integers(8, 104, 2)
        cv2.line(shape, tuple(map(int, a)), tuple(map(int, b)), 1, 26)
    return art, shape


WEAPONS = {(t, n): weapon() for t in range(4) for n in range(1, COUNT[t])}
BACK = [(30, 200, 230), (200, 60, 110), (90, 90, 90)]            # yellow, purple, grey
SCENE = cv2.resize(rng.integers(10, 70, (9, 16, 3)).astype(np.uint8), (1920, 1080),
                   interpolation=cv2.INTER_CUBIC)


def put(im, w, x, y, k=1.0):
    art, shape = (cv2.resize(p, None, fx=k, fy=k, interpolation=i) for p, i in
                  zip(w, (cv2.INTER_AREA, cv2.INTER_NEAREST)))
    h = art.shape[0]
    x, y = x - h // 2, y - 12 - h // 2
    im[y:y + h, x:x + h][shape > 0] = art[shape > 0]


def menu(tab):
    im = SCENE.copy()
    for n in range(COUNT[tab]):
        x, y = AT(n)
        cv2.rectangle(im, (x - 60, y - 60), (x + 60, y + 60),
                      (0, 0, 0) if n == 0 else BACK[n % 3], -1)
        if n:
            put(im, WEAPONS[tab, n], x, y)
        cv2.putText(im, "Random" if n == 0 else "Weapon", (x - 45, y + 52), 0, .7,
                    (255, 255, 255), 2)
    return im


TABS = [menu(t) for t in range(4)]
GREY = lambda im: cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
cut = lambda im, p: GREY(im)[p[1] - 55:p[1] + 55, p[0] - 55:p[0] + 55].copy()


class Rivals:
    """slip: {press number: tile} - that click lands on another weapon.
    back: does clicking the first slot go back to the weapons tab?"""

    def __init__(self, slip=None, back=True):
        self.x, self.y, self.tab = 960.0, 760.0, 0
        self.slip, self.back = slip or {}, back
        self.slots, self.presses, self.went_back = [None] * 4, 0, 0

    def screen(self):
        time.sleep(0.02)
        if self.tab is None:
            return SCENE.copy()
        im = TABS[self.tab].copy()
        for i, w in enumerate(self.slots):
            x, y = SLOT[0] + 106 * i, SLOT[1]
            cv2.rectangle(im, (x - 40, y - 40), (x + 40, y + 40), (0, 0, 0), -1)
            if w:
                put(im, WEAPONS[w], x, y + 8, 0.8)
            if i == self.tab:
                cv2.rectangle(im, (x - 45, y - 45), (x + 45, y + 45), (255,) * 3, 9)
        x, y = int(self.x), int(self.y)
        im[max(0, y - 9):y + 9, max(0, x - 6):x + 6] = 250
        return im

    def move(self, dx, dy):
        self.x = min(1919.0, max(0.0, self.x + dx))
        self.y = min(1079.0, max(0.0, self.y + dy))

    def press(self):
        self.presses += 1
        if self.tab is None:
            return
        if abs(self.x - SLOT[0]) < 45 and abs(self.y - SLOT[1]) < 45:
            self.went_back += 1
            if self.back:
                self.tab = 0
            return
        for n in range(COUNT[self.tab]):
            x, y = AT(n)
            if abs(self.x - x) < 60 and abs(self.y - y) < 60:
                n = self.slip.get(self.presses, n) or 7            # Random: any
                self.slots[self.tab] = (self.tab, n)
                free = [i for i in range(4) if self.slots[i] is None]
                self.tab = free[0] if free else None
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
G.ui_growth = lambda *a: 1.0
G.focused = lambda: True
G.grab_gray = lambda: GREY(game.screen())
G.grab_bgr = lambda: game.screen()

app = G.GlassMacro()
app.withdraw()
logs = []
app.log = lambda m: logs.append(str(m))
app._ui = lambda fn: fn()
app.tile = cut(TABS[0], RANDOM)


def pick(cal=None, **k):
    global game
    game = Rivals(**k)
    app.cal = {"gl_offset": [SPOT[0] - RANDOM[0], 0], "tab_offset": [163, -140],
               "randoms": 3, "nudge3": 0, "_gl_tile": cut(TABS[0], SPOT),
               "anchor_offset": [55, 55], **(cal or {})}
    app.running, app._recheck_pick = True, False
    logs.clear()
    t = time.perf_counter()
    ok = app._pick(RANDOM)
    return ok, time.perf_counter() - t


said = lambda m: any(m in x for x in logs)
GL, FULL = (0, 4), lambda: all(game.slots) and game.tab is None
RIGHT, WRONG = "checked: it's the Grenade Launcher", "that picked another weapon"

ok, took = pick()
check(ok and game.slots[0] == GL and FULL() and said(RIGHT) and not said(WRONG)
      and game.presses == 4 and not app._recheck_pick,
      f"a normal pick: checked, 4 clicks, {took:.2f} s")
for n in (3, 5, 9, 14):
    ok, took = pick(slip={1: n})
    check(ok and game.slots[0] == GL and FULL() and said(WRONG) and said(RIGHT)
          and game.went_back == 1 and not app._recheck_pick,
          f"the click takes weapon {n}: goes back, picks the launcher ({took:.2f} s)")
ok, took = pick(slip={1: 3}, back=False)
check(ok and FULL() and game.went_back == 1 and app._recheck_pick,
      "it can't go back: the loadout still gets picked, the next picker is read first")
ok, took = pick(slip={1: 3, 3: 9})
check(ok and FULL() and game.went_back == 1 and game.presses == 6 and app._recheck_pick,
      f"wrong twice: no loop ({game.presses} clicks), the next picker is read first")
ok, took = pick(cal={"tab_offset": None})
check(ok and FULL() and not said(RIGHT) and not said(WRONG) and not said("couldn't check"),
      "a setup from before the loadout slot was saved: picks like before")
for n in (1, 2, 3):
    pick(cal={"randoms": n})
    check(said(RIGHT), f"{n} Random after it: checked")
pick(cal={"randoms": 0})
check(game.slots[0] == GL and not said("couldn't check") and not said(RIGHT),
      "no Random after it (the menu may close): not checked")

real, G.picked_weapon = G.picked_weapon, lambda *a, **k: 1 / 0
ok, took = pick(slip={1: 3})
G.picked_weapon = real
check(ok and FULL() and game.went_back == 0 and said("couldn't check"),
      "an error in the check never stops a pick")
real, G.grab_bgr = G.grab_bgr, lambda: 1 / 0
ok, took = pick()
G.grab_bgr = real
check(ok and FULL() and game.slots[0] == GL, "no pictures: picks like before")

# the setup points at the wrong weapon, with the wrong picture: the AI reads the names
G.ai_available = lambda: True
app._ai_recheck = lambda pos, spot: SPOT
ok, took = pick(cal={"gl_offset": [158 * 3, 0], "_gl_tile": cut(TABS[0], AT(3))})
check(ok and game.slots[0] == (0, 3) and not said(WRONG),
      "it checks the click, not the setup: that part is still the AI's job")
ok, took = pick(slip={1: 8})
check(ok and game.slots[0] == GL and FULL(), "with the AI on: goes back and picks the launcher")
app._ai_recheck = lambda pos, spot: 1 / 0
ok, took = pick(slip={1: 8})
check(ok and game.slots[0] == GL and FULL(), "the AI fails while going back: still right")
G.ai_available = lambda: False

# F2 while it goes back
click0 = G.click


def stop_click(*a, **k):
    if a[1] < 400:
        app.running = False
    return click0(*a, **k)


G.click = stop_click
ok, took = pick(slip={1: 3})
G.click = click0
check(not ok and game.presses <= 2, f"F2 while it goes back: stops ({game.presses} clicks)")

app.running = False
print("\nFAILED: %d" % fails if fails else "\nall passed")
sys.stdout.flush()
os._exit(1 if fails else 0)
