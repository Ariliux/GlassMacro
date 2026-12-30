"""Check 1.3's Auto setup: it reads the weapon picker (Windows text
recognition + the built-in Random picture) and finds Random, the Grenade
Launcher and the first loadout slot by itself. Offline, nothing is typed,
clicked or opened.

    .venv-build\\Scripts\\python.exe test_auto_setup.py

Needs the winrt packages (requirements.txt); without them the reading checks
are skipped and only the no-text-recognition fallback is tested. Uses the
local-only screenshots in test_screens/ and the real pick screenshots in
%LOCALAPPDATA%\\GlassMacro\\picks when they're there - only ever read.

Sandboxed like test_preset.py: LOCALAPPDATA points at a temp folder before
import, no hotkey is armed, nothing reaches Discord or Windows' input queue.
"""
import glob
import os
import sys
import tempfile
import time

REAL_PICKS = os.path.join(os.environ.get("LOCALAPPDATA", ""), "GlassMacro",
                          "picks")
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_auto_")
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
SENT = []
G._send = lambda inp: SENT.append(inp)
G.os.startfile = lambda *a, **k: None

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


SHOTS = os.path.join(HERE, "test_screens")
LAYOUTS = os.path.join(SHOTS, "layouts")
CLEAN = {  # real pickers: Random / launcher / first slot, 1080-tall picture
    "5_picker_1280x720.png": ((606, 476), (1290, 475), (786, 322)),
    "5_picker_1536x864.png": ((621, 477), (1280, 478), (794, 331)),
    "5_picker_1920x1080_full.png": ((637, 480), (1265, 480), (800, 340)),
}
have_shots = all(os.path.exists(os.path.join(LAYOUTS, f)) for f in CLEAN)
reads = G.ocr_engine() is not None
print(f"text recognition: {'yes' if reads else 'NO (reading checks skipped)'}"
      f" · test screenshots: {'yes' if have_shots else 'NO (skipped)'}")
check(os.path.exists(G.AUTO_RANDOM_REF) and G._random_ref() is not None
      and G._random_ref().shape == (110, 110),
      "the built-in Random picture ships next to the script")

# ---- reading real pickers -----------------------------------------------------
if reads and have_shots:
    for name, (rp, gp, sp) in CLEAN.items():
        t0 = time.time()
        res = G.find_setup(cv2.imread(os.path.join(LAYOUTS, name)))
        dt = time.time() - t0
        check(off(res["random"], rp) <= 4 and off(res["launcher"], gp) <= 12
              and off(res["slot"], sp) <= 8 and not res["why"],
              f"{name}: all three found ({res['how']}) in {dt:.2f}s")
        check(res["how"]["slot"] == "white outline"
              and res["how"]["random"].startswith("name + picture")
              and res["how"]["launcher"] == "name, column 5 row 1",
              f"{name}: Random by name AND picture, slot on its outline")

    # the 1080 picker remade at other sizes, UI scales and looks
    src = cv2.imread(os.path.join(LAYOUTS, "5_picker_1920x1080_full.png"))
    R0, G0, S0 = CLEAN["5_picker_1920x1080_full.png"]

    def ui_scale(img, k):
        h, w = img.shape[:2]
        big = cv2.resize(img, None, fx=k, fy=k)
        H, W = big.shape[:2]
        if k >= 1:
            y0, x0 = (H - h) // 2, (W - w) // 2
            out = big[y0:y0 + h, x0:x0 + w]
        else:
            out = np.zeros_like(img)
            y0, x0 = (h - H) // 2, (w - W) // 2
            out[y0:y0 + H, x0:x0 + W] = big
        return out, lambda p: ((p[0] - w / 2) * k + w / 2,
                               (p[1] - h / 2) * k + h / 2)

    def screen(img, W, H):
        h, w = img.shape[:2]
        sm = cv2.resize(img, (round(w * H / h), H))
        out = np.zeros((H, W, 3), np.uint8)
        ox = (W - sm.shape[1]) // 2
        if ox >= 0:
            out[:, ox:ox + sm.shape[1]] = sm
        else:
            out = np.ascontiguousarray(sm[:, -ox:-ox + W])
        return out, lambda p: (p[0] + ox * 1080 / H, p[1])

    cases = [(f"UI x{k}",) + ui_scale(src, k) for k in (0.8, 0.9, 1.1, 1.25, 1.5)]
    cases += [(f"{W}x{H}",) + screen(src, W, H) for W, H in (
        (1280, 720), (1366, 768), (1600, 900), (2560, 1440), (3840, 2160),
        (2560, 1080), (1920, 1200))]
    noise = np.random.default_rng(1).normal(0, 6, src.shape)
    cases += [("darker", (src * 0.6).astype(np.uint8), lambda p: p),
              ("brighter", cv2.convertScaleAbs(src, alpha=1.15, beta=20),
               lambda p: p),
              ("blurred", cv2.GaussianBlur(src, (3, 3), 0), lambda p: p),
              ("noisy", np.clip(src + noise, 0, 255).astype(np.uint8),
               lambda p: p)]
    bad = []
    for name, img, move in cases:
        res = G.find_setup(img)
        e = (off(res["random"], move(R0)), off(res["launcher"], move(G0)),
             off(res["slot"], move(S0)))
        if not (e[0] <= 10 and e[1] <= 20 and e[2] <= 20):
            bad.append((name, e))
    check(not bad, f"{len(cases)} remade pickers (0.8-1.5x UI, 720p to 4K, "
                   f"ultrawide, dark, bright, blur, noise) all land {bad}")

    # screens that aren't the FFA picker must find nothing at all
    negs = [f for f in glob.glob(os.path.join(SHOTS, "*"))
            if f.lower().endswith((".png", ".webp"))]
    negs += [f for f in glob.glob(os.path.join(LAYOUTS, "*.png"))
             if "5_picker" not in f]
    wrong = []
    for f in negs:
        img = cv2.imread(f)
        if img is not None:
            res = G.find_setup(img)
            if res["random"] or res["launcher"]:
                wrong.append(os.path.basename(f))
    check(len(negs) > 30 and not wrong,
          f"{len(negs)} screens that aren't the picker (hub, deaths, "
          f"disconnects, gameplay, team picker): nothing found {wrong}")
    res = G.find_setup(cv2.imread(os.path.join(SHOTS, "4_ffa_screen_1920x1080_full.png"))
                       if os.path.exists(os.path.join(SHOTS, "x")) else
                       np.zeros((1080, 1920, 3), np.uint8))
    check(res["random"] is None and "open the weapon picker" in res["short"],
          "a black screen: says to open the weapon picker")

    # real pick screenshots: Random always, the launcher never wrong (its
    # name is half hidden there under the red CLICK marker GlassMacro draws)
    picks = sorted(glob.glob(os.path.join(REAL_PICKS, "*.png")))
    if picks:
        ok_r = ok_s = wrong_g = got_g = 0
        for f in picks:
            res = G.find_setup(cv2.imread(f))
            ok_r += off(res["random"], (637, 480)) <= 12
            ok_s += off(res["slot"], (795, 334)) <= 15
            if res["launcher"]:
                got_g += 1
                wrong_g += off(res["launcher"], (1268, 486)) > 15
        check(ok_r == len(picks) and ok_s == len(picks) and wrong_g == 0,
              f"{len(picks)} real pick screenshots: Random {ok_r}, slot {ok_s},"
              f" launcher read on {got_g} and never in the wrong place")
    else:
        print("skip  no real pick screenshots on this PC")

# ---- the button and the whole flow -------------------------------------------------
app = G.GlassMacro()
app.withdraw()
app.update()
bar = app.btn_auto
check(isinstance(bar, G.BracketBar) and app.AUTO_TEXT in bar.text
      and bar.enabled, "the setup card has the Auto Setup bracket bar")
check(app._auto_pic is not None or "✨" in bar.text,
      "with the sparkles emoji (a colour picture, or the character)")
check(app.btn_cal.cget("text") == "I'm on the weapon picker · start setup",
      "the normal setup button is still there, same words")
check(app.btn_auto_redo.cget("text") == "Auto redo"
      and app.btn_auto_redo.cget("command") == app.auto_setup,
      "the 'Weapons ready' card has Auto redo next to Redo setup")

TOASTS = []
app._toast = lambda *a, **k: TOASTS.append(a)


def log_text():
    try:
        return open(G.LOG_PATH, encoding="utf-8").read()
    except OSError:
        return ""


def wait_done(limit=20):
    end = time.time() + limit
    while app.calibrating and time.time() < end:
        app.update()
        time.sleep(0.02)
    for _ in range(25):
        app.update()
        time.sleep(0.01)


app.running = True
app.auto_setup()
check(not app.calibrating and "stop the macro first" in log_text(),
      "while running: stop the macro first")
app.running = False

# Esc / the setup key, as the keyboard hook would report them
G.wait_key_release = lambda *a, **k: None
Ev = type("Ev", (), {})


def events(*seq):
    it = iter(seq)

    def read(**k):
        name, kind = next(it)
        e = Ev()
        e.name, e.event_type = name, kind
        return e
    return read


G.keyboard.read_event = events(("f8", "up"), ("a", "down"), ("esc", "down"))
check(app._wait_setup_press() is False, "Esc cancels the wait")
for _ in range(20):
    app.update()
    time.sleep(0.02)
check("auto setup cancelled" in log_text(), "...and says so")
G.keyboard.read_event = events(("a", "down"), (app.keys["setup"].lower(), "down"))
check(app._wait_setup_press() is True, "the setup key carries on")

if reads and have_shots:
    pic = cv2.imread(os.path.join(LAYOUTS, "5_picker_1920x1080_full.png"))
    G.ImageGrab.grab = lambda *a, **k: Image.fromarray(pic[:, :, ::-1])
    app._wait_setup_press = lambda *a, **k: True
    app.cal = {"ffa_path": [[960, 886], [959, 764], [1122, 753]],
               "ffa_scroll_secs": 4.0, "place_id": "17625359962",
               "randoms": 2, "nudge3": 17, "gl_nudge": [1, -2],
               "anchor_offset": [1, 1], "gl_offset": [5, 5],
               "tab_offset": [0, -50], "screen": [1920, 1080]}
    app.auto_setup()
    check(app.calibrating and not bar.enabled and "Waiting for" in bar.text
          and app.btn_cal.cget("state") == "disabled",
          "pressed: waiting for the setup key, the other setup buttons off")
    wait_done()
    import json
    if not os.path.exists(G.CAL_PATH):
        print(log_text()[-1500:])
    cal = json.load(open(G.CAL_PATH, encoding="utf-8"))
    check(cal.get("auto") is True and cal["anchor_offset"] == [55, 55]
          and off(cal["gl_offset"], (628, 0)) <= 12
          and off(cal["tab_offset"], (163, -140)) <= 8,
          f"saved like a normal setup: launcher {cal['gl_offset']}, slot "
          f"{cal['tab_offset']} from Random")
    check(cal["ffa_path"] == [[960, 886], [959, 764], [1122, 753]]
          and cal["randoms"] == 2 and cal["nudge3"] == 17
          and cal["gl_nudge"] == [1, -2] and cal["place_id"] == "17625359962",
          "the way back and the tweaks are kept, not wiped")
    tile = G.read_gray(G.TEMPLATE_PATH)
    score, pos = G.find_random(app.cal, tile, 0.82, shot=G._virt(
        cv2.cvtColor(pic, cv2.COLOR_BGR2GRAY)))
    check(tile.shape == (110, 110) and score > 0.99 and off(pos, (637, 480)) <= 2,
          f"the saved Random picture finds Random again, right on its spot "
          f"({score:.3f} at {pos})")
    gl = G.read_gray(G.GL_TEMPLATE_PATH)
    check(gl is not None and gl.std() > G.SETUP_PLAIN,
          "the saved launcher picture is the tile, not background")
    text = log_text()
    check("auto setup: found Random at (637, 480)" in text
          and "calibration saved" in text
          and "setup check: Random and the launcher are clear" in text,
          "logged what it found, saved, and the setup check passed")
    check(TOASTS and TOASTS[-1][0].startswith("Auto setup done"),
          "toast: Auto setup done")
    check(os.path.exists(G.AUTO_SHOT_PATH), "a picture of what it found is saved")
    check(not app.calibrating and bar.enabled and app.AUTO_TEXT in bar.text
          and app.btn_cal.cget("state") == "normal",
          "then everything is back to normal")
    opened = []
    G.os.startfile = lambda p, *a, **k: opened.append(p)
    app._show_cal()
    app.update()
    check(app.lnk_ai_pic.winfo_manager() == "pack",
          "1.3.1: after an AI setup, the Weapons page links to what the AI saw")
    app._open_ai_picture()
    check(opened == [G.AUTO_SHOT_PATH], "...and the link opens that picture")
    G.os.startfile = lambda *a, **k: None
    os.replace(G.AUTO_SHOT_PATH, G.AUTO_SHOT_PATH + ".away")
    app._show_cal()
    app.update()
    check(not app.lnk_ai_pic.winfo_manager(),
          "...no picture on this PC -> no link")
    os.replace(G.AUTO_SHOT_PATH + ".away", G.AUTO_SHOT_PATH)

    # a screen without the picker: nothing saved, says why
    before = open(G.CAL_PATH, encoding="utf-8").read()
    hub = cv2.imread(os.path.join(LAYOUTS, "1_hub_1920x1080_full.png"))
    G.ImageGrab.grab = lambda *a, **k: Image.fromarray(hub[:, :, ::-1])
    TOASTS.clear()
    app.auto_setup()
    wait_done()
    check(open(G.CAL_PATH, encoding="utf-8").read() == before,
          "on the hub: the old setup is left alone")
    check("NOTE: auto setup: there's no Random tile on screen" in log_text()
          and TOASTS and "open the weapon picker first" in TOASTS[-1][0]
          and TOASTS[-1][2][0] == "By hand",
          f"...the log says why and the toast offers the normal setup {TOASTS[-1:]}")

# no text recognition on this PC: it says so and points at the normal setup
saved = G._AUTO.get("eng", "unset")
G._AUTO["eng"] = None
TOASTS.clear()
app.auto_setup()
check(not app.calibrating and TOASTS and "isn't available" in TOASTS[-1][0]
      and "text recognition isn't available" in log_text(),
      "no text recognition: says so, offers the normal setup")
if saved == "unset":
    G._AUTO.pop("eng", None)
else:
    G._AUTO["eng"] = saved

# the normal setup keeps the way back too now
app.cal = {"ffa_path": [[1, 2], [3, 4], [5, 6]], "randoms": 4}
g = np.zeros((1080, 1920), np.uint8)
g[400:560, 560:720] = np.random.default_rng(2).integers(0, 255, (160, 160))
g[400:560, 1180:1340] = np.random.default_rng(3).integers(0, 255, (160, 160))
app._save_weapon_setup(g, [(640, 480), (1260, 480), (800, 330)])
app.update()
check(app.cal.get("ffa_path") == [[1, 2], [3, 4], [5, 6]]
      and app.cal.get("randoms") == 4 and "auto" not in app.cal,
      "redoing the normal setup keeps the way back and the random count")
app._show_cal()
app.update()
check(not app.lnk_ai_pic.winfo_manager(),
      "1.3.1: a setup made by hand has no 'See what the AI saw' link")

# 1.3.0 bug hunt: an AI setup mid-run that has notes says the notes, not
# ALSO "clear and easy to spot"
g2 = np.zeros((1080, 1920), np.uint8)             # Random's spot is plain
g2[400:560, 1180:1340] = np.random.default_rng(3).integers(0, 255, (160, 160))
before_log = len(log_text())
notes = app._save_weapon_setup(g2, [(640, 480), (1260, 480), (800, 330)],
                               auto=True, threshold=0.82, in_run=True)
for _ in range(20):                       # let the queued log lines land
    app.update()
    time.sleep(0.03)
new = log_text()[before_log:]
check(notes and "NOTE: setup check:" in new and "clear and easy to spot" not in new,
      "a mid-run AI setup with notes logs the notes only (not 'all clear' too)")

# 1.3.0 bug hunt: chat saying "random" isn't the Random tile's name
check(G.is_random_label("Random", 105) and G.is_random_label("Random", 80)
      and not G.is_random_label("random", 52)
      and not G.is_random_label("Ready", 105),
      "the Random tile's name is ~105px wide; a chat 'random' (~50px) isn't it")
if not os.path.isdir(SHOTS):
    app.destroy()
    print("skip  the rest needs test_screens/ (local only)")
    sys.exit(1 if fails else 0)
hub = cv2.imread(os.path.join(HERE, "test_screens", "hub_20260928_182047374.png"))
hub_g = G._virt(cv2.cvtColor(hub, cv2.COLOR_BGR2GRAY))
chat = [("lol", 20, 300, 22, 14, (170, 3)), ("random", 46, 300, 52, 14, (170, 3))]
r = G._find_in(hub_g, chat)
check(r["random"] is None,
      f"a chat line saying 'random' on the hub is no weapon picker ({r['random']})")
real_rw = G.read_words
G.read_words = lambda bgr, passes=G.AUTO_PASSES: [
    (t, x, y, w, h, (170, ln)) for t, x, y, w, h, ln in
    (("lol", 20, 300, 22, 14, 3), ("random", 46, 300, 52, 14, 3))]
check(not G.picker_hint(hub),
      "...and the AI's quick look doesn't take it for one either")
G.read_words = real_rw

app.destroy()
print()
print("all passed" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
