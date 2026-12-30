"""Check the 1.0.9 safety features, offline and without touching Roblox.

    python test_reliability.py

Roblox, the relaunch and the clock are all faked - nothing is closed,
launched or clicked. Sandboxed: LOCALAPPDATA points at a temp folder.
"""
import os
import sys
import tempfile
import uuid

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_rel_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
import tests_guard                                           # noqa: E402
tests_guard.start()                     # never let a test window keep the keyboard
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fkeys as keyboard                                              # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None
import glassmacro as G                                       # noqa: E402

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


# ---- one copy only ---------------------------------------------------------
G.SINGLE_INSTANCE_MUTEX = "Local\\GlassMacroTest." + uuid.uuid4().hex
G.APP_NAME = "GlassMacro test " + uuid.uuid4().hex  # no real window to raise
check(G.claim_single_instance() is True, "the first copy gets to run")
check(G.claim_single_instance() is False, "a second copy is turned away")

# ---- keep the PC awake -----------------------------------------------------
check(G.keep_awake(True) and G.keep_awake(False),
      "Windows accepts the keep-awake request, and its release")
check(G.AWAKE_FLAGS & 0x00000002 and G.AWAKE_FLAGS & 0x00000001,
      "a run keeps the screen on too, not only the PC")

# ---- the log can't grow forever --------------------------------------------
log = os.path.join(G.DATA_DIR, "log.txt")
open(log, "w").write("x" * 1000)
check(G.rotate_log(log, limit=5000) is False and os.path.exists(log),
      "a small log is left alone")
open(log, "w").write("x" * 6000)
old = os.path.join(G.DATA_DIR, "log.old.txt")
check(G.rotate_log(log, limit=5000) and not os.path.exists(log)
      and os.path.getsize(old) == 6000,
      "a big log becomes log.old.txt and a fresh one starts")

# ---- Roblox closed or crashed mid-run --------------------------------------
G.WarningPopup = type("P", (), {"last": 0.0, "open": False,
                                "show": lambda *a, **k: "ok"})
G.latest_release = lambda *a, **k: None
G.release_info = lambda *a, **k: None     # the background update check stays offline
G.ask_to_update = lambda *a, **k: None    # never open the real update dialog
app = G.GlassMacro()
app.withdraw()
app.update()
state = {"window": True, "process": True, "now": 1000.0}
launched, logs = [], []
G.roblox_hwnd = lambda: 123 if state["window"] else 0
G.roblox_running = lambda: state["process"]
G.relaunch_roblox = lambda place, log=None: launched.append(place)
G.focused = lambda: False
G.RELAUNCH_WAIT = 0
G.time.time = lambda: state["now"]
app.running = True
app._reopens = []


def tick(seconds):
    state["now"] += seconds
    return app._roblox_closed_check(logs.append)


check(not tick(1) and not launched, "Roblox open (even alt-tabbed): nothing happens")
state["window"] = False
check(not tick(1) and not tick(30) and not launched,
      "Roblox gone for under 45 seconds: still waiting")
state["process"] = True
check(not tick(20) and not launched,
      "the window is gone but Roblox is still running (loading): waits")
state["process"] = False
tick(1)
check(tick(50) and launched == [G.RIVALS_PLACE]
      and "Roblox closed - reopening Rivals" in logs,
      "gone for 45+ seconds: reopens Rivals")
for _ in range(2):
    tick(1)
    tick(50)
check(len(launched) == 3, "reopens again when it closes again (3 times)")
tick(1)
check(not tick(50) and len(launched) == 3
      and any("keeps closing" in m for m in logs),
      "a 4th time within the hour: stops reopening and says so")
state["now"] += 3700
first, second = tick(1), tick(50)     # Roblox stayed gone all along, so the
check((first or second) and len(launched) == 4,   # very next check may act
      "an hour later it will reopen again")
# review fix: Roblox's process stays alive with no window (crash box, or a
# client that closed but never exited) - that's stuck, not "starting up"
app._reopens = []
logs.clear()
state["window"], state["process"] = False, True
before = len(launched)
acted = [tick(50) for _ in range(4)]           # ~200s of "running, no window"
check(any(acted) and len(launched) == before + 1
      and any("running with no window" in m for m in logs),
      "a stuck Roblox (process alive, no window) is restarted after ~90s")
state["window"] = True
tick(1)                                        # it came back
state["window"] = False
check(not tick(50) and not tick(30),
      "...and once Roblox is back, the clock starts over")
state["process"] = False

app.sw_reconnect.deselect()
app._roblox_gone_since = 0.0
app._reopens = []
count = len(launched)
tick(1)
check(not tick(50) and not tick(100) and len(launched) == count,
      "with Reconnect automatically off, it never reopens Roblox")

# ---- 1.3.0: Start pressed with Roblox not open: it opens Rivals ----------------
opened, fronts0 = [], []
real_launch, real_front0, real_sleep0 = G.launch_roblox, G.bring_roblox_front, G.time.sleep
G.launch_roblox = lambda place, log=None: opened.append(place) or True
G.bring_roblox_front = lambda: fronts0.append(1) or True
G.time.sleep = lambda sec: state.__setitem__("now", state["now"] + sec)
state["window"], state["process"] = False, False
app._reopens = []
logs.clear()
check(app._open_if_closed(logs.append) and opened == [G.RIVALS_PLACE]
      and "Roblox isn't open - opening Rivals" in logs and app._reopens == [],
      "Start with Roblox closed: opens Rivals right away, even with Reconnect "
      "automatically off, and it isn't one of the hour's 3 reopens")
state["window"] = True
check(not app._open_if_closed(logs.append) and len(opened) == 1,
      "Roblox already open (in front or not): it's left alone")
state["window"], state["process"] = False, True
check(not app._open_if_closed(logs.append) and len(opened) == 1,
      "Roblox still starting up (running, no window yet): left alone")
state["process"] = False
app.running = False
check(not app._open_if_closed(logs.append) and len(opened) == 1,
      "stopped before it got there: opens nothing")
app.running = True
G.RELAUNCH_WAIT = 30
G.launch_roblox = lambda place, log=None: (opened.append(place),
                                           state.__setitem__("window", True)) and True
check(app._open_if_closed(logs.append) and len(opened) == 2 and fronts0
      and "  Roblox is up" in logs and "  waiting for Rivals to load" in logs,
      "the new Roblox window is put in front (you just pressed Start), and "
      "the log says it's waiting for Rivals")
G.launch_roblox = lambda place, log=None: False
state["window"] = False
check(not app._open_if_closed(logs.append),
      "the launch failed: says so and the run goes on as before")
G.RELAUNCH_WAIT = 0
G.launch_roblox, G.bring_roblox_front, G.time.sleep = real_launch, real_front0, real_sleep0
import inspect                                               # noqa: E402
body = inspect.getsource(G.GlassMacro._run_worker)
check(body.index("_open_if_closed(") < body.index("for _ in range(6)"),
      "the run opens Rivals before anything else, then joins FFA from the hub")
src = open(os.path.join(HERE, "glassmacro.py"), encoding="utf-8").read()
rel = src[src.index("def relaunch_roblox("):src.index("def launch_roblox(")]   # it's faked above
check(rel.index("taskkill") < rel.index("return launch_roblox("),
      "a relaunch still closes Roblox first, then opens Rivals")
state["window"], state["process"] = False, False

# ---- 1.3.0 (7 Dec): Start with Roblox closed, in this order: open Rivals ->
# Roblox detected -> in front -> F11 -> wait for the hub -> the way into FFA
real_o = (G.launch_roblox, G.bring_roblox_front, G.time.sleep, G.focused,
          G.roblox_fullscreen, G.tap_key, G.at_hub, G.user_idle_seconds,
          G.roblox_hwnd, G.find_reconnect, G.RELAUNCH_WAIT)
ev = []
win = {"at": None, "top": False, "full": False, "f11_takes": True,
       "comes_front": True}
G.RELAUNCH_WAIT = 120.0
G.time.sleep = lambda sec: state.__setitem__("now", state["now"] + sec)
G.roblox_hwnd = lambda: (123 if win["at"] is not None
                         and state["now"] >= win["at"] else 0)
G.launch_roblox = lambda place, log=None: (
    ev.append(("open", state["now"])),
    win.__setitem__("at", state["now"] + 9)) and True


def o_front():
    ev.append(("front", state["now"]))
    if win["comes_front"]:
        win["top"] = True
    return True


def o_tap(scan):
    if scan == G.SCAN_F11:
        ev.append(("F11", state["now"]))
        if win["f11_takes"]:
            win["full"] = not win["full"]


G.bring_roblox_front = o_front
G.focused = lambda: bool(G.roblox_hwnd()) and win["top"]
G.roblox_fullscreen = lambda h: win["full"] if h else None
G.tap_key = o_tap
G.at_hub = lambda: (ev.append(("hub?", state["now"]))
                    or state["now"] >= win["at"] + 20)
G.user_idle_seconds = lambda: 0.0           # you're using the PC
G.find_reconnect = lambda: False
app._picker_up_now = lambda: False
app.running = True


def start_closed(**kw):
    win.update({"at": None, "top": False, "full": False, "f11_takes": True,
                "comes_front": True}, **kw)
    ev.clear()
    logs.clear()
    app._fs = app._fresh_fs()
    ok = app._open_if_closed(logs.append)
    names = [e[0] for e in ev]
    return ok, names


ok, names = start_closed()
t_win = win["at"]
f11 = [t for n, t in ev if n == "F11"]
check(ok and names.index("open") < names.index("front") < names.index("F11")
      < names.index("hub?") and names.count("F11") == 1
      and "  fullscreen now" in logs,
      "Roblox closed: opens Rivals, waits for the window, puts it in front, "
      "F11, and only THEN waits for the hub")
check(f11 and G.FULLSCREEN_PATIENCE <= f11[0] - t_win <= G.FULLSCREEN_PATIENCE + 2,
      f"F11 goes in {f11[0] - t_win:.1f}s after the window shows (Roblox gets "
      f"{G.FULLSCREEN_PATIENCE:.0f}s to go fullscreen by itself first)")
check(any("loaded in" in m for m in logs) and win["full"],
      "...then the hub shows and the run goes on to the way into FFA, "
      "fullscreen")
ok, names = start_closed(full=True)
check(ok and "F11" not in names and "hub?" in names,
      "Roblox opens fullscreen by itself: no F11 (it's a toggle)")
ok, names = start_closed(f11_takes=False)
check(ok and names.count("F11") == 1
      and any("F11 again once Rivals has loaded" in m for m in logs)
      and app._fs["tries"] == 0 and not app._fs["gave_up"]
      and not any("couldn't make Roblox fullscreen" in m for m in logs),
      "F11 too early to take: one press only, says so, and the F11 before "
      "the join keeps its full budget")
ok, names = start_closed(comes_front=False)
check(ok and "F11" not in names and names.count("front") == 1,
      "Roblox won't come in front while you use the PC: one try, and F11 "
      "is never pressed into another window")
(G.launch_roblox, G.bring_roblox_front, G.time.sleep, G.focused,
 G.roblox_fullscreen, G.tap_key, G.at_hub, G.user_idle_seconds,
 G.roblox_hwnd, G.find_reconnect, G.RELAUNCH_WAIT) = real_o
del app._picker_up_now
app._fs = app._fresh_fs()
G.roblox_hwnd = lambda: 123 if state["window"] else 0

# ---- 1.1.2: Roblox froze - the game picture stopped moving -----------------
app.sw_reconnect.select()
G.save_event_shot = lambda *a, **k: None
pic = {"img": G.np.zeros((36, 64), G.np.int16)}
G.frame_thumb = lambda: pic["img"].copy()
app._reopens, app._reopen_gave_up = [], False
app._frame, app._frame_since, app._frame_at = None, 0.0, 0.0
logs.clear()
count = len(launched)


def fz(seconds, change=0):
    pic["img"] = pic["img"] + change
    state["now"] += seconds
    return app._frozen_check(logs.append)


check(not any(fz(5, 9) for _ in range(120)) and len(launched) == count,
      "a moving picture (10 min of it) is never 'frozen'")
check(not any(fz(5) for _ in range(40)) and len(launched) == count,
      "the picture still for under 4 minutes: waits")
check(any(fz(5) for _ in range(10)) and len(launched) == count + 1
      and any("Roblox froze" in m for m in logs),
      "the picture still for 4 minutes: restarts Roblox and says why")
check(not any(fz(5, 1 if i % 2 else -1) for i in range(40))
      and any(fz(5) for _ in range(20)) and len(launched) == count + 2,
      "a flicker of 1 shade still counts as the same picture")
check(any(fz(5) for _ in range(60)) and len(launched) == count + 3,
      "restarts again if it freezes again")
check(not any(fz(5) for _ in range(60)) and len(launched) == count + 3
      and any("keeps freezing" in m for m in logs),
      "a 4th time within the hour: stops restarting and says so")
app._reopens, app._reopen_gave_up = [state["now"]] * 2, False
app._roblox_gone_since, state["window"], state["process"] = 0.0, False, False
tick(1)
tick(50)
check(len(launched) == count + 4 and not tick(1) and not tick(50)
      and any("keeps closing" in m for m in logs),
      "closing and freezing share the 3 restarts an hour - no loop between them")
app.sw_reconnect.deselect()
app._reopens, app._frame = [], None
check(not any(fz(5) for _ in range(120)) and len(launched) == count + 4,
      "with Reconnect automatically off, a frozen picture is left alone")

# ---- 1.3.0: an empty server - the match clock never moves --------------------
real_clock = G.read_match_clock
S = os.path.join(HERE, "test_screens", "stalls")
if G.ocr_engine() is not None and os.path.isdir(S):
    got = {n[5:11]: real_clock(G.cv2.imread(os.path.join(S, n)))
           for n in sorted(os.listdir(S))}
    check(got == {"162048": "3:12", "164759": "3:13", "170605": "3:13",
                  "184253": "2:30"},
          f"the AI reads the match clock on the real stall shots {got}")
    L = os.path.join(HERE, "test_screens", "layouts")
    menus = [n for n in sorted(os.listdir(L)) if n[0] in "123"]
    seen = [n for n in menus if real_clock(G.cv2.imread(os.path.join(L, n)))]
    check(len(menus) == 24 and not seen,
          f"...and no clock on the hub, Play menu or mode list {seen}")
app.sw_reconnect.select()
clock = {"t": "3:13"}
G.read_match_clock = lambda bgr=None: clock["t"]
app._reopens, app._reopen_gave_up = [], False
logs.clear()
count = len(launched)
st = {"at": 0.0, "reads": [], "clock_at": state["now"]}


def stk(stalled, t, secs=60):
    clock["t"] = t
    state["now"] += secs
    return app._stuck_check(logs.append, stalled, st)


check(not stk(100, "3:13") and not stk(200, "3:13") and st["reads"] == []
      and len(launched) == count,
      "not quiet for 5 minutes: the clock isn't even read")
check(not stk(301, "3:13") and not stk(361, "3:13") and stk(421, "3:13")
      and len(launched) == count + 1
      and any("frozen match" in m and "3:13" in m for m in logs),
      "quiet, and the match clock sat at 3:13 for 2 min: restarts Roblox "
      "to join another server")
run = ["2:30", "1:30", "0:30", "3:10", "2:10", "1:10", "0:10", "3:05", "2:05"]
check(not any(stk(301 + 60 * i, t) for i, t in enumerate(run))
      and len(launched) == count + 1,
      "a running match (its clock moves) is never restarted, however quiet")
check(not stk(301, "1:00") and not stk(361, "1:00")
      and not stk(421, None) and not stk(481, "1:00")
      and len(launched) == count + 1,
      "a missed read in between: not three of the same in a row yet")
st["reads"], st["clock_at"] = [], state["now"]
acted = [stk(301 + 60 * i, None) for i in range(16)]
check(sum(acted) == 1 and acted.index(True) == 14
      and len(launched) == count + 2
      and any("no match on screen" in m for m in logs),
      "no match clock at all for 15 min: stuck somewhere - restarts")
st["reads"], st["clock_at"] = [], state["now"]
acted = [stk(301 + 60 * i, None if i != 8 else "2:00") for i in range(16)]
check(not any(acted) and len(launched) == count + 2,
      "one read of the clock in between starts the 15 min over")
st["reads"], st["clock_at"] = [], state["now"]
before = len(launched)
quick = [stk(301 + 60 * i, None) for i in range(10)]   # 10 min, no clock
away = stk(4000, None, secs=1800)                      # then 30 min away
check(not any(quick) and not away and len(launched) == before,
      "coming back after being away: the time away doesn't count towards "
      "'no match on screen' (it used to restart on the first read)")
st["reads"] = []
check(not stk(301, "2:00") and not stk(361, "2:00", secs=1800)
      and not stk(421, "2:00") and len(launched) == before,
      "...nor towards a stuck clock: reads from before a pause don't count")
app._reopens, app._reopen_gave_up = [], False
count = len(launched)
st["reads"] = []
for _ in range(9):                    # 3 restarts, 3 stuck reads each
    stk(301, "1:00")
check(len(launched) == count + 3, "3 restarts in an hour are allowed")
st["reads"] = []
check(not any(stk(301, "1:00") for _ in range(4))
      and len(launched) == count + 3
      and any("stuck again" in m for m in logs),
      "a 4th within the hour: it says so and stops restarting")
app.sw_reconnect.deselect()
app._reopens, st["reads"] = [], []
check(not any(stk(301, "1:00") for _ in range(4))
      and len(launched) == count + 3,
      "with Reconnect automatically off, it never restarts for this")
G.read_match_clock = real_clock
src = open(os.path.join(HERE, "glassmacro.py"), encoding="utf-8").read()
check("if ai_ok and self._stuck_check(wlog, stalled, stuck_state):" in src,
      "the run checks for an empty server while quiet (with text recognition)")

# ---- 1.3.0: after a restart or Reconnect, wait for the hub - not a fixed time
real_sleep, real_focused = G.time.sleep, G.focused
real_hub, real_rc = G.at_hub, G.find_reconnect
real_front, real_idle = G.bring_roblox_front, G.user_idle_seconds
fronts = []
idle = {"s": 0.0}
G.bring_roblox_front = lambda: fronts.append(state["now"]) or True
G.user_idle_seconds = lambda: idle["s"]
G.time.sleep = lambda sec: state.__setitem__("now", state["now"] + sec)
hub = {"at": None}
flags = {"picker": False, "dialog": False}
G.focused = lambda: True
G.at_hub = lambda: hub["at"] is not None and state["now"] >= hub["at"]
G.find_reconnect = lambda: flags["dialog"]
app._picker_up_now = lambda: flags["picker"]
app.running = True


def wl(hub_after, most=120.0):
    logs.clear()
    t0 = state["now"]
    hub["at"] = None if hub_after is None else t0 + hub_after
    r = app._wait_loaded(logs.append, most)
    return r, state["now"] - t0


r, took = wl(12)
check(r is True and 12 <= took <= 13 + G.LOAD_SETTLE
      and any("loaded in 12s" in m for m in logs),
      f"the hub shows after 12 s: joins then, not after a fixed wait ({took:.1f}s)")
r, took = wl(1)
check(r is True and G.RELOAD_LEAST <= took <= G.RELOAD_LEAST + 1 + G.LOAD_SETTLE,
      f"never looks sooner than {G.RELOAD_LEAST:.0f}s (the old window may "
      f"linger) ({took:.1f}s)")
r, took = wl(None)
check(r is True and took >= 120
      and any("still loading after 120s" in m for m in logs),
      "never loads: tries the join anyway after 120 s, and says so")
flags["picker"] = True
r, took = wl(None)
check(r is False and took < 8, "already in a match (picker up): no join")
flags["picker"], flags["dialog"] = False, True
r, took = wl(None)
check(r is False and took < 8, "a connection dialog: left to the run")
flags["dialog"] = False
G.focused = lambda: False
fronts.clear()
r, took = wl(3)
check(r is True and took >= 120 and not fronts,
      "Roblox not in front while you use the PC: it never looks, never "
      "pulls Roblox over your work, and waits the most")
idle["s"] = 600.0
fronts.clear()
r, took = wl(3, most=40)
gaps = [b - a for a, b in zip(fronts, fronts[1:])]
check(fronts and min(gaps or [99]) >= 15
      and any("brought the new Roblox to the front" in m for m in logs),
      f"you're away: it brings the new Roblox to the front (every 15 s at "
      f"most, {len(fronts)} tries)")

# ---- 1.3.0 (7 Dec): Start with Roblox closed. Rivals loaded, but Roblox
# wasn't the window in front, and the macro waited in silence for a hub it
# never looked at
front = {"on": False, "takes": True}


def bring():
    fronts.append(state["now"])
    if front["takes"]:
        front["on"] = True
    return True


G.focused = lambda: front["on"]
G.bring_roblox_front = bring
shots = []
real_shot = G.save_event_shot
G.save_event_shot = lambda tag, pos=None: shots.append(tag) or "x_loading.png"


def wls(hub_after, most=120.0, started=True):
    logs.clear()
    fronts.clear()
    t0 = state["now"]
    hub["at"] = None if hub_after is None else t0 + hub_after
    r = app._wait_loaded(logs.append, most, just_started=started)
    return r, state["now"] - t0


idle["s"] = 3.0                         # watching, not touching anything
front["on"] = False
r, took = wls(10)
check(r is True and took <= 12 + G.LOAD_SETTLE and fronts
      and any("brought the new Roblox to the front" in m for m in logs)
      and any("loaded in" in m for m in logs),
      f"just pressed Start, Rivals loads behind another window: after "
      f"{G.START_FRONT_IDLE:.0f}s hands-off it puts Roblox in front and joins "
      f"({took:.1f}s)")
idle["s"], front["on"] = 0.0, False
r, took = wls(3)
told = [m for m in logs if "isn't the window in front" in m]
check(r is True and not fronts and len(told) == 1,
      "you're using the PC: it never pulls Roblox over you, and says ONCE "
      "that Roblox isn't in front")
idle["s"], front["on"], front["takes"] = 3.0, False, False
r, took = wls(3, most=40)
gaps = [b - a for a, b in zip(fronts, fronts[1:])]
check(len(fronts) >= 3 and min(gaps) >= G.START_FRONT_EVERY,
      f"Roblox won't take the front: it keeps trying, every "
      f"{G.START_FRONT_EVERY:.0f}s at most ({len(fronts)} tries)")
front["takes"] = True
idle["s"], front["on"] = 0.0, False
r, took = wls(3, started=False)
check(not any("isn't the window in front" in m for m in logs) and not fronts,
      "a restart mid-run keeps the old rules (minute away, no message)")
front["on"] = True
app.sw_shots.select()
shots.clear()
r, took = wls(None)
slow = [m for m in logs if "no hub on screen after 30s" in m]
check(r is True and len(slow) == 1 and "x_loading.png" in slow[0]
      and shots == ["loading"],
      "in front, loaded, but no hub it knows: says so once at 30 s and saves "
      "a picture (Save screenshots on)")
app.sw_shots.deselect()
shots.clear()
r, took = wls(None)
check(not shots and any("no hub on screen" in m and "saved" not in m
                        for m in logs),
      "...and with Save screenshots off it only says so")
G.save_event_shot = real_shot
check("self._wait_loaded(log, RELAUNCH_WAIT, just_started=True)" in src
      and "self._wait_loaded(log, RELAUNCH_WAIT) and focused()" in src,
      "only Start-with-Roblox-closed uses the quicker rules")
idle["s"] = 0.0
G.focused = lambda: True
app.running = False
r, took = wl(None)
check(r is False and took < 1, "stopped: stops waiting at once")
G.time.sleep, G.focused = real_sleep, real_focused
G.at_hub, G.find_reconnect = real_hub, real_rc
G.bring_roblox_front, G.user_idle_seconds = real_front, real_idle
del app._picker_up_now
check("rejoining, waiting 25s" not in src and "range(int(RELAUNCH_WAIT" not in src,
      "no fixed waits left after a restart or Reconnect")
app.running = False
app.destroy()

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
