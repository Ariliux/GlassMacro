"""Check 1.3's "the AI is the default": Start works with no weapon setup at
all, and the run itself reads the weapon picker the first time it opens,
saves the setup and picks. It reads it again when picks keep failing or when
the saved picture stops matching an open picker.

    .venv-build\\Scripts\\python.exe test_ai_default.py

The REAL run loop runs here, on this thread, with a fake clock and every
click, key press and screen grab replaced - nothing is typed, clicked or
sent anywhere. Sandboxed like test_auto_setup.py (LOCALAPPDATA is a temp
folder before import). Needs the winrt packages and test_screens/.
"""
import os
import sys
import tempfile
import threading
import time

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_ai_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
import tests_guard                                           # noqa: E402
tests_guard.start()                     # never let a test window keep the keyboard
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fkeys as keyboard                                              # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None                   # never arm a key
keyboard.remove_hotkey = lambda *a, **k: None
import cv2                                                   # noqa: E402
import numpy as np                                           # noqa: E402
from PIL import Image                                        # noqa: E402
import glassmacro as G                                       # noqa: E402
G.latest_release = lambda *a, **k: None   # tests never touch the network
G.release_info = lambda *a, **k: None
G.ask_to_update = lambda *a, **k: None
G.WarningPopup = type("P", (), {"last": 0.0, "open": False,
                                "show": lambda *a, **k: "ok"})
G._send = lambda inp: None                # no real input, ever
G.os.startfile = lambda *a, **k: None
# Roblox counts as open whatever this PC is doing: really closed, Start
# sat out its 2-minute wait for Roblox (and the timing checks failed)
G.roblox_hwnd = lambda: 123
G.roblox_running = lambda: True
G.relaunch_roblox = lambda *a, **k: None   # never close the real one
G.keep_awake = lambda *a, **k: None

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


def off(a, b):
    if a is None or b is None:
        return 999
    return round(max(abs(a[0] - b[0]), abs(a[1] - b[1])))


LAYOUTS = os.path.join(HERE, "test_screens", "layouts")
PIC = cv2.imread(os.path.join(LAYOUTS, "5_picker_1920x1080_full.png"))
HUB = cv2.imread(os.path.join(LAYOUTS, "1_hub_1920x1080_full.png"))
RANDOM, LAUNCHER = (637, 480), (1265, 480)
if G.ocr_engine() is None or PIC is None or HUB is None:
    print("skip  needs Windows text recognition and test_screens/layouts")
    sys.exit(0)

SCREEN = {"img": PIC}
G.ImageGrab.grab = lambda *a, **k: Image.fromarray(SCREEN["img"][:, :, ::-1])


class FakeTime:
    """time for glassmacro: sleeps move a fake clock instead of waiting."""
    def __init__(self):
        self.off = 0.0

    def time(self):
        return time.time() + self.off

    def sleep(self, s):
        # only the run under test (this thread) skips ahead; the app's own
        # background threads really wait, or they would spin flat out
        if threading.current_thread() is threading.main_thread():
            self.off += max(0.0, s)
        else:
            time.sleep(s)

    def __getattr__(self, name):
        return getattr(time, name)


G.time = FakeTime()

# the outside world, all fake
CLICKS, LOOPS = [], {"n": 0, "limit": 400}


def fake_click(x, y, settle=0.0, move_settle=None, **_k):
    CLICKS.append((int(x), int(y)))
    return True


def fake_space():
    LOOPS["n"] += 1
    if LOOPS["n"] >= LOOPS["limit"]:
        app.running = False               # safety net: a loop that never ends


G.click = fake_click
G.tap_space = fake_space
G.click_here = lambda *a, **k: CLICKS.append("fire")
G.focused = lambda: True
G.at_hub = lambda: False
G.find_reconnect = lambda: None
G.read_notice = lambda *a, **k: None     # (test_ban_safety.py checks this)
REAL_JOIN = G.find_join_button
G.find_join_button = lambda: None
G.bring_roblox_front = lambda: False

app = G.GlassMacro()
app.withdraw()
app.update()
real_ui = app._ui
# the run under test: everything right here, in order. The app's own
# background threads (the update check) still go through the queue.
app._ui = lambda fn: (fn() if threading.current_thread()
                      is threading.main_thread() else real_ui(fn))
LOGS = []
real_log = app.log
app.log = lambda m: LOGS.append(str(m)) or real_log(m)
app._toast = lambda *a, **k: None
app._fullscreen_tick = lambda log: True
app._frozen_check = lambda log: False
app._make_fullscreen = lambda log: None
app._chat = lambda *a, **k: False
app._run_started = lambda *a, **k: None
app._run_ended = lambda *a, **k: None
app.sw_shots.deselect()


def start_run(stop_after=None):
    """Press Start (the real toggle_run), then run the real worker here."""
    LOGS.clear()
    CLICKS.clear()
    LOOPS["n"] = 0
    app._run_worker = lambda: None         # toggle_run's thread does nothing
    app.toggle_run()
    del app._run_worker                    # back to the real one
    started = app.running
    if started:
        app._run_worker()
    app.running = False
    return started


def logged(part):
    return any(part in m for m in LOGS)


# ---- before any setup ------------------------------------------------------
for p in (G.CAL_PATH, G.TEMPLATE_PATH, G.GL_TEMPLATE_PATH):
    if os.path.exists(p):
        os.remove(p)
app.cal, app.tile = None, None
app._show_cal()
check(not app._ready() and app._can_start(),
      "no setup, but Start can run: the AI does the setup")
check(app.btn_run._text.cget("text") == "Start",
      f"the big button says Start, not 'Set up first' "
      f"({app.btn_run._text.cget('text')!r})")
check(not app._guide_visible, "Home shows the normal card, not 'set up first'")
check(app.lbl_weap.cget("text") == "Weapons · the AI sets them up",
      f"Home's summary says the AI sets them up ({app.lbl_weap.cget('text')!r})")

LOGS.clear()
app.toggle_watch()
check(not app.watching and logged("the AI sets it up the first time")
      and not logged("calibrate first"),
      "Live test with no setup points at Start, not 'calibrate first'")

real_ai = G.ai_available
G.ai_available = lambda: False
app._show_cal()
check(not app._can_start(), "without text recognition: setup first, as before")
check(not start_run() and logged("calibrate first"),
      "...and Start says 'calibrate first' and doesn't run")
G.ai_available = real_ai
app._show_cal()

# ---- F1 with no setup: the AI reads the picker, saves, picks --------------
n_rand = app.randoms()


def stop_when_picked(x, y, settle=0.0, move_settle=None, **_k):
    fake_click(x, y, settle)
    if len([c for c in CLICKS if c != "fire"]) >= 1 + n_rand:
        app.running = False
    return True


G.click = stop_when_picked
ok = start_run()
check(ok and logged("AI setup: no weapon setup yet"),
      "Start with no setup runs, and says the AI will read the picker")
check(logged("AI setup: learned the weapon picker - Random at (637, 480)"),
      "the run read the picker itself: " +
      next((m for m in LOGS if "AI setup: learned" in m), "nothing learned"))
check(not logged("calibration saved"),
      "no 'Weapons set up · press Start' while it's running")
import json                                                  # noqa: E402
cal = json.load(open(G.CAL_PATH, encoding="utf-8")) if os.path.exists(
    G.CAL_PATH) else {}
check(cal.get("auto") is True and off(cal.get("gl_offset"), (628, 0)) <= 12,
      f"saved as a normal setup (launcher {cal.get('gl_offset')} from Random)")
# the third Random is clicked app.nudge3() px higher on purpose
want = [(RANDOM[0], RANDOM[1] - (app.nudge3() if i == 2 else 0))
        for i in range(n_rand)]
check(len(CLICKS) >= 1 + n_rand and off(CLICKS[0], LAUNCHER) <= 12
      and all(off(c, w) <= 8 for c, w in zip(CLICKS[1:1 + n_rand], want)),
      f"then picked straight away: launcher, then Random x{n_rand} "
      f"({CLICKS[:1 + n_rand]})")
check("fire" not in CLICKS, "it never fired while the picker was open")
check(app._ready() and not app._ai_learn, "after that the run trusts the setup")

# ---- a picker that's still sliding in is not saved -------------------------
shifted = np.roll(PIC, 24, axis=1)
frames = iter([PIC, shifted] * 3)
G.ImageGrab.grab = lambda *a, **k: Image.fromarray(next(frames)[:, :, ::-1])
before = open(G.CAL_PATH, encoding="utf-8").read()
state = {"at": 0.0, "told": 0.0, "peek": 0.0}
check(app._ai_look(state, app.log) is None
      and open(G.CAL_PATH, encoding="utf-8").read() == before,
      "two looks that don't agree (menu still moving): nothing saved yet")
G.ImageGrab.grab = lambda *a, **k: Image.fromarray(SCREEN["img"][:, :, ::-1])

# ---- no picker: nothing ----------------------------------------------------
SCREEN["img"] = HUB
state = {"at": 0.0, "told": 0.0, "peek": 0.0}
check(app._ai_look(state, app.log) is False, "the hub: no picker, nothing saved")
app.cal, app.tile = None, None
check(app._picker_up_now() is False, "no setup: the hub isn't a picker")
SCREEN["img"] = PIC
check(app._picker_up_now() is True,
      "no setup: the built-in Random picture sees the open picker")
app.cal, app.tile = G.load_cal()

# ---- the launcher's name hidden: waits, says so once ------------------------
hidden = PIC.copy()
hidden[505:560, 1150:1390] = hidden[505:560, 1150:1151]      # wipe its label
SCREEN["img"] = hidden
LOGS.clear()
state = {"at": 0.0, "told": 0.0, "peek": 0.0}
r1 = app._ai_look(state, app.log)
state["at"] = 0.0
r2 = app._ai_look(state, app.log)
said = [m for m in LOGS if "AI setup: saw the weapon picker but" in m]
check(r1 is None and r2 is None and len(said) == 1,
      f"launcher name unreadable: hands off, said once ({said})")
SCREEN["img"] = PIC

# ---- picks keep failing: the AI reads the picker again ---------------------
real_pick = app._pick
PICKS = []


def failing_pick(pos):
    PICKS.append(pos)
    if sum(1 for m in LOGS if "AI setup: learned" in m) >= 1:
        app.running = False               # it read the picker again: done
    return False


app._pick = failing_pick
G.click = fake_click
start_run()
check(len(PICKS) >= G.AI_RELEARN_FAILS
      and logged("3 picks in a row failed - the AI reads the weapon picker"),
      f"{G.AI_RELEARN_FAILS} failed picks in a row: it says it reads the "
      f"picker again")
check(logged("AI setup: learned the weapon picker"),
      "...and does: it learned the picker again")
app._pick = real_pick

# ---- the saved picture stopped matching an open picker: peek, read again ---
G.AI_PEEK_AFTER, G.AI_PEEK_EVERY = 1.0, 1.0
app.tile = np.random.default_rng(5).integers(0, 255, (110, 110)).astype(
    np.uint8)                             # a "Random" that matches nothing
G.click = stop_when_picked
start_run()
check(logged("AI setup: the saved setup missed an open weapon picker"),
      "a picker the saved picture doesn't match: the AI notices")
picks = [c for c in CLICKS if c != "fire"]
check(logged("AI setup: learned the weapon picker")
      and len(picks) >= 1 + n_rand and off(picks[0], LAUNCHER) <= 12,
      f"...reads it again and picks with the new setup ({picks[:1 + n_rand]})")

# ---- a setup made on another screen: the run reads the picker again --------
app.cal["layout"] = [1280, 720]
G.save_cal(app.cal)
app.cal, app.tile = G.load_cal()
G.click = stop_when_picked
start_run()
check(logged("AI setup: learned the weapon picker"),
      "a setup from another screen layout: the run reads the picker again")

# ---- the quick first look: a full read only when a picker could be open ------
import glob                                                  # noqa: E402
others = [f for f in sorted(glob.glob(os.path.join(LAYOUTS, "*.png")))
          if not os.path.basename(f).startswith("5_picker_")]
real_pickers = [os.path.join(LAYOUTS, n) for n in (
    "5_picker_1280x720.png", "5_picker_1536x864.png",
    "5_picker_1920x1080_full.png")]
check(all(G.picker_hint(cv2.imread(f)) for f in real_pickers),
      "the quick look says yes on every real picker (3 layouts)")
wrong = [os.path.basename(f) for f in others
         if G.picker_hint(cv2.imread(f))]
check(not wrong, f"...and no on {len(others)} hub / menu / list / spectate "
                 f"screens {wrong or ''}")
gl = [G.random_ref_quick(G._virt(cv2.cvtColor(cv2.imread(f),
                                              cv2.COLOR_BGR2GRAY)))
      for f in real_pickers]
check(min(gl) >= 0.85, f"the half-size Random picture: every real picker "
                       f"0.85+ ({[round(g, 2) for g in gl]})")
FULL = []
real_find = G.find_setup
G.find_setup = lambda bgr: FULL.append(1) or real_find(bgr)
SCREEN["img"] = HUB
check(app._ai_look({"at": 0.0, "told": 0.0, "peek": 0.0}, app.log) is False
      and not FULL, "no picker: the slow full read never runs")
SCREEN["img"] = PIC
G.find_setup = real_find

# ---- between looks, an unreadable picker stays hands-off --------------------
SCREEN["img"] = hidden
state = {"at": 0.0, "told": 0.0, "peek": 0.0}
first = app._ai_look(state, app.log)
check(first is None and app._ai_look(state, app.log) is None,
      "an unreadable picker: the throttled look in between is hands-off too "
      "(it used to say 'no picker' and jump)")
LOGS.clear()
state = {"at": 0.0, "told": 0.0, "peek": 0.0}
for _ in range(G.AI_GIVE_HINT_AFTER):
    state["at"] = state["told"] = 0.0    # three pickers, minutes apart
    app._ai_look(state, app.log)
hint = [m for m in LOGS if "still can't read the Grenade Launcher" in m]
check(len(hint) == 1 and sum("saw the weapon picker but" in m
                             for m in LOGS) == G.AI_GIVE_HINT_AFTER - 1,
      "a picker it can never read: after 3 it says to set up by hand")
SCREEN["img"] = HUB
state["at"] = 0.0
check(app._ai_look(state, app.log) is False
      and app._ai_look(state, app.log) is False,
      "no picker: False, and still False between looks")
SCREEN["img"] = PIC

# ---- a pick whose launcher picture stopped matching: the AI fixes it --------
G.AI_PEEK_AFTER, G.AI_PEEK_EVERY = 120.0, 20.0
G.ImageGrab.grab = lambda *a, **k: Image.fromarray(SCREEN["img"][:, :, ::-1])
app.cal, app.tile = G.load_cal()
_, pos = G.find_random(app.cal, app.tile, app.threshold(), G.grab_gray())
noise = np.random.default_rng(7).integers(0, 255, (110, 110)).astype(np.uint8)
app.cal["_gl_tile"] = noise              # a new skin: the old picture is gone
G.click = fake_click
CLICKS.clear()
LOGS.clear()
app.running = True
ok = app._pick(pos)
picks = [c for c in CLICKS if c != "fire"]
check(ok and any(off(c, LAUNCHER) <= 12 for c in picks),
      f"the launcher's picture changed: the AI read its name and the pick "
      f"still went through ({picks})")
check(logged("AI setup: the launcher's picture changed")
      and not logged("NOT the launcher there"),
      "...says the AI fixed it, no skipped pick")
fresh = G.read_gray(G.GL_TEMPLATE_PATH)
check(app.cal.get("_gl_tile") is not None
      and not np.array_equal(app.cal["_gl_tile"], noise) and fresh is not None,
      "...and saved the launcher's new picture for the next picks")
app.cal["_gl_tile"] = noise
G.ai_available = lambda: False
LOGS.clear()
check(app._pick(pos) is False and logged("NOT the launcher there"),
      "without text recognition: skipped, as before")
G.ai_available = real_ai
app.running = False

# ---- from the hub with no setup: the AI reads Free For All -----------------
MENU = cv2.imread(os.path.join(LAYOUTS, "2_play_menu_1920x1080_full.png"))
LIST = cv2.imread(os.path.join(LAYOUTS, "3_ffa_list_1920x1080_full.png"))
SPEC = cv2.imread(os.path.join(LAYOUTS, "4_ffa_screen_1920x1080_full.png"))
JOINSPEC = cv2.imread(os.path.join(HERE, "test_screens", "join_spectate_1.webp"))
# Play, Free For All (lands spectating), the green Play under Join this game!
after_click = [MENU, JOINSPEC, PIC]


def menu_click(x, y, settle=0.0, move_settle=None, **_k):
    CLICKS.append((int(x), int(y)))
    if after_click:
        SCREEN["img"] = after_click.pop(0)
    return True


real_scroll = G.scroll_down_for
G.scroll_down_for = lambda *a, **k: SCREEN.__setitem__("img", LIST)
G.click = menu_click
for p in (G.CAL_PATH, G.TEMPLATE_PATH, G.GL_TEMPLATE_PATH):
    if os.path.exists(p):
        os.remove(p)
app.cal, app.tile = None, None
SCREEN["img"] = HUB
CLICKS.clear()
LOGS.clear()
app.running = True
app._chat_after_join = False
joined = app.rejoin_ffa(app.log)
app.running = False
G.scroll_down_for = real_scroll
check(joined and logged("  in a match"),
      "no setup, started in the hub: it walks into FFA and sees the picker")
check(app._chat_after_join is False,
      "...a plain join doesn't arm the chat message (only a disconnect does)")
check(len(CLICKS) == 3 and off(CLICKS[1], (961, 747)) <= 15
      and logged("choosing Free For All - the AI read it at"),
      f"...clicking Free For All where the AI read it ({CLICKS})")
check(off(CLICKS[2], (1130, 761)) <= 15
      and logged('the AI found it under "Join this game!"'),
      f"...then the green Play, read under Join this game! ({CLICKS[2:]})")

# ---- Free For All goes straight to Teleporting: no blind Play click ---------
after_click[:] = [MENU, SPEC]
real_after = G.read_after_ffa


def after_then_load(bgr=None):
    r = real_after(bgr)
    SCREEN["img"] = PIC                   # the teleport finishes
    return r


G.read_after_ffa = after_then_load
G.scroll_down_for = lambda *a, **k: SCREEN.__setitem__("img", LIST)
SCREEN["img"] = HUB
CLICKS.clear()
LOGS.clear()
app.running = True
joined = app.rejoin_ffa(app.log)
app.running = False
G.scroll_down_for = real_scroll
G.read_after_ffa = real_after
check(joined and len(CLICKS) == 2
      and logged("teleporting into the game - the AI saw it")
      and logged(f"waiting {G.REJOIN_CONFIRM + G.REJOIN_TELEPORT_EXTRA:.0f}s"),
      f"Teleporting: the AI skips the Play click and waits longer ({CLICKS})")

# ---- still teleporting when the wait runs out: waits longer, no menu again --
after_click[:] = [MENU, SPEC]
reads = {"n": 0}


def slow_teleport(bgr=None):
    r = real_after(bgr)
    if logged("still teleporting"):
        reads["n"] += 1
        SCREEN["img"] = PIC               # it loads during the extra wait
    return r


G.read_after_ffa = slow_teleport
G.scroll_down_for = lambda *a, **k: SCREEN.__setitem__("img", LIST)
SCREEN["img"] = HUB
CLICKS.clear()
LOGS.clear()
LOOPS["n"] = 0
app.running = True
joined = app.rejoin_ffa(app.log)
app.running = False
G.scroll_down_for = real_scroll
G.read_after_ffa = real_after
check(joined and len(CLICKS) == 2 and reads["n"] >= 1
      and logged("still teleporting - waiting a bit longer")
      and not logged("join did not take"),
      f"a slow teleport: it waits longer instead of walking the menu again "
      f"({CLICKS})")

# ---- spectate: one Join click at a time, and time for the picker after it --
# (a real log: Join clicked 3 times in 4 s, the picker came up just after the
# first 10 s ran out, and it walked the menu again inside the match)
SPOT = (1130, 761)
js = {"pic_at": None, "joins": [], "delay": 13.0}


def spect_join():
    if js["pic_at"] is not None and G.time.time() >= js["pic_at"]:
        SCREEN["img"] = PIC
        return None
    return SPOT if SCREEN["img"] is JOINSPEC else None


def spect_click(x, y, settle=0.0, move_settle=None, **_k):
    if off((x, y), SPOT) <= 15:
        js["joins"].append(G.time.time())
        if js["pic_at"] is None:
            js["pic_at"] = G.time.time() + js["delay"]
    return menu_click(x, y, settle)


def spect_run(delay):
    after_click[:] = [MENU, JOINSPEC]
    js.update(pic_at=None, joins=[], delay=delay)
    SCREEN["img"] = HUB
    CLICKS.clear()
    LOGS.clear()
    LOOPS["n"] = 0
    app.running = True
    r = app.rejoin_ffa(app.log)
    app.running = False
    return r


real_join, real_click = G.find_join_button, G.click
G.find_join_button, G.click = spect_join, spect_click
G.scroll_down_for = lambda *a, **k: SCREEN.__setitem__("img", LIST)
joined = spect_run(13.0)
gaps = [b - a for a, b in zip(js["joins"], js["joins"][1:])]
check(joined and logged("  in a match") and not logged("join did not take")
      and len(js["joins"]) >= 2 and min(gaps) >= G.JOIN_RECLICK_GAP - 0.01,
      f"spectate: Join at most every {G.JOIN_RECLICK_GAP:.0f}s, and the "
      f"picker 13 s after the first click still counts "
      f"({len(js['joins'])} clicks, gaps {[round(g, 1) for g in gaps]})")
joined = spect_run(9999.0)
menu = [c for c in CLICKS if off(c, SPOT) > 15]
check(joined is False and len(menu) == 2
      and logged("already in a match (its clock says")
      and not logged("join did not take")
      and len(js["joins"]) <= 8,
      f"a Join that never works: the wait still ends, and it does not walk "
      f"the menu inside the match ({len(js['joins'])} Join clicks, "
      f"menu clicks {menu})")
G.find_join_button, G.click = real_join, real_click
G.scroll_down_for = real_scroll
SCREEN["img"] = HUB
check(G.read_after_ffa(HUB) is None and G.read_after_ffa(LIST) is None
      and G.read_after_ffa(PIC) is None,
      "the hub, the list and the picker are neither teleport nor spectate")

# ---- a real run, 2026-12-28: spectate in front of a pink wall ----------------
# The Join button slid 32px up under the click, and by colour the macro was
# blind to it for the next 20 s. Then it walked the menu in spectate and hit
# the red Leave button. The real finder and the real reader run here.
SHOTS = os.path.join(HERE, "test_screens")
PINK = cv2.imread(os.path.join(SHOTS, "join_pinkwall_1.png"))   # button at 758
UP = cv2.imread(os.path.join(SHOTS, "join_pinkwall_2.png"))     # ...at 726
RED = cv2.imread(os.path.join(SHOTS, "join_redwall.png"))       # ...at 726
LEAVE = (960, 740)


def real_join_run(start, screens, slide=False):
    """rejoin_ffa from one screen. Pressing the button where it really is
    opens the picker; slide: it moves up just as the first click lands."""
    st = {"slide": slide, "hits": 0}

    def press(x, y, settle=0.0, move_settle=None, **_k):
        CLICKS.append((int(x), int(y)))
        if screens:
            SCREEN["img"] = screens.pop(0)
        elif st["slide"]:
            st["slide"] = False
            SCREEN["img"] = UP            # gone from under the mouse
        elif off((x, y), (1127, 758 if SCREEN["img"] is PINK else 726)) <= 24:
            st["hits"] += 1
            SCREEN["img"] = PIC
        return True

    G.click = press
    # the wheel does nothing in spectate
    G.scroll_down_for = lambda *a, **k: (
        SCREEN["img"] is MENU and SCREEN.__setitem__("img", LIST))
    G._join_read["at"] = 0.0
    SCREEN["img"] = start
    CLICKS.clear()
    LOGS.clear()
    LOOPS["n"] = 0
    t0 = G.time.time()
    app.running = True
    r = app.rejoin_ffa(app.log)
    app.running = False
    G.click, G.scroll_down_for = real_click, real_scroll
    return r, st["hits"], G.time.time() - t0


G.find_join_button = REAL_JOIN
ok, hits, took = real_join_run(HUB, [MENU, PINK])
check(ok and hits == 1 and len(CLICKS) == 3,
      f"spectate on a pink wall: the AI reads Join and presses it "
      f"({CLICKS}, {took:.0f}s)")
ok, hits, took = real_join_run(HUB, [MENU, PINK], slide=True)
check(ok and hits == 1 and len(CLICKS) == 4 and took < 20
      and logged("the button moved - clicking Join this game again"),
      f"the button slides away under the click: it clicks again right away "
      f"({CLICKS[2:]}, {took:.0f}s)")
ok, hits, took = real_join_run(RED, [])
check(ok and hits == 1 and logged("already in spectate")
      and not logged("clicking Play") and len(CLICKS) == 1,
      f"started in spectate: it presses Join, no menu clicks ({CLICKS})")
ok, hits, took = real_join_run(HUB, [RED])
check(ok and not [c for c in CLICKS if off(c, LEAVE) <= 40],
      f"Play leads to spectate: never clicks the red Leave button ({CLICKS})")
G.find_join_button = lambda: None

# ---- Stop (F2) during the join stops the clicks at once ----------------------
# (it used to finish the join: ~10 s of clicking after the log said stopped)
after_click[:] = [MENU, SPEC, PIC]
asked = []


def stop_mid_scroll(x, y, secs, stop=None, **k):
    SCREEN["img"] = LIST
    app.running = False                   # F2 while the list scrolls
    asked.append(stop is not None and stop())


G.scroll_down_for = stop_mid_scroll
SCREEN["img"] = HUB
CLICKS.clear()
app.running = True
joined = app.rejoin_ffa(app.log)
app.running = False
G.scroll_down_for = real_scroll
check(joined is False and len(CLICKS) == 1 and asked == [True],
      f"Stop while scrolling: the scroll is told, and nothing more is clicked "
      f"({CLICKS})")
sent, moved = [], []
real_send, real_move = G._send, G.move_to
G._send = lambda *a: sent.append(a)
G.move_to = lambda *a, **k: moved.append(a) or True
t0 = time.time()
r = G.scroll_down_for(900, 600, 4.0, stop=lambda: True)
took = time.time() - t0
G._send, G.move_to = real_send, real_move
check(r is False and not sent and took < 1.0,
      f"the real scroll ends at once when stopped ({took:.2f}s, "
      f"{len(sent)} wheel notches)")

# ---- the whole first run: F1 in the hub, no setup at all --------------------
real_hub = G.at_hub
G.at_hub = lambda: G.in_lobby() or G.find_play_button()   # the real check
screens = [MENU, JOINSPEC, PIC]           # after Play, Free For All, Play
MOVES = []


def first_run_click(x, y, settle=0.0, move_settle=None, **_k):
    CLICKS.append((int(x), int(y)))
    if screens:
        SCREEN["img"] = screens.pop(0)
        MOVES.append((int(x), int(y)))
    elif len(CLICKS) >= 3 + 1 + n_rand:
        app.running = False               # menu + launcher + Randoms: done
    return True


G.scroll_down_for = lambda *a, **k: SCREEN.__setitem__("img", LIST)
G.click = first_run_click
for p in (G.CAL_PATH, G.TEMPLATE_PATH, G.GL_TEMPLATE_PATH):
    if os.path.exists(p):
        os.remove(p)
app.cal, app.tile = None, None
SCREEN["img"] = HUB
started = start_run()
G.scroll_down_for = real_scroll
G.at_hub = real_hub
picks = CLICKS[3:3 + 1 + n_rand]
check(started and logged("in the hub - joining FFA") and len(MOVES) == 3
      and off(MOVES[1], (961, 747)) <= 15,
      f"F1 in the hub with no setup: walks into FFA, reading Free For All "
      f"({MOVES})")
check(logged("AI setup: learned the weapon picker")
      and len(picks) == 1 + n_rand and off(picks[0], LAUNCHER) <= 12
      and all(off(c, w) <= 8 for c, w in zip(picks[1:], want)),
      f"...then the AI learns the picker and picks: launcher, Random x{n_rand} "
      f"({picks})")
check("fire" not in CLICKS[:3 + 1 + n_rand],
      "...and never fired before the loadout was picked")

app.destroy()
print()
print("all passed" if not fails else f"{fails} FAILED")
