"""The Mac version's own parts, checked on any PC (no Mac needed).

    python mac/test_mac.py

A pretend Mac (GLASSMAC_SIM=1): no window is shown, nothing is pressed.
"""
import io
import os
import sys
import tempfile
import time
import types
import zipfile

os.environ["GLASSMAC_SIM"] = "1"
os.environ["GLASSMACRO_NO_SEND"] = "1"
os.environ.pop("GLASSMAC_LEVEL", None)          # the session level is only forced for the pretend Rivals
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import glassmacro_mac as M                                   # noqa: E402
fails = 0


def check(ok, what, more=""):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what + ("" if ok else f"   {more!r}"), flush=True)


M.install()
import glassmacro as gm                                      # noqa: E402
M.patch(gm)

# --- the start: a real tester gets asked, GitHub's Mac doesn't
check(isinstance(M.QUIET, bool), "QUIET is still a yes/no after loading", M.QUIET)
seen = []
M.permission_guide_real, M.permission_guide = M.permission_guide, lambda m, w: seen.append(("guide", m, w))
M.input_check_real, M.input_check = M.input_check, lambda g: seen.append(("input",))
M.B.permissions = lambda: {"screen_recording": True, "accessibility": False, "input_monitoring": False}
M.B.ask_permissions = lambda: seen.append(("ask",))
M.self_check(gm)
check(not seen, "quiet run: asks nothing", seen)
M.QUIET = False
M.self_check(gm)
check(("ask",) in seen and ("guide", ["accessibility", "input_monitoring"], "Terminal") in seen
      and ("input",) in seen, "a tester's Mac: asks for what's missing, then tries keys and mouse", seen)
seen.clear()
M.permission_guide = lambda m, w: True
check(M.self_check(gm) == "again" and ("input",) not in seen, "it's opening again: this one stops there", seen)
M.B.permissions = lambda: {"screen_recording": True, "accessibility": True, "input_monitoring": True}
seen.clear()
M.self_check(gm)
check(seen == [("input",)], "everything allowed: no questions", seen)
M.QUIET = True

# --- Apple's accurate reader fails (GitHub's macOS 27): the fast one takes over
foundation = sys.modules.get("Foundation")
sys.modules["Foundation"] = types.SimpleNamespace(NSData=types.SimpleNamespace(
    dataWithBytes_length_=lambda raw, n: raw))
box = types.SimpleNamespace(origin=types.SimpleNamespace(x=0.1, y=0.5), size=types.SimpleNamespace(width=0.4, height=0.1))
word = types.SimpleNamespace(boundingBox=lambda: box, topCandidates_=lambda n: [types.SimpleNamespace(
    string=lambda: "Random", boundingBoxForRange_error_=lambda r, e: (None, None))])
M.MacBackend.read_way = "accurate"                      # whatever GLASSMAC_READER says
real, asked_ways = M.MacBackend.__new__(M.MacBackend), []


def pretend_read(data, lang, way, broken=("accurate",)):
    asked_ways.append(way)
    return (False, [], "no") if way in broken else (True, [word], None)


real._read = pretend_read
pic = gm.np.zeros((100, 200), gm.np.uint8)
got = [real.read_words(pic) for _ in range(4)]
check(all([q[:3] for q in g] == [("Random", 20, 40)] * 3 and [q[5] for q in g] == [0, 1, 2] for g in got),
      "accurate reader broken: every read still works, at three sizes", got)
check(asked_ways == (["accurate"] + ["fast"] * 3) * 3 + ["fast"] * 3, "...and after 3 fails it goes straight to fast",
      asked_ways)
for said, want in (("Gr.enade.Launcher", ["Grenade", "Launcher"]), ("Map: Test", ["Map:", "Test"]),
                   ("Dr-ill Mor.tar", ["Drill", "Mortar"]), ("v1.3.3", ["v1.3.3"]), ("Random", ["Random"])):
    check([q[0] for q in real._split(said, "fast")] == want, f"the fast reader's {said}", real._split(said, "fast"))
check([q[0] for q in real._split("Gr.enade Launcher", "accurate")] == ["Gr.enade", "Launcher"],
      "the accurate reader's words stay as they are")
real.read_way, real.read_fails = "accurate", 0
asked_ways.clear()
real._read = lambda d, l, w: pretend_read(d, l, w, ())
real.read_words(pic)
check(asked_ways == ["accurate"], "accurate reader works: only that one is used", asked_ways)
del sys.modules["Foundation"]
if foundation:
    sys.modules["Foundation"] = foundation

# --- the permission steps: each one looks by itself if the switch is really on
opened, asked, answers, state = [], [], [], {}
real_sub, real_until, real_dialog, real_corner = M.subprocess, M.ask_until, M._dialog, M._corner
ALL3 = ["screen_recording", "accessibility", "input_monitoring"]


def pretend_user(text, buttons, done):
    """What a tester does at a pop-up: "flip" turns the switch on, the rest are buttons."""
    asked.append((text, buttons))
    what = answers.pop(0)
    if what.startswith("flip"):
        state[ALL3[sum(state.values())]] = True
        return "on" if done() else "never closed"
    return what


def guide(missing, *what):
    opened.clear(), asked.clear(), state.clear(), state.update({k: k not in missing for k in ALL3})
    answers[:] = what
    return M.permission_guide_real(missing, "GlassMacro")


M.subprocess = types.SimpleNamespace(Popen=lambda c, **k: opened.append(c), run=M.subprocess.run)
M.ask_until, M.allowed_now = pretend_user, lambda: dict(state)
M.FROZEN, sys_exe, sys.executable = True, sys.executable, "/Applications/GlassMacro.app/Contents/MacOS/GlassMacro"
ok = guide(ALL3, "flip", "flip", "flip")
check(ok is True and len(asked) == 3 and "Step 2 of 3" in asked[1][0] and M.control_page() in asked[1][0]
      and [c[1].rsplit("?")[1] for c in opened[:3]] == ["Privacy_ScreenCapture", "Privacy_Accessibility",
                                                        "Privacy_ListenEvent"],
      "three steps, each opens its page and goes on by itself", asked)
check(len(opened) == 4 and opened[3][-1].replace("\\", "/").endswith("/Applications/GlassMacro.app")
      and "--no-ask" not in opened[3], "then it opens GlassMacro again", opened[3:])
ok = guide(["input_monitoring"], "It's on", "It's on", "It's on", "flip")
check(ok is True and len(asked) == 4 and "still off" in asked[1][0] and "press +" in asked[1][0]
      and "Go on anyway" not in asked[1][1] and "Go on anyway" in asked[2][1] and len(opened) == 5,
      "'It's on' while macOS says no: it says so and stays, instead of opening again", asked)
ok = guide(["screen_recording"], "It's on", "It's on", "Go on anyway")
check(ok is True and "--no-ask" in opened[-1], "Go on anyway: opens again and doesn't ask", opened)
check(guide(ALL3, "Not now") is False and len(opened) == 1, "Not now: carries on without", opened)
check(guide(ALL3, "flip", "") is True and "--no-ask" in opened[-1], "one is on, then the pop-up is closed: opens "
      "again so that one counts, and doesn't ask", opened)
M.mac_version, real_version = (lambda: (27, 3)), M.mac_version
guide(ALL3, "flip", "It's on", "flip", "flip")
check("System & App Protection Override" in asked[1][0] and "pick Roblox" in asked[1][0]
      and "At Any Time" in asked[1][0] and "Roblox is in its list" in asked[2][0] and "Screen Recording" in asked[0][0]
      and "Input Monitoring" in asked[3][0] and opened[1][1].endswith("Privacy_Accessibility"),
      "macOS 27.3: the new page, only for Roblox", asked)
names = []
for v in ((26, 7), (27, 0), (27, 2), (27, 3)):
    M.mac_version = lambda v=v: v
    names.append(M.control_page())
check(names == ["Accessibility"] + ["Device Control and Data Access"] * 2 + ["System & App Protection Override"],
      "the page is called what this macOS calls it", names)
M.mac_version = real_version
M.platform, real_platform = types.SimpleNamespace(mac_ver=lambda: ("27.3.1", ("", "", ""), "arm64")), M.platform
check(M.mac_version() == (27, 3) and M.new_control_page(), "27.3.1 counts as 27.3", M.mac_version())
M.platform = real_platform
M.FROZEN, sys.executable, M.subprocess, M.ask_until = False, sys_exe, real_sub, real_until

# the pop-up itself (a small Python stands in for macOS's)
looks = []
M._corner = lambda text, buttons: [sys.executable, "-c", "raise SystemExit('no window')"]
M._dialog = lambda text, buttons: [sys.executable, "-c", "print('button returned:Not now')"]
check(M.ask_until("?", ["OK"], lambda: False, every=0.05) == "Not now", "no small window: Apple's own pop-up takes over")
M._corner = lambda text, buttons: [sys.executable, "-c", "print('button returned:It\\'s on')"]
check(M.ask_until("?", ["OK"], lambda: False, every=0.05) == "It's on", "the small window's answer counts, no second pop-up")
M._corner = lambda text, buttons: M._dialog(text, buttons)
M._dialog = lambda text, buttons: [sys.executable, "-c", "import time; time.sleep(30)"]
t = time.time()
check(M.ask_until("?", ["OK"], lambda: looks.append(1) or len(looks) > 2, every=0.05) == "on" and time.time() - t < 15,
      "the pop-up closes by itself when the switch is on")
M._dialog = lambda text, buttons: [sys.executable, "-c", "print('button returned:It\\'s on')"]
check(M.ask_until("?", ["OK"], lambda: False, every=0.05) == "It's on", "...or says which button you pressed")
M._dialog = lambda text, buttons: [sys.executable, "-c", "raise SystemExit(1)"]
check(M.ask_until("?", ["OK"], lambda: False, every=0.05) == "", "...or that it was closed")
M._dialog, M._corner = real_dialog, real_corner

# after an update: its own old switches go, once per version, and only for the app
ran, real_mac = [], M.IS_MAC
bundle = [M.BUNDLE]
sys.modules["Foundation"] = types.SimpleNamespace(NSBundle=types.SimpleNamespace(mainBundle=lambda: types.SimpleNamespace(
    bundleIdentifier=lambda: bundle[0])))
M.subprocess = types.SimpleNamespace(run=lambda c, **k: ran.append(c) or types.SimpleNamespace(
    stdout="Successfully reset", stderr="", returncode=0))
M.IS_MAC = True
M.clear_old_switches(ALL3)
check(not ran, "from Terminal: the switches are Terminal's, nothing is taken out", ran)
M.FROZEN = True
bundle[0] = "com.apple.Terminal"
M.clear_old_switches(ALL3)
check(not ran, "only ever GlassMacro's own switches", ran)
bundle[0] = M.BUNDLE
M.clear_old_switches(["screen_recording", "input_monitoring"])
check([c[1:] for c in ran] == [["reset", "ScreenCapture", M.BUNDLE], ["reset", "ListenEvent", M.BUNDLE]],
      "a new version takes out its old switches that don't work any more", ran)
M.clear_old_switches(ALL3)
check(len(ran) == 2, "...once per version", ran)
M.FROZEN, M.IS_MAC, M.subprocess = False, real_mac, real_sub
if foundation is None:
    sys.modules.pop("Foundation", None)
else:
    sys.modules["Foundation"] = foundation

# --- the window opens where it was last time (needs the screen's work area)
spot = types.SimpleNamespace(settings={"window": {"w": 900, "h": 600, "x": 200, "y": 90}})
check(gm.GlassMacro._saved_window(spot, 1) == (900, 600, 200, 90), "the window's place is kept",
      gm.GlassMacro._saved_window(spot, 1))
spot.settings["window"]["x"] = 5000
check(gm.GlassMacro._saved_window(spot, 1) is None, "...but not when it would be off the screen")

# --- where presses and moves go in, and Roblox on another Space
def pretend_quartz(allowed, windows=()):
    posted = []

    def listed(how, _none):
        return [w for w in windows if how & 1 == 0 or w.get("kCGWindowIsOnscreen")]
    q = types.SimpleNamespace(
        kCGHIDEventTap=0, kCGSessionEventTap=1, kCGEventMouseMoved=5, kCGMouseButtonLeft=0, kCGMouseEventDeltaX=4,
        kCGMouseEventDeltaY=5, kCGEventLeftMouseDown=1, kCGEventLeftMouseUp=2, kCGEventRightMouseDown=3,
        kCGEventRightMouseUp=4, kCGMouseButtonRight=1, kCGMouseEventClickState=1, kCGScrollEventUnitLine=1,
        kCGWindowListOptionAll=0, kCGWindowListOptionOnScreenOnly=1, kCGWindowListExcludeDesktopElements=16,
        kCGNullWindowID=0, CGPreflightPostEventAccess=lambda: allowed, CGWindowListCopyWindowInfo=listed,
        CGEventCreateMouseEvent=lambda *a: "mouse", CGEventCreateKeyboardEvent=lambda *a: "key",
        CGEventCreateScrollWheelEvent=lambda *a: "wheel", CGEventSetIntegerValueField=lambda *a: None,
        CGEventSetFlags=lambda *a: None, CGEventKeyboardSetUnicodeString=lambda *a: None,
        CGEventPost=lambda tap, ev: posted.append((tap, ev)))
    b = M.MacBackend.__new__(M.MacBackend)
    b.Q, b._frac, b._went, b._buttons, b._mods = q, [0.0, 0.0], (0.0, 0.0, -9.0), set(), set()
    b._wins, b._away, b._roblox_pid = (-9.0, []), (-9.0, []), None
    b.scale, b.points, b.cursor_points = lambda: 2.0, lambda: (1440, 900), lambda: (100.0, 100.0)
    return b, posted


for allowed, level, what in ((True, 0, "may control the whole Mac: the HID level, like before"),
                             (False, 1, "may only control Roblox (27.3): one level lower, at the session")):
    b, posted = pretend_quartz(allowed)
    b.move_rel_pixels(40, 0), b.move_abs_pixels(200, 200), b.button("left", True), b.button("left", False)
    b.wheel(-1), b.key(13, True), b.key(13, False), b.type_unicode("a")
    check(len(posted) == 9 and {t for t, _e in posted} == {level}, what, posted)
win = {"kCGWindowOwnerName": "Roblox", "kCGWindowLayer": 0, "kCGWindowNumber": 7, "kCGWindowOwnerPID": 70,
       "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 1440, "Height": 900}}
real_B = M.B
for shown, hidden, what in ((True, 0, "Roblox on screen"), (False, 1, "Roblox on another Space")):
    M.B = pretend_quartz(True, [dict(win, kCGWindowIsOnscreen=shown)])[0]
    M.B.front_pid = lambda: 70 if shown else 1
    check(M._roblox_ids() == [7] and M._is_iconic(7) == hidden and (M._foreground() == 7) == shown
          and bool(gm.roblox_hwnd()) and gm.focused() == shown, what + ": it's open"
          + ("" if shown else ", just not in front - so it isn't restarted"), (M._roblox_ids(), M._is_iconic(7)))
M.B = pretend_quartz(True, [dict(win, kCGWindowAlpha=0), dict(win, kCGWindowBounds={"Width": 90, "Height": 40}),
                            dict(win, kCGWindowBounds={"Width": 500, "Height": 500})])[0]
check(M._roblox_ids() == [] and not gm.roblox_hwnd(), "only invisible or tiny windows: no window, like before")
M.B = real_B
asked.clear()
M.ask = lambda text, buttons: (asked.append((text, buttons)), "OK")[1]
M.QUIET, M.mac_version = False, lambda: (27, 3)
M.input_blocked()
check(len(asked) == 1 and "At Any Time" in asked[0][0] and "System & App Protection Override" in asked[0][0],
      "nothing arrives in Roblox: it says what to check", asked)
M.QUIET, M.mac_version = True, real_version

# --- Mac words
T = M.mac_text
for old, new in (
        ("Windows is at 200%, too much for this screen. Lower it in Settings › System › Display › Scale - this clears "
         "by itself.", "More Space in System Settings › Displays"),
        ("Roblox was in a window · pressed F11.", "made it full screen"),
        ("Press F11 in Roblox · clicks can miss in a window.", "Press the green button on Roblox's window ·"),
        ("Copied your info and log · paste them into the bug report with Ctrl+V", "Cmd+V"),
        ("Taught on this PC", "this Mac"), ("Update checks are off.", "Discord"),
        ("Reads your screen size, its shape and Windows scaling and applies them", "display scaling")):
    got = T(old)
    check(new in got and "Windows" not in got and "Ctrl" not in got, f"words: {got[:70]}", got)
check(T("Home") == "Home" and T("Launch windows") == "Launch windows" and T(None) is None, "other words stay")

# --- the whole app on the pretend Mac: no text says Windows
app = gm.GlassMacro()
app.withdraw()
app.attributes("-alpha", 0.0)
M.mac_window(app)
for key in list(app._pages):
    app._show_page(key, remember=False)
    app.update()
texts = []


def walk(w):
    for c in w.winfo_children():
        try:
            texts.append(str(c.cget("text")))
        except Exception:
            pass
        walk(c)


walk(app)
odd = sorted({t for t in texts if any(x in t for x in ("Windows", "Ctrl+V", "F11", ".exe", "this PC", "your PC"))})
check(len(texts) > 150 and not odd, f"{len(texts)} texts in the app, none for Windows only", odd)
app._paint_upd(None)
check("Discord" in app.lbl_upd.cget("text"), "About: says where new Mac versions come from", app.lbl_upd.cget("text"))
url = []
M.mlog_real, M.mlog = M.mlog, lambda m, once=None: url.append(m)
app._report_bug()
M.mlog = M.mlog_real
check(any("Cmd%2BV" in u for u in url) and not any("Ctrl%2BV" in u for u in url), "bug report says Cmd+V", url)

# --- the zip: no name, no webhook link
home = os.path.expanduser("~")
hook = "https://discord.com/api/webhooks/" + "1" * 18 + "/abc"
with open(os.path.join(M.DATA, "log.txt"), "a", encoding="utf-8") as fh:
    fh.write(f"saved {home}/x.png and /Users/{os.path.basename(home)}/y {hook}\n")
with open(os.path.join(M.DATA, "settings.json"), "w", encoding="utf-8") as fh:
    fh.write('{"webhook": "%s"}' % hook)
z = zipfile.ZipFile(M.make_zip(gm))
text = "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith((".txt", ".json")))
check("log.txt" in z.namelist() and "settings.json" in z.namelist() and hook not in text
      and "/Users/" + os.path.basename(home) not in text and home not in text,
      "the tester's zip: no name and no webhook link in it")

# --- only the readers for this Mac's own languages (all 30 took 8 s after every pick)
def readers(*mine):
    M.B.my_languages = lambda: list(mine)
    gm._AUTO.pop("more", None)
    return [t for t, _e in gm.ocr_engines_more()]


got = [readers("en-US"), readers("ru-US", "en-US"), readers("zh-Hant-TW"), readers("zh-CN"), readers("de-DE", "ja-JP")]
check(got == [[], ["ru-RU"], ["zh-Hant"], ["zh-Hans"], ["ja-JP"]], "extra readers: only this Mac's own languages", got)
readers("en-US")
M.B.calls.clear()
gm.read_held(gm.np.zeros((1080, 1920, 3), gm.np.uint8), 1.0)
reads = [c for c in M.B.calls if c[0] == "ocr"]
check(0 < len(reads) <= 2, f"the check of what you're holding: {len(reads)} reads on an English Mac", reads)

# --- a picker that opened during a slow look: the saved setup picks it, no second AI read
real_find, real_hint, looked = gm.find_random, gm.picker_hint, []
gm.picker_hint = lambda *a: looked.append(1) or False
me = types.SimpleNamespace(cal={}, tile=None, threshold=lambda: 0.82, _grab_both=lambda: (None, None))
gm.find_random = lambda *a, **k: (0.99, (632, 484))
one = gm.GlassMacro._ai_peek(me, print), len(looked)
gm.find_random = lambda *a, **k: (0.30, None)
two = gm.GlassMacro._ai_peek(me, print), len(looked)
gm.find_random, gm.picker_hint = real_find, real_hint
check(one == (True, 0) and two == (False, 1), "a picker that just opened doesn't need the AI again", (one, two))

# --- never a shot into a picker that opened since the last look
rng, real_gray = gm.np.random.default_rng(5), gm.grab_gray
game = rng.integers(0, 255, (1080, 1920), gm.np.uint8)
tile = rng.integers(0, 255, (60, 60), gm.np.uint8)
menu = game.copy()
menu[450:510, 600:660] = tile
cal = {"anchor_offset": (30, 34)}
shots = lambda: sum(1 for c in M.B.calls if c[0] == "button")
found = gm.find_random(cal, tile, 0.82, menu)
gm.grab_gray = lambda *a, **k: menu
M.B.calls.clear()
gm.click_here()
into_menu = shots()
gm.grab_gray = lambda *a, **k: game
gm.click_here()
gm.grab_gray = real_gray
check(found[1] == (630, 484) and into_menu == 0 and shots() == 2, "no shot into a picker that just opened",
      (found, into_menu, shots()))

# --- the mouse, on a pretend Quartz that is slow to move the pointer
posts, where = [], [100.0, 100.0]
P = lambda x, y: types.SimpleNamespace(x=x, y=y)
Q = types.SimpleNamespace(
    kCGEventMouseMoved=5, kCGEventLeftMouseDragged=6, kCGEventRightMouseDragged=7, kCGMouseButtonLeft=0,
    kCGMouseEventDeltaX=4, kCGMouseEventDeltaY=5, kCGHIDEventTap=0, kCGScrollEventUnitLine=1,
    CGEventCreate=lambda x: None, CGEventGetLocation=lambda e: P(*where),
    CGEventCreateMouseEvent=lambda src, kind, pos, b: {"kind": kind, "pos": pos},
    CGEventSetIntegerValueField=lambda e, k, v: e.__setitem__(k, v),
    CGEventCreateScrollWheelEvent=lambda s, u, n, v: {"wheel": v}, CGEventPost=lambda tap, e: posts.append(e),
    CGPreflightPostEventAccess=lambda: True)
mac = object.__new__(M.MacBackend)
mac.Q, mac._frac, mac._went, mac._buttons = Q, [0.0, 0.0], (0.0, 0.0, -9.0), set()
mac.scale, mac.points = (lambda: 2.0), (lambda: (1440, 900))
# its own clock, 1 ms a move: a busy Mac can take longer than the 8 ms by itself
real_time, tick = M.time, [50.0]
def slow_clock():
    tick[0] += 0.001
    return tick[0]
M.time = types.SimpleNamespace(monotonic=slow_clock, time=real_time.time, sleep=real_time.sleep)
for _ in range(10):
    mac.move_rel_pixels(20, 0)
M.time = real_time
check(posts[-1]["pos"] == (200.0, 100.0) and sum(p[4] for p in posts) == 100,
      "ten quick moves while the pointer lags: none is lost", posts[-1])
time.sleep(0.02)
posts.clear()
mac.move_rel_pixels(1, 0)
check(posts[0]["pos"] == (101.0, 100.0) and posts[0][4] == 1, "one Retina pixel moves a whole point", posts)
posts.clear()
mac.move_rel_pixels(-1, 0)
check(posts[0]["pos"] == (100.0, 100.0) and posts[0][4] == -1, "...and straight back", posts)
mac.wheel(-1)
check(posts[-1] == {"wheel": -3}, "a wheel notch is 3 lines", posts[-1])

# --- the pretend Rivals and its checker (what GitHub's Mac runs)
import json                                                  # noqa: E402
import subprocess                                            # noqa: E402
import pretend_rivals as R                                   # noqa: E402


def play(first, folder=tempfile.mkdtemp()):
    """Three loadouts, clicking tile `first` in the first tab. The checker's answer."""
    game, log = R.Game(1.0), [{"t": 0, "kind": "size", "w": 1280, "h": 720, "screen": [1920, 1080]},
                              {"t": 1, "kind": "size", "w": 1920, "h": 1080, "screen": [1920, 1080]}]
    for i in range(3):
        game.tab, game.slots = 0, [None] * 4
        log += [{"t": 10 * i, "kind": "key", "key": "space"}, {"t": 10 * i, "kind": "click", "hit": "game"},
                {"t": 10 * i + 1, "kind": "picker"}]
        for n in (first, 0, 0, 0):
            x, y = R.at(n)
            log.append({"t": 10 * i + 2, "kind": "click", "hit": game.press(x + 3, y - 2)})
    path = os.path.join(folder, "p.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(e) + "\n" for e in log)
    r = subprocess.run([sys.executable, os.path.join(HERE, "check_play.py"), path], capture_output=True, text=True)
    return r.returncode, r.stdout, game


code, out, game = play(R.LAUNCHER)
check(code == 0 and "ALL GOOD" in out and game.tab is None, "pretend Rivals: right picks pass its check", out)
code, out, _ = play(3)
check(code == 1 and "FAIL  Grenade Launcher first" in out, "...and wrong picks don't", out)
game.tab = 0
check(game.picture().size == (1920, 1080), "...and it draws its picker")

app.destroy()
print("ALL GOOD" if not fails else f"{fails} FAILED")
sys.stdout.flush()
os._exit(1 if fails else 0)
