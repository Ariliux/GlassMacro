"""Check the 1.2.2 fixes from GitHub issue #3 - offline, nothing is clicked.

    python test_pick_setup.py

1. Picking: when the launcher isn't in its spot, the macro switches to the
   weapons tab BEFORE hunting the grid. Hunting first let a look-alike on
   another tab (Subspace Tripmine, banned in FFA) pass for the launcher.
2. Setup: a held F8 (Windows repeats it ~30x a second) or a second press on a
   tile that is already saved is asked for again, never saved.

Sandboxed: LOCALAPPDATA points at a temp folder before import; clicks, the
screen, the cursor and the keyboard are all faked.
"""
import os
import sys
import tempfile
import types

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_pick_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
import tests_guard                                           # noqa: E402
tests_guard.start()                     # never let a test window keep the keyboard
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import keyboard                                              # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None                   # never arm a real hotkey
keyboard.remove_hotkey = lambda *a, **k: None
import numpy as np                                           # noqa: E402
import glassmacro as G                                       # noqa: E402
G.latest_release = lambda *a, **k: None   # tests never touch the network
G.release_info = lambda *a, **k: None
G.ask_to_update = lambda *a, **k: None
G.WarningPopup = type("P", (), {"last": 0.0, "open": False,
                                "show": lambda *a, **k: "ok"})
assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


app = G.GlassMacro()
app.withdraw()
app._ui = lambda fn: fn()                 # everything runs right here, in order
logs = []
real_log = app.log
app.log = lambda m: logs.append(str(m)) or real_log(m)
app._snap = lambda *a, **k: None          # no screenshots
G.focused = lambda: True
G.SETTLE = 0.0

# ---- 1. picking ---------------------------------------------------------------
RANDOM = (637, 480)
SPOT = (1268, 486)                         # where setup saw the launcher
TAB = (RANDOM[0] + 158, RANDOM[1] - 146)   # the primary loadout slot
TRIPMINE = (1150, 700)                     # a look-alike on the UTILITY tab
MOVED = (1399, 702)                        # the launcher after a roster change
world = {}
calls = []


timing = []                                # (spot, settle, move_settle) per click


def fake_click(x, y, settle=0.0, move_settle=None):
    calls.append(("click", (x, y)))
    timing.append(((x, y), settle, move_settle))
    if (x, y) == TAB:
        world["tab"] = "weapons"
    return True


def fake_verify(cal, expect, threshold, search=30):
    calls.append(("verify", expect))
    if world["tab"] == "weapons" and world["launcher"] == SPOT:
        return 0.92, SPOT
    return 0.49, None


def fake_grid(cal, random_pos, threshold):
    calls.append(("grid", round(threshold, 2)))
    if world["tab"] == "utility":
        score, where = world.get("lookalike", (0.85, TRIPMINE))
    else:
        score, where = world.get("grid", (0.93, world["launcher"]))
    return (score, where) if score >= threshold else (score, None)


REAL_CLICK = G.click
G.click, G.verify_launcher, G.find_launcher_in_grid = fake_click, fake_verify, fake_grid
app.cal = {"gl_offset": [SPOT[0] - RANDOM[0], SPOT[1] - RANDOM[1]],
           "tab_offset": [158, -146], "randoms": 3, "nudge3": 20,
           "_gl_tile": np.zeros((110, 110), np.uint8)}
app.running = True


def pick(tab, launcher, threshold="0.82", **extra):
    world.clear()
    world.update(tab=tab, launcher=launcher, **extra)
    calls.clear()
    timing.clear()
    logs.clear()
    app.e_thresh.delete(0, "end")
    app.e_thresh.insert(0, threshold)
    return app._pick(RANDOM)


def clicks():
    return [c[1] for c in calls if c[0] == "click"]


ok = pick("weapons", SPOT)
check(ok and clicks()[0] == SPOT and not any(c[0] == "grid" for c in calls)
      and TAB not in clicks(),
      "launcher in its spot on the weapons tab: clicked straight away, no tab click, no hunt")

ok = pick("utility", SPOT)
first_grid = next((i for i, c in enumerate(calls) if c[0] == "grid"), None)
tab_click = calls.index(("click", TAB)) if ("click", TAB) in calls else None
check(ok and TRIPMINE not in clicks() and tab_click is not None
      and (first_grid is None or first_grid > tab_click),
      f"issue #3: menu on the UTILITY tab -> switches tab FIRST, never clicks the "
      f"Subspace Tripmine look-alike ({clicks()})")
check(clicks()[:2] == [TAB, SPOT] and len(clicks()) == 2 + 3,
      "...then the launcher in its spot, then Random x3")

ok = pick("utility", MOVED)
tab_click = calls.index(("click", TAB))
grids = [i for i, c in enumerate(calls) if c[0] == "grid"]
check(ok and grids and min(grids) > tab_click and clicks()[1] == MOVED
      and TRIPMINE not in clicks()
      and any("launcher has MOVED" in m for m in logs),
      "roster changed AND wrong tab: the grid is hunted only on the weapons tab")

ok = pick("weapons", MOVED, threshold="0.60", grid=(0.75, MOVED))
check(not ok and [c for c in calls if c[0] == "grid"] == [("grid", G.GRID_MIN)]
      and clicks() == [TAB]
      and any("NOT the launcher there" in m for m in logs),
      f"Random's threshold turned down to 0.60: the grid hunt still needs "
      f"{G.GRID_MIN:.2f} - a 0.75 look-alike is NOT clicked")
ok = pick("weapons", MOVED, threshold="0.90", grid=(0.93, MOVED))
check(ok and ("grid", 0.9) in calls and clicks()[1] == MOVED,
      "a threshold turned UP is still respected by the grid hunt")
ok = pick("utility", MOVED, lookalike=(0.99, TRIPMINE), grid=(0.10, None))
check(not ok and TRIPMINE not in clicks(),
      "even a perfect look-alike on another tab is never clicked")

# ---- 1b. 1.3.0: faster Random clicks -------------------------------------------
ok = pick("weapons", SPOT)
rnd = timing[1:]
check(ok and timing[0][1] == G.BETWEEN_CLICKS and timing[0][2] is None,
      "the launcher click keeps its full wait")
check([t[1] for t in rnd] == [G.RANDOM_GAP, G.RANDOM_GAP, G.BETWEEN_CLICKS]
      and G.RANDOM_GAP < G.BETWEEN_CLICKS,
      f"Randoms 1-2 wait {G.RANDOM_GAP}s, the LAST keeps {G.BETWEEN_CLICKS}s "
      f"(after-pick timing unchanged): {[t[1] for t in rnd]}")
check([t[2] for t in rnd] == [None, 0.03, None],
      f"only the 2nd (same spot) skips the move pause; the 1st (from the "
      f"launcher) and the 3rd (20 px up) keep it: {[t[2] for t in rnd]}")
app.cal["nudge3"] = 0
ok = pick("weapons", SPOT)
check(ok and [t[2] for t in timing[1:]] == [None, 0.03, 0.03],
      "nudge3 = 0: the 3rd Random is on the same spot too, so it skips it as well")
app.cal["nudge3"], app.cal["randoms"] = 20, 4
ok = pick("weapons", SPOT)
check(ok and [t[2] for t in timing[1:]] == [None, 0.03, None, None]
      and [t[1] for t in timing[1:]][-1] == G.BETWEEN_CLICKS,
      "4 Randoms: the 4th moves back down from the nudged 3rd, so it keeps the pause")
app.cal["randoms"] = 3

# click() itself: move_settle replaces MOVE_SETTLE, default unchanged
naps_c = []
saved = (G.move_to, G.nudge_in_place, G._send, G.time.sleep)
G.move_to = lambda x, y, tries=60: True
G.nudge_in_place = lambda: None
G._send = lambda inp: None
G.time.sleep = lambda s: naps_c.append(s)
try:
    REAL_CLICK(10, 10, settle=0.3)
    default_naps = list(naps_c)
    naps_c.clear()
    REAL_CLICK(10, 10, settle=0.3, move_settle=0.03)
    short_naps = list(naps_c)
finally:
    G.move_to, G.nudge_in_place, G._send, G.time.sleep = saved
check(default_naps[0] == G.MOVE_SETTLE and short_naps[0] == 0.03
      and default_naps[-1] == short_naps[-1] == 0.3,
      f"click(): MOVE_SETTLE by default, move_settle when given ({default_naps} / {short_naps})")

# ---- 2. setup: a held key, or the same tile twice ------------------------------
naps = []
t = [0.0]


def clock():
    return t[0]


def nap(s):
    naps.append(s)
    t[0] += s


held = [5]


def is_down(name):
    held[0] -= 1
    return held[0] >= 0


G.wait_key_release("F8", is_down=is_down, sleep=nap, clock=clock)
check(len(naps) == 5, "wait_key_release waits while the key is held, and no longer")
naps.clear()
held[0] = 10 ** 6
G.wait_key_release("F8", timeout=1.0, is_down=is_down, sleep=nap, clock=clock)
check(0.9 <= sum(naps) <= 1.1, "...and gives up after its time limit (a stuck key)")
check(not G.key_is_down("esc") and not G.key_is_down("F25") and not G.key_is_down(None),
      "key_is_down only answers for F1-F24")

app.running = False
released = []
G.wait_key_release = lambda name, *a, **k: released.append(name)
G.grab_gray = lambda: np.full((1080, 1920), 128, np.uint8)
seq = [RANDOM,
       RANDOM,                 # F8 held: Windows repeats it at the same spot
       (RANDOM[0] + 3, RANDOM[1] + 2),   # or pressed again on Random
       SPOT,
       SPOT,                   # held again on the launcher
       TAB]
pos = iter(seq)
G.cursor_pos = lambda: next(pos)
events = iter([types.SimpleNamespace(event_type="down", name="f8") for _ in seq])
keyboard.read_event = lambda suppress=False: next(events)
statuses = []
real_status = app._guide_status
app._guide_status = lambda text, colour: statuses.append(text) or real_status(text, colour)
app.calibrating = True
app.log(f"hover RANDOM and press {app.keys['setup']}")      # what calibrate() logs
mid = {}
real_from_log = app._guide_from_log


def spy(msg):
    real_from_log(msg)
    if str(msg).startswith("NOTE: that was the same spot as RANDOM") and "red" not in mid:
        mid["red"] = (app._guide["step"], app._guide["bad"], statuses[-1])


app._guide_from_log = spy
logs.clear()
app._calibrate_worker()
notes = [m for m in logs if m.startswith("NOTE: that was the same spot")]
check(len(notes) == 3 and "as RANDOM - hover GRENADE LAUNCHER" in notes[0]
      and "as GRENADE LAUNCHER - hover the FIRST loadout" in notes[2],
      f"two repeats and a re-press are each asked again, never saved ({len(notes)} notes)")
check(app.cal and app.cal["gl_offset"] == [SPOT[0] - RANDOM[0], SPOT[1] - RANDOM[1]]
      and app.cal["tab_offset"] == [158, -146]
      and "calibration saved" in logs,
      f"...and the setup saved is the right one: launcher {app.cal and app.cal['gl_offset']}")
check(not any("almost the same spot" in m for m in logs),
      "...so the old 'same spot - redo setup' warning never comes up")
check(released.count(app.keys["setup"]) == len(seq),
      "every press waits for the key to be let go before the next one counts")
check(mid.get("red", (0, 0, ""))[:2] == (2, 2)
      and "hover the Grenade Launcher" in mid["red"][2],
      f"the guide turns step 2 red and says what to hover ({mid.get('red')})")
check(app._guide["bad"] == 0 and app._guide["done"] == {1, 2, 3},
      "...and goes back to normal once the right tile is pressed")

# the way back into FFA: same release wait
released.clear()
pos = iter([(960, 886), (959, 764), (1122, 753)])
G.cursor_pos = lambda: next(pos)
events = iter([types.SimpleNamespace(event_type="down", name="f8") for _ in range(3)])
keyboard.read_event = lambda suppress=False: next(events)
app.calibrating = True
app._teach_ffa_worker()
check(released == [app.keys["setup"]] * 3
      and app.cal.get("ffa_path") == [[960, 886], [959, 764], [1122, 753]],
      "teaching the way back also waits for each press to be let go")

app.destroy()
print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
