"""Check 1.3's better AI:

  * it checks every pick: a few seconds after the loadout went in it reads
    the weapon name over the hotbar. Not the Grenade Launcher: it presses 1,
    reads again, and if it's still wrong the AI reads the next weapon picker
    before anything is clicked (and fixes the setup if it points elsewhere).
  * any language: English text recognition first, accents and look-alike
    letters read as plain a-z, and "Random" / "Grenade Launcher" known in
    other languages.
  * a faster first pick: the second look is a quick picture check, and the
    words the quick look read aren't read again.

    .venv-build\\Scripts\\python.exe test_ai_checks.py

The REAL run loop runs here with a fake clock; every click, key press and
screen grab is replaced - nothing is typed, clicked or sent. Sandboxed like
test_ai_default.py. Needs the winrt packages and test_screens/ (local only).
"""
import glob
import os
import sys
import tempfile
import threading
import time

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_aichk_")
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


TS = os.path.join(HERE, "test_screens")
LAYOUTS = os.path.join(TS, "layouts")
PIC = cv2.imread(os.path.join(LAYOUTS, "5_picker_1920x1080_full.png"))
STALLS = sorted(glob.glob(os.path.join(TS, "stalls", "*.png")))
WILDCAT = cv2.imread(os.path.join(TS, "held", "wildcat.png"))
FISTS = cv2.imread(os.path.join(TS, "held", "fists.png"))
# real in-game shots holding a Knife (1920x1009, windowed). wildcat and fists
# are SPECTATE shots: the name there is the watched player's weapon
KNIFE = cv2.imread(os.path.join(TS, "held", "knife.png"))
KNIFE_WON = cv2.imread(os.path.join(TS, "held", "knife_won.png"))
GREEN_PAD = cv2.imread(os.path.join(TS, "play", "hub_green_pad.png"))
RANDOM, LAUNCHER = (637, 480), (1271, 480)
if (G.ocr_engine() is None or PIC is None or not STALLS or WILDCAT is None
        or FISTS is None or KNIFE is None or KNIFE_WON is None
        or GREEN_PAD is None):
    print("skip  needs Windows text recognition and test_screens/ "
          "(layouts, stalls, held)")
    sys.exit(0)


def img(path):
    if path.endswith(".webp"):
        return cv2.cvtColor(np.array(Image.open(path).convert("RGB")),
                            cv2.COLOR_RGB2BGR)
    return cv2.imread(path)


# ---- reading what's in your hands, on real screens -------------------------
for f in STALLS:
    what, name = G.read_held(cv2.imread(f), s=1.0)
    check(what == "launcher",
          f"in game, {os.path.basename(f)}: the Grenade Launcher ({name!r})")
for pic, want, where in ((WILDCAT, "Wildcat", "spectating someone"),
                         (FISTS, "Fists", "spectating someone"),
                         (KNIFE, "Knife", "in game"),
                         (KNIFE_WON, "Knife", "in game, round won,")):
    what, name = G.read_held(pic, s=1.0)
    check(what == "other" and G._like(name, want.lower()) >= 0.7,
          f"{where} holding {want}: another weapon ({what}, {name!r})")
NOT_HELD = (glob.glob(os.path.join(TS, "death_*.png"))
            + [os.path.join(TS, "respawn_death_screen.webp")]
            + glob.glob(os.path.join(LAYOUTS, "5_picker_*.png"))
            + glob.glob(os.path.join(LAYOUTS, "1_hub_*.png"))
            + glob.glob(os.path.join(TS, "hub_*.png"))
            + glob.glob(os.path.join(TS, "reconnect_*.png")))
wrong = [os.path.basename(f) for f in NOT_HELD
         if G.read_held(img(f), s=1.0)[0] == "other"]
check(not wrong, f"death screens, pickers, hubs, dialogs: never 'another "
      f"weapon' ({len(NOT_HELD)} screens; {wrong or 'none'})")
check(G.read_held(np.zeros((1080, 1920, 3), np.uint8), s=1.0)[0] is None,
      "a black screen: nothing read, nothing decided")

# ---- names, in any language ------------------------------------------------
check(G._letters("Aléatoire") == "aleatoire"
      and G._letters("Zufällig") == "zufallig",
      "accents read as plain letters")
cyr = "Rаndоm"                 # Cyrillic a and o
check(G._like(cyr, "random") >= 0.8,
      "a Russian text reader's look-alike letters still read as Random")
for t in ("Grenade Launcher", "Grenaaed.un?her", "reWade Launcher",
          "tade Launcher", "Lanzagranadas", "Granatwerfer",
          "Lance-grenades"):
    check(G.held_name_is(t) == "launcher", f"held name {t!r}: the launcher")
check(G.held_name_is("Grenade L") is None,
      "a cut-off 'Grenade L' is too close to call - never 'another weapon'")
RIVALS = ("Permafrost,Energy Rifle,Flamethrower,Minigun,Paintball Gun,"
          "Assault Rifle,Bow,Burst Rifle,Crossbow,Gunblade,RPG,Shotgun,"
          "Sniper,Wildcat,Handgun,Revolver,Shorty,Uzi,Exogun,Flare Gun,"
          "Daggers,Energy Pistols,Slingshot,Spray,Fists,Knife,Katana,Scythe,"
          "Chainsaw,Trowel,Battle Axe,Grenade,Molotov,Flashbang,"
          "Smoke Grenade,Freeze Ray,Medkit,Subspace Tripmine,War Horn,"
          "Satchel,Jump Pad,Distortion,Warper").split(",")
bad = [t for t in RIVALS if G.held_name_is(t) != "other"]
check(not bad, f"every other Rivals weapon ({len(RIVALS)}) reads as another "
      f"weapon, Grenade and Smoke Grenade too ({bad or 'all right'})")
for t, w, ok in (("Random", 105, True), ("Random", 80, True),
                 ("random", 52, False), ("Aleatorio", 157, True),
                 ("Aleatorio", 70, False), ("Zufällig", 140, True),
                 ("Ready", 105, False)):
    check(G.is_random_label(t, w) == ok,
          f"{t!r} {w}px wide is {'' if ok else 'not '}the Random tile's "
          f"name")
eng = G.ocr_engine()
src = open(os.path.join(HERE, "glassmacro.py"), encoding="utf-8").read()
check(src.index("try_create_from_language") <
      src.index("try_create_from_user_profile_languages"),
      "English text recognition is tried before the PC's own language")
check(eng.recognizer_language.language_tag.lower().startswith("en"),
      f"...and on this PC it's English "
      f"({eng.recognizer_language.language_tag})")

# a picker in Spanish / German: the English names swapped for the words
gray = G._virt(cv2.cvtColor(PIC, cv2.COLOR_BGR2GRAY))
WORDS = G.read_words(PIC)


def translated(rand, gl):
    out, parts = [], {}
    for t, x, y, w, h, key in WORDS:
        low = G._letters(t)
        if G.is_random_label(t, w):
            grow = len(rand) / 6.0
            out.append((rand, x - w * (grow - 1) / 2, y, w * grow, h, key))
        elif low in ("grenade", "launcher"):
            parts.setdefault(key, []).append((x, y, w, h))
        else:
            out.append((t, x, y, w, h, key))
    for key, ps in parts.items():
        if len(ps) == 2:
            x0 = min(p[0] for p in ps)
            x1 = max(p[0] + p[2] for p in ps)
            out.append((gl, x0, min(p[1] for p in ps), x1 - x0,
                        max(p[3] for p in ps), key))
    return out


for lang, rand, gl in (("Spanish", "Aleatorio", "Lanzagranadas"),
                       ("German", "Zufällig", "Granatwerfer"),
                       ("French", "Aléatoire", "Lance-grenades")):
    words = translated(rand, gl)
    left = [t for t, *_ in words if G._letters(t) in ("random", "grenade",
                                                       "launcher")]
    res = G._find_in(gray, words)
    check(not left and off(res["random"], RANDOM) <= 8
          and off(res["launcher"], LAUNCHER) <= 12,
          f"a picker in {lang} ({rand} / {gl}): Random {res['random']}, "
          f"launcher {res['launcher']}")
HUBG = G._virt(cv2.cvtColor(cv2.imread(os.path.join(
    LAYOUTS, "1_hub_1920x1080_full.png")), cv2.COLOR_BGR2GRAY))
res = G._find_in(HUBG, [("Aleatorio", 560, 520, 157, 20, (170, 0))])
check(res["random"] is None,
      "a word in another language with no Random picture above it is not "
      "taken for the tile")

# ---- the app, sandboxed, with a fake clock and fake input ------------------
SCREEN = {"img": PIC}
G.ImageGrab.grab = lambda *a, **k: Image.fromarray(SCREEN["img"][:, :, ::-1])


class FakeTime:
    """time for glassmacro: sleeps move a fake clock instead of waiting."""
    def __init__(self):
        self.off = 0.0

    def time(self):
        return time.time() + self.off

    def sleep(self, s):
        if threading.current_thread() is threading.main_thread():
            self.off += max(0.0, s)
        else:
            time.sleep(s)

    def __getattr__(self, name):
        return getattr(time, name)


G.time = FakeTime()
CLICKS, KEYS, LOOPS = [], [], {"n": 0, "limit": 400}


def fake_click(x, y, settle=0.0, move_settle=None, **_k):
    CLICKS.append((int(x), int(y)))
    return True


def fake_space():
    LOOPS["n"] += 1
    if LOOPS["n"] >= LOOPS["limit"]:
        app.running = False               # safety net


G.click = fake_click
G.tap_space = fake_space
G.tap_key = lambda scan: KEYS.append(scan)
G.click_here = lambda *a, **k: CLICKS.append("fire")
G.focused = lambda: True
G.at_hub = lambda: False
G.find_reconnect = lambda: None
G.read_notice = lambda *a, **k: None     # (test_ban_safety.py checks this)
REAL_JOIN = G.find_join_button
G.find_join_button = lambda: None
G.bring_roblox_front = lambda: False
SHOTS = []
G.save_event_shot = lambda tag, pos=None: SHOTS.append(tag) or f"x_{tag}.png"

app = G.GlassMacro()
app.withdraw()
app.update()
real_ui = app._ui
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


def logged(part):
    return any(part in m for m in LOGS)


def save_setup(launcher_at=None):
    res = G.find_setup(PIC)
    g = launcher_at or res["launcher"]
    app._save_weapon_setup(gray, [res["random"], g, res["slot"]], auto=True,
                           in_run=True)


# ---- the check itself, one read at a time ---------------------------------
READS = []
real_read_held = G.read_held
G.read_held = lambda bgr, s=None: READS.pop(0) if READS else (None, "")


def run_check(reads, shots=False):
    READS[:] = list(reads)
    LOGS.clear()
    KEYS.clear()
    SHOTS.clear()
    app.running = True
    app._recheck_pick = False
    (app.sw_shots.select if shots else app.sw_shots.deselect)()
    held, n = app._held_start(), 0
    while held is not None and n < 40:
        G.time.sleep(max(0.0, held["due"] - G.time.time()))
        held = app._held_check(held, LOGS.append)
        n += 1
    app.running = False
    return n


app._held_wrong = 0
run_check([("launcher", "Grenade Launcher")])
check(logged("the Grenade Launcher is in your hands") and not KEYS
      and not app._recheck_pick,
      "the launcher read: says so, presses nothing")
run_check([("other", "Fists"), ("launcher", "Grenade Launcher")])
check(KEYS == [G.SCAN_1] and logged("you were holding Fists - pressed 1, "
                                    "the Grenade Launcher is out now"),
      "holding Fists: presses 1 once, then the launcher is out")
run_check([("other", "Minigun"), ("other", "Minigun")], shots=True)
check(KEYS == [G.SCAN_1] and logged("NOTE: AI check: holding Minigun")
      and app._recheck_pick and SHOTS == ["wrongweapon"]
      and app._held_wrong == 1,
      "still the Minigun after 1: says so, saves a picture, and the AI "
      "checks the next picker")
run_check([("other", "Minigun"), ("other", "Minigun")])
check(SHOTS == [] and logged("NOTE: AI check"),
      "...with Screenshots off, no picture")
app._held_wrong = 0
n = run_check([])
check(not KEYS and not LOGS and 5 <= n <= 20,
      f"nothing readable: tries every {G.HELD_AGAIN:.0f}s for "
      f"{G.HELD_FOR:.0f}s, then lets it be ({n} reads, no keys, no log)")
G.focused = lambda: False
run_check([("other", "Fists")])
G.focused = lambda: True
check(not KEYS, "Roblox not in front: no key pressed")
app._held_wrong = 0
for _ in range(G.HELD_GIVE_UP):
    run_check([("other", "Swashbuckler"), ("other", "Swashbuckler")])
check(logged("stopped checking for this run")
      and app._held_wrong == G.HELD_GIVE_UP,
      f"wrong {G.HELD_GIVE_UP} times in a row: stops checking for the run")
check("self._held_wrong < HELD_GIVE_UP" in src
      and "self._held_wrong = 0\n        self._recheck_pick = False" in src,
      "...a run doesn't arm the check after that, and Start resets it")

# ---- the next pick after a wrong weapon: the AI reads the picker first -----
app.running = True
SCREEN["img"] = PIC
save_setup((LAUNCHER[0] - 158, LAUNCHER[1]))   # the setup points at Flamethrower
app.cal, app.tile = G.load_cal()
LOGS.clear()
CLICKS.clear()
app._recheck_pick = True
ok = app._pick(RANDOM)
check(ok and logged("AI check: the Grenade Launcher is at")
      and off(CLICKS[0], LAUNCHER) <= 12
      and off(tuple(app.cal["gl_offset"]), (634, 0)) <= 12
      and not app._recheck_pick,
      f"setup pointed at Flamethrower: the AI reads the picker, clicks the "
      f"launcher at {CLICKS[0]} and fixes the setup "
      f"(launcher now {app.cal['gl_offset']} from Random)")
LOGS.clear()
CLICKS.clear()
app._recheck_pick = True
made = app.cal.get("made")
app._held_wrong = 1
ok = app._pick(RANDOM)
check(ok and logged("the setup still points at the Grenade Launcher")
      and off(CLICKS[0], LAUNCHER) <= 12 and app.cal.get("made") == made,
      "setup right: says so, picks, saves nothing")
check(app._held_wrong >= G.HELD_GIVE_UP,
      "...and stops checking hands for the run (a skin's name isn't a wrong "
      "weapon, so no more warnings)")
app._held_wrong = 0
real_recheck = app._ai_recheck
app._ai_recheck = lambda pos, spot: None
LOGS.clear()
CLICKS.clear()
app._recheck_pick = True
ok = app._pick(RANDOM)
app._ai_recheck = real_recheck
check(ok and logged("couldn't read this picker - kept the setup")
      and off(CLICKS[0], LAUNCHER) <= 12,
      "picker unreadable: keeps the setup and picks as usual")
LOGS.clear()
CLICKS.clear()
ok = app._pick(RANDOM)
check(ok and not logged("AI check"), "a normal pick: no AI check")
app.running = False

# ---- the real run loop: pick, then the check reads the screen -------------
G.read_held = real_read_held
n_rand = app.randoms()
AFTER = {"img": None}


def pick_then_play(x, y, settle=0.0, move_settle=None, **_k):
    CLICKS.append((int(x), int(y)))
    if len(CLICKS) >= 1 + n_rand:
        SCREEN["img"] = AFTER["img"]       # the picker closes: in game
    return True


def stop_after_check():
    LOOPS["n"] += 1
    if LOOPS["n"] >= LOOPS["limit"] or logged("AI check"):
        app.running = False


def start_run(after, first=None):
    LOGS.clear()
    CLICKS.clear()
    KEYS.clear()
    LOOPS["n"] = 0
    LOOPS["limit"] = 120
    SCREEN["img"] = PIC if first is None else first
    AFTER["img"] = after
    app._run_worker = lambda: None
    app.toggle_run()
    del app._run_worker
    if app.running:
        app._run_worker()
    app.running = False


G.click = pick_then_play
G.tap_space = stop_after_check
G.ui_growth = lambda *a, **k: 1.0
save_setup()
app.cal, app.tile = G.load_cal()
start_run(cv2.imread(STALLS[1]))
check(logged("done, back to jumping")
      and logged("the Grenade Launcher is in your hands") and not KEYS,
      "a real run: picks, then reads the Grenade Launcher in your hands")
i = next((n for n, m in enumerate(LOGS) if "AI check" in m), None)
check(i is not None and LOGS.index("  done, back to jumping") < i,
      "...the check comes after the pick")
start_run(KNIFE)
check(KEYS == [G.SCAN_1] and logged("NOTE: AI check: holding Kn")
      and app._recheck_pick,
      "a real run holding a Knife: presses 1, says so, the AI checks "
      "the next picker")
G.find_join_button = REAL_JOIN        # the screen really shows Join
start_run(WILDCAT)
G.find_join_button = lambda: None
check(not KEYS and not logged("NOTE") and not app._recheck_pick,
      "a real run that lands in spectate: the name there is the watched "
      "player's weapon - no key, no warning")

# the menu takes a moment to slide away after the last click: the loop still
# sees the picker once or twice. That must not cancel the pick's check.
real_find_random = G.find_random
LINGER = {"left": 0, "img": None}


def pick_then_linger(x, y, settle=0.0, move_settle=None, **_k):
    CLICKS.append((int(x), int(y)))
    if len(CLICKS) >= 1 + n_rand:
        LINGER["left"] = 2                 # seen twice more, then gone
    return True


def find_random_linger(*a, **k):
    if CLICKS and LINGER["left"] == 0 and len(CLICKS) >= 1 + n_rand:
        SCREEN["img"] = AFTER["img"]
    res = real_find_random(*a, **k)
    if LINGER["left"] > 0:
        LINGER["left"] -= 1
    return res


G.click, G.find_random = pick_then_linger, find_random_linger
start_run(cv2.imread(STALLS[1]))
check(sum("choosing loadout" in m for m in LOGS) == 1
      and logged("the Grenade Launcher is in your hands"),
      "a menu still sliding away after the pick doesn't cancel the check")
G.click, G.find_random = pick_then_play, real_find_random
check(app.STATUS_RULES and any("AI check: holding" in r[0]
                               for r in app.STATUS_RULES)
      and any("AI check: holding" in r[0] for r in app.FEED_RULES),
      "the wrong weapon shows on Home and in Recent activity")

# ---- a faster first pick -----------------------------------------------------
G.click = fake_click
G.tap_space = fake_space
SCREEN["img"] = PIC
first = G.find_setup(PIC)
check(app._ai_still(first) is True,
      "the quick second look: Random's picture is still there")
SCREEN["img"] = np.roll(PIC, 24, axis=1)
check(app._ai_still(first) is False, "...and it notices a menu still moving")
named = dict(first, how=dict(first["how"], random="name"))
check(app._ai_still(named) is None,
      "...a Random read by its name alone gets the full second look")
SCREEN["img"] = PIC
for p in (G.CAL_PATH, G.TEMPLATE_PATH, G.GL_TEMPLATE_PATH):
    if os.path.exists(p):
        os.remove(p)
app.cal, app.tile = None, None
app._ai_learn = True
CALLS = {"setup": 0, "pass170": 0}
real_find, real_words = G.find_setup, G.read_words


def count_find(*a, **k):
    CALLS["setup"] += 1
    return real_find(*a, **k)


def count_words(bgr, passes=G.AUTO_PASSES):
    CALLS["pass170"] += 170 in passes
    return real_words(bgr, passes)


G.find_setup, G.read_words = count_find, count_words
state = {"at": 0.0, "told": 0.0, "peek": 0.0, "last": False}
t0 = time.perf_counter()
got = app._ai_look(state, LOGS.append)
took = time.perf_counter() - t0
G.find_setup, G.read_words = real_find, real_words
check(got is True and CALLS["setup"] == 1 and CALLS["pass170"] == 1,
      f"the first picker: read once, not twice ({CALLS['setup']} full read, "
      f"{CALLS['pass170']} read of the first pass) in {took:.2f}s plus the "
      f"{G.AI_QUICK_GAP}s wait")
check(app._ready() and off(tuple(app.cal["gl_offset"]), (634, 0)) <= 12,
      "...and the setup it saved is right")
check(G.AI_LOOK_EVERY <= 0.4, f"it looks for the picker every "
      f"{G.AI_LOOK_EVERY}s (was 0.8)")

# ---- the picker on other tabs (real shots, 2026-09-27/28) ------------------
TABS = os.path.join(TS, "tabs")
for n in ("secondary", "melee", "utility"):
    r = G.find_setup(cv2.imread(os.path.join(TABS, n + ".png")))
    check(r["random"] is not None and r["launcher"] is None,
          f"the picker on the {n} tab: Random, and no Grenade Launcher "
          f"({r['short']!r})")
for n, want in (("weapons_docks", (1271, 480)), ("weapons_event", (641, 630))):
    r = G.find_setup(cv2.imread(os.path.join(TABS, n + ".png")))
    check(off(r["launcher"], want) <= 12,
          f"the weapons tab ({n}): the launcher at {r['launcher']}")
# the utility "Grenade" landed between two tiles only by luck. Moved onto a
# grid column it must still not pass for the launcher
UT = cv2.imread(os.path.join(TABS, "utility.png"))
uw = G.read_words(UT)
ug = G._virt(cv2.cvtColor(UT, cv2.COLOR_BGR2GRAY))
base = G._find_in(ug, uw)
pitch = G.AUTO_PITCH * base["scale"]
moved = [(t, x - 0.5 * pitch, y, w, h, k) if G._letters(t) == "grenade"
         else (t, x, y, w, h, k) for t, x, y, w, h, k in uw]
check(G._find_in(ug, moved)["launcher"] is None,
      "the utility Grenade, even right on a grid column, isn't the launcher")
real_gw = G.GRENADE_WORDS
G.GRENADE_WORDS = ("zzzz",)
check(G._find_in(ug, moved)["launcher"] is not None,
      "...(without that rule it WOULD have been clicked as the launcher)")
G.GRENADE_WORDS = real_gw

# the AI's first look lands on another tab: it clicks the first loadout slot
SEC = cv2.imread(os.path.join(TABS, "secondary.png"))
WDK = cv2.imread(os.path.join(TABS, "weapons_docks.png"))


def tab_click(x, y, settle=0.0, move_settle=None, **_k):
    CLICKS.append((int(x), int(y)))
    if off((x, y), (800, 340)) <= 20:
        SCREEN["img"] = WDK                # the slot shows the weapons tab
    return True


for p in (G.CAL_PATH, G.TEMPLATE_PATH, G.GL_TEMPLATE_PATH):
    if os.path.exists(p):
        os.remove(p)
app.cal, app.tile = None, None
app._ai_learn = True
app.running = True
G.click = tab_click
CLICKS.clear()
LOGS.clear()
SCREEN["img"] = SEC
state = {"at": 0.0, "told": 0.0, "peek": 0.0, "last": False}
first = app._ai_look(state, LOGS.append)
second = app._ai_look(state, LOGS.append)
check(first is None and len(CLICKS) == 1 and off(CLICKS[0], (800, 340)) <= 20
      and second is True and app._ready()
      and off(tuple(app.cal["gl_offset"]), (634, 0)) <= 12,
      f"picker open on the secondary tab: the AI clicks the first loadout "
      f"slot {CLICKS[:1]}, reads the weapons tab and learns it")
SCREEN["img"] = SEC
state = {"at": 0.0, "told": 0.0, "peek": 0.0, "last": False,
         "tabbed": G.time.time()}
CLICKS.clear()
app._ai_look(state, LOGS.append)
check(not CLICKS, f"...at most one such click per {G.AI_TAB_GAP:.0f}s")
G.click = fake_click
app.running = False
SCREEN["img"] = PIC

# an event moves the grid: the saved Random picture stops matching (a real
# event picker: 0.66). A quick glance with the built-in picture calls the AI
# within seconds - it used to wait 2 minutes, firing into the open menu
EVT = cv2.imread(os.path.join(TABS, "weapons_event.png"))
save_setup()
app.cal, app.tile = G.load_cal()
SCREEN["img"] = EVT
sc, at = G.find_random(app.cal, app.tile, app.threshold())
check(at is None, f"the event picker: the saved picture misses it ({sc:.2f})")
G.click = pick_then_play
G.tap_space = stop_after_check
t_start = G.time.time()
start_run(cv2.imread(STALLS[1]), first=EVT)
took = G.time.time() - t_start
PICKS = [c for c in CLICKS if isinstance(c, tuple)]
G.click, G.tap_space = fake_click, fake_space
check(logged("the saved setup missed an open weapon picker")
      and logged("AI setup: learned the weapon picker")
      and PICKS and off(PICKS[0], (641, 630)) <= 12,
      f"...the AI sees it, learns the event grid and picks the launcher at "
      f"{PICKS[:1]} under Random")
check(took < 15, f"...within {took:.0f}s of the run (the 2-minute wait is "
      f"gone)")
SCREEN["img"] = PIC

# ---- the hub's Play button when a glowing green pad touches it -------------
# a real hub (2026-10-17): the player stands on a glowing green pad right
# above Play, so the button's green runs into it and the colour test missed it
G.screen_size = lambda: (1920, 1080)
SCREEN["img"] = GREEN_PAD
p = G.find_play_button()
check(p is not None and abs(p[0] - 960) <= 40 and 860 <= p[1] <= 910,
      f"hub with a glowing green pad above Play: the AI reads Play at {p}")
real_ocr = G.ocr_engine
G.ocr_engine = lambda: None
check(G.find_play_button() is None,
      "...(the colour test alone misses it, so the AI read is what found it)")
G.ocr_engine = real_ocr
# (hub_20260928 is the Free For All lobby's queue: no Play there)
for f in sorted(glob.glob(os.path.join(TS, "hub_2026021*.png"))
                + glob.glob(os.path.join(TS, "hub_2026080*.png"))
                + glob.glob(os.path.join(TS, "hub_2026092[0-6]*.png"))
                + glob.glob(os.path.join(LAYOUTS, "1_hub_1920x1080_full.png"))):
    SCREEN["img"] = img(f)
    p = G.find_play_button()
    check(p is not None and abs(p[0] - 960) <= 40,
          f"normal hub {os.path.basename(f)}: Play by its colour at {p}")
NO_PLAY = (glob.glob(os.path.join(LAYOUTS, "[2-5]_*_1920x1080_full.png"))
           + glob.glob(os.path.join(TS, "death_*.png"))
           + glob.glob(os.path.join(TS, "reconnect_*.png"))
           + STALLS + [os.path.join(TS, "held", n) for n in
                       ("wildcat.png", "fists.png", "knife.png")])
wrong = []
for f in NO_PLAY:
    SCREEN["img"] = img(f)
    if G.find_play_button() is not None:
        wrong.append(os.path.basename(f))
check(not wrong, f"no Play button on {len(NO_PLAY)} screens without one "
      f"{wrong or ''}")
# the 2-second glance for a picker must stay quiet on real Rivals screens
# that aren't one (else it would pay for a full AI look)
GLANCE_NO = ([f for f in NO_PLAY if "5_picker" not in f]
             + [GP for GP in glob.glob(os.path.join(TS, "*.*"))
                        if GP.lower().endswith((".png", ".webp"))]
             + [os.path.join(TS, "play", "hub_green_pad.png"),
                os.path.join(TS, "held", "knife_won.png")])
hi = max((G.random_ref_quick(G._virt(cv2.cvtColor(img(f),
                                                  cv2.COLOR_BGR2GRAY))), f)
         for f in GLANCE_NO)
check(hi[0] < G.PICKER_HINT_REF,
      f"the picker glance stays under {G.PICKER_HINT_REF} on "
      f"{len(GLANCE_NO)} other Rivals screens (highest {hi[0]:.2f}, "
      f"{os.path.basename(hi[1])})")
picks_q = min(G.random_ref_quick(G._virt(cv2.cvtColor(img(f),
                                                      cv2.COLOR_BGR2GRAY)))
              for f in (os.path.join(TABS, n + ".png") for n in
                        ("weapons_docks", "weapons_event", "secondary")))
check(picks_q >= G.PICKER_HINT_REF + 0.05,
      f"...and real pickers clear it easily (lowest {picks_q:.2f})")
SCREEN["img"] = PIC

app.destroy()
print()
print("all passed" if not fails else f"{fails} FAILED")
