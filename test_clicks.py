"""Check the 1.3 click and setup-check changes. Offline: no real mouse move,
click or screenshot - the cursor, the input queue and the screen are fakes.

    python test_clicks.py

- click() tries the move once more when the cursor gets bumped on the way,
  and moves one pixel over and back right before pressing
- setup_notes() spots a weapon setup that would miss: a plain spot, a
  look-alike tile, a loadout slot that isn't above the grid
"""
import os
import sys
import tempfile

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_clicks_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
import tests_guard                                           # noqa: E402
tests_guard.start()                     # never let a test window keep the keyboard
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fkeys as keyboard                                              # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None                   # never arm a key
keyboard.remove_hotkey = lambda *a, **k: None
import numpy as np                                           # noqa: E402
import glassmacro as G                                       # noqa: E402

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


# ---- clicks ----------------------------------------------------------------------
events = []
G._send = lambda inp: events.append(("button", inp.u.mi.dwFlags))
G._move_rel = lambda dx, dy: events.append(("move", dx, dy))
G.time.sleep = lambda s: None
tries = []


def moves(results):
    tries.clear()
    it = iter(results)

    def fake(x, y, tries_=60):
        tries.append((x, y))
        return next(it)
    G.move_to = fake


moves([True])
events.clear()
check(G.click(100, 200) is True and tries == [(100, 200)],
      "a click that arrives first time moves once")
check(events == [("move", 1, 0), ("move", -1, 0),
                 ("button", G.MOUSEEVENTF_LEFTDOWN),
                 ("button", G.MOUSEEVENTF_LEFTUP)],
      "...then one pixel over and back, THEN the press")
moves([False, True])
events.clear()
check(G.click(5, 6) is True and tries == [(5, 6), (5, 6)]
      and events[-1] == ("button", G.MOUSEEVENTF_LEFTUP),
      "bumped on the way: it tries the move again and still clicks")
moves([False, False])
events.clear()
check(G.click(5, 6) is False and len(tries) == 2 and events == [],
      "never arrives: gives up after two goes and presses nothing")

# ---- setup checks -------------------------------------------------------------------
# a fake weapon picker: a flat background, a row of loadout slots on top and
# a 5x3 grid of tiles, each its own random pattern
rng = np.random.default_rng(3)
shot = np.full((1080, 1920), 40, np.uint8)
TILE, PITCH, LEFT, TOP = 120, 158, 640, 480
tiles = {}
for r in range(3):
    for c in range(5):
        cx, cy = LEFT + c * PITCH, TOP + r * PITCH
        t = rng.integers(0, 255, (TILE, TILE), dtype=np.uint8)
        shot[cy - TILE // 2:cy + TILE // 2, cx - TILE // 2:cx + TILE // 2] = t
        tiles[(r, c)] = (cx, cy)
for c in range(4):                      # the loadout slots, above the grid
    cx, cy = 800 + c * 106, 334
    shot[cy - 45:cy + 45, cx - 45:cx + 45] = rng.integers(0, 255, (90, 90),
                                                          dtype=np.uint8)
RANDOM, LAUNCHER, SLOT = tiles[(0, 0)], tiles[(0, 4)], (800, 334)

check(G.setup_notes(shot, [RANDOM, LAUNCHER, SLOT], 0.82) == [],
      "a good setup: no notes")
n = G.setup_notes(shot, [(300, 800), LAUNCHER, SLOT], 0.82)
check(len(n) == 1 and "Random spot is mostly plain" in n[0][0]
      and n[0][1].startswith("The Random spot looks empty"),
      "Random hovered on the background: 'mostly plain'")
n = G.setup_notes(shot, [RANDOM, (1500, 900), SLOT], 0.82)
check(len(n) == 1 and "Grenade Launcher spot is mostly plain" in n[0][0],
      "the launcher hovered on the background: 'mostly plain'")
n = G.setup_notes(shot, [RANDOM, LAUNCHER, (900, 700)], 0.82)
check(len(n) == 1 and "ABOVE the weapon grid" in n[0][0],
      "the loadout slot picked below the grid: says so")

twin = shot.copy()                      # the launcher's tile twice in the grid
lx, ly = LAUNCHER
mx, my = tiles[(1, 2)]
twin[my - TILE // 2:my + TILE // 2, mx - TILE // 2:mx + TILE // 2] = \
    twin[ly - TILE // 2:ly + TILE // 2, lx - TILE // 2:lx + TILE // 2]
n = G.setup_notes(twin, [RANDOM, LAUNCHER, SLOT], 0.82)
check(len(n) == 1 and "looks like the Grenade Launcher" in n[0][0]
      and "(match 1.00)" in n[0][0],
      "another weapon that looks like the launcher: warns, with the score")

twin = shot.copy()                      # Random twice on screen
rx, ry = RANDOM
twin[100:100 + TILE, 100:100 + TILE] = \
    twin[ry - TILE // 2:ry + TILE // 2, rx - TILE // 2:rx + TILE // 2]
n = G.setup_notes(twin, [RANDOM, LAUNCHER, SLOT], 0.82)
check(any("looks like the Random tile" in x[0] for x in n),
      "something else that looks like Random: warns")
check(all("redo setup" in x[0] and "redo setup" in x[1] for x in n),
      "every note says to redo setup, in the log and the toast")
src = open(G.__file__, encoding="utf-8").read()
check('self.log("NOTE: setup check: " + m)' in src,
      "the worker logs each note as 'NOTE: setup check: ...'")

edge = G.setup_notes(shot, [(5, 5), LAUNCHER, SLOT], 0.82)
check(isinstance(edge, list), "a spot at the very edge of the screen doesn't crash")

feed = [r for r in G.GlassMacro.FEED_RULES if r[0] == "NOTE: setup check:"]
check(len(feed) == 1 and feed[0][1] == "needsetup",
      "the notes show up on Activity under Setup")

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
