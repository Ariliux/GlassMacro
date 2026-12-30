"""Check the 1.3 "Auto detect preset" button on Settings. Offline, nothing is
typed, clicked or opened.

    python test_preset.py

Sandboxed like test_misc.py: LOCALAPPDATA points at a temp folder before
import, no hotkey is armed, nothing reaches Discord or Windows' input queue,
and screen_size / display_scaling are faked so any screen can be tried.
"""
import os
import sys
import tempfile
import time

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_preset_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
import tests_guard                                           # noqa: E402
tests_guard.start()                     # never let a test window keep the keyboard
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fkeys as keyboard                                              # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None                   # never arm a key
keyboard.remove_hotkey = lambda *a, **k: None
import glassmacro as G                                       # noqa: E402
G.latest_release = lambda *a, **k: None   # tests never touch the network
G.release_info = lambda *a, **k: None
G.ask_to_update = lambda *a, **k: None    # never open the real update dialog
G.WarningPopup = type("P", (), {"last": 0.0, "open": False,
                                "show": lambda *a, **k: "ok"})
SENT = []
G._send = lambda inp: SENT.append(inp)
OPENED = []
G.os.startfile = lambda *a, **k: OPENED.append(a)           # no Settings app

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


def keys(rows):
    return {r[0]: r[1] for r in rows}


# ---- shapes --------------------------------------------------------------------
check(G.aspect_name(1920, 1080) == "16:9" and G.aspect_name(2560, 1440) == "16:9"
      and G.aspect_name(1366, 768) == "16:9", "16:9 screens say 16:9")
check(G.aspect_name(1920, 1200) == "16:10" and G.aspect_name(2560, 1600) == "16:10",
      "16:10 screens say 16:10")
check(G.aspect_name(3440, 1440) == "21:9" and G.aspect_name(2560, 1080) == "21:9",
      "both ultrawides say 21:9")
check(G.aspect_name(1024, 768) == "4:3" and G.aspect_name(5120, 1440) == "32:9",
      "4:3 and 32:9")
check(G.aspect_name(1000, 300) == "3.33:1" and G.aspect_name(0, 0) == "?",
      "odd shapes give the plain ratio")

# ---- layouts -------------------------------------------------------------------
check(G.same_layout([1920, 1080], [1920, 1080]) and G.same_layout(None, [1, 1])
      and G.same_layout([1920, 1080], [1930, 1075]),
      "same layout (or nothing saved, or within 2%)")
check(not G.same_layout([1920, 1080], [1920, 720])
      and not G.same_layout([1920, 1080], [2580, 1080]),
      "other scaling or shape is a different layout")

# ---- what it reports -------------------------------------------------------------
here = {"layout": [1920, 1080]}
rows = G.detect_preset(1920, 1080, 100, here)
check([r[0] for r in rows] == ["screen", "scaling", "weapons", "wayback"]
      and all(r[1] is True for r in rows), "1080p at 100%: four green rows")
check(G.preset_summary(1920, 1080, 100, rows)
      == ("1920×1080 · 100% · 16:9 · all good · Same screen and scale as "
          "GlassMacro's owner 🤑", True),
      "...and the summary says all good, same screen and scale as the owner")
check("made on this same screen" in rows[3][3],
      f"...and the way back is the creator's own route ({rows[3][3]!r})")
rows = G.detect_preset(1920, 1080, 175, here)
check(keys(rows) == {"screen": True, "scaling": False, "weapons": False,
                     "wayback": True} and "150% or less" in rows[1][3],
      "175% on 1080p: scaling too high, and the setup no longer fits")
check(G.preset_summary(1920, 1080, 175, rows)[1] is False
      and G.preset_summary(1920, 1080, 175, rows)[0].endswith("2 things to fix"),
      "...2 things to fix")
rows = G.detect_preset(1920, 1080, 100, None)
check(rows[2][1] is None and "Not done yet" in rows[2][3]
      and G.preset_summary(1920, 1080, 100, rows)[1] is None,
      "no weapon setup yet: a blue 'not done yet', not a warning")
rows = G.detect_preset(1280, 1024, 100, here)
check(keys(rows)["screen"] is False and "5:4" in rows[0][3]
      and G.preset_summary(1280, 1024, 100, rows)[0].endswith("things to fix"),
      "a 5:4 screen gets the widescreen warning")
rows = G.detect_preset(2560, 1440, 125, {"layout": G.layout_tag(2560, 1440, 125)})
check(all(r[1] is True for r in rows) and "up to 200%" in rows[1][3],
      "1440p at 125% made on that screen: all good, up to 200%")
taught = {"layout": [1920, 1080], "ffa_path": [[1, 2], [3, 4], [5, 6]]}
rows = G.detect_preset(1920, 1080, 100, taught)
check(rows[3] == ("wayback", True, "Way back", "Taught on this PC"),
      "a way back taught on this screen")
rows = G.detect_preset(3440, 1440, 100, taught)
check(rows[3][1] is True and "built-in" in rows[3][3],
      "a way back taught on 16:9, now on 21:9: the built-in one is used")

# ---- the creator's screen, and the AI ---------------------------------------------
check(G.creator_screen(1920, 1080, 100) and G.creator_screen(3840, 2160, 200)
      and not G.creator_screen(1920, 1080, 125)
      and not G.creator_screen(2560, 1440, 100),
      "1080p at 100% (and 4K at 200%) is the creator's screen; others aren't")
rows = G.detect_preset(2560, 1440, 100, {"layout": [1920, 1440]})
check("fitted to this screen" in rows[3][3]
      and G.preset_summary(2560, 1440, 100, rows)[0].endswith("· all good"),
      "another screen: the creator's route, fitted to it")
check(G.preset_misfits(3440, 1440, taught) == ["ffa_path"]
      and G.preset_misfits(1920, 1080, taught) == []
      and G.preset_misfits(1920, 1080, None) == []
      and G.preset_misfits(3440, 1440, {"layout": [1920, 1080]}) == [],
      "Apply only clears a way back taught on another screen shape")
rows = G.detect_preset(1920, 1080, 100, None, ai=True)
check(all(r[1] is True for r in rows) and "The AI reads" in rows[2][3]
      and "the AI reads Free For All" in rows[3][3]
      and G.preset_summary(1920, 1080, 100, rows)[1] is True,
      "with the AI and no setup yet: nothing to do, the AI sets up")
moved = {"layout": [1920, 720], "tab_offset": [158, -146]}
rows = G.detect_preset(1920, 1080, 100, moved, ai=True)
check(rows[2][1] is True and "again when you press Start" in rows[2][3],
      "with the AI, a setup from another screen isn't a problem")
check(G.detect_preset(1920, 1080, 100, moved)[2][1] is False,
      "...without it, it still says redo it")

# ---- the button --------------------------------------------------------------------
app = G.GlassMacro()
app.withdraw()
app.update()
check(app.btn_detect.winfo_ismapped() or app.btn_detect.winfo_manager() == "pack",
      "Settings has the button")
bar = app.btn_detect
check(isinstance(bar, G.BracketBar) and bar.text.startswith("Auto-Detect & Apply Screen Preset")
      and bar.enabled and int(bar.cget("height")) >= app._px(46),
      "it's the long bracket bar, not a small ghost button")
check(app._detect_pic is not None or "\U0001F4BB" in bar.text,
      "with the laptop emoji (a colour picture, or the character)")

# draw it as if it were 700x48 on screen (this window is never shown)
bar.winfo_width, bar.winfo_height = (lambda: 700), (lambda: 48)
bar.draw()
box = bar.find_withtag("box")
check(len(box) == 1 and bar.itemcget(box[0], "fill")
      == G.blend(G.CARD, G.ACCENT, 0.13) and bar.cget("bg") == G.CARD,
      "a square box with a little of the accent in it")
brackets = bar.find_withtag("bracket")
check(len(brackets) == 4 and all(bar.itemcget(b, "fill") == G.ACCENT
                                 for b in brackets),
      "four accent brackets, one on each corner")
xs = sorted({round(c) for b in brackets for c in bar.coords(b)[::2]})
check(xs[0] <= app._px(2) and xs[-1] >= 700 - app._px(2),
      "...right out at the corners")
label = bar.find_withtag("label")
check(len(label) == 1 and bar.itemcget(label[0], "text") == bar.text,
      "the words are on it")
imgs = [i for i in bar.find_all() if bar.type(i) == "image"]
left = bar.bbox(imgs[0])[0] if imgs else bar.bbox(label[0])[0]
right = bar.bbox(label[0])[2]
check((app._detect_pic is None or (len(imgs) == 1 and bar.bbox(imgs[0])[2]
                                   <= bar.bbox(label[0])[0]))
      and abs((left + right) / 2 - 350) <= 4,
      "the emoji sits before the words, the pair centred")
bar._hovered(True)
check(bar.itemcget(bar.find_withtag("box")[0], "fill")
      == G.blend(G.CARD, G.ACCENT, 0.22), "hovering lights it up")
bar._hovered(False)
pressed = []
real = bar.command
bar.command = lambda: pressed.append(1)
E = type("E", (), {})
e = E(); e.x, e.y = 350, 20
bar._released(e)
e2 = E(); e2.x, e2.y = 350, 90
bar._released(e2)
check(pressed == [1], "a click presses it; letting go off the bar doesn't")
bar.set(enabled=False)
bar._released(e)
check(pressed == [1] and bar.itemcget(bar.find_withtag("label")[0], "fill")
      == G.SUBTLE, "while busy: greyed out and clicks ignored")
bar.set(enabled=True)
bar.command = real
check(app._detect_rows.winfo_manager() == "" and app.lbl_detect.cget("text")
      == app.DETECT_IDLE, "nothing listed before it's pressed")
kids = app.set_page.winfo_children()
check(kids and kids[0].cget("text") == "SCREEN PRESET",
      "it's the first thing on Settings")

G.screen_size = lambda: (1920, 1080)
G.display_scaling = lambda: 175
real_ai = G.ai_available
G.ai_available = lambda: False          # the PC without text recognition
app.cal = {"layout": [1920, 1080]}
app._detect_preset()
check(bar.text.startswith("Detecting") and not bar.enabled,
      "pressing it: Detecting...")
app._detect_preset()                          # a second press is ignored
end = time.time() + 2
while app._detect_busy and time.time() < end:
    app.update()
    time.sleep(0.02)
check(not app._detect_busy and bar.enabled
      and bar.text.startswith("Auto-Detect & Apply Screen Preset"),
      "...then back to the button")
check(app.lbl_detect.cget("text").endswith("2 things to fix")
      and app.lbl_detect.cget("text_color") == G.AMBER, "amber summary at 175%")
rows = app._detect_rows.winfo_children()
check(len(rows) == 4 and app._detect_rows.winfo_manager() == "pack",
      "four rows listed")
check(app.lbl_res.cget("text").startswith("175% scaling")
      and app._scaling == 175, "the sidebar foot follows the new scaling")
links = [w for r in rows for w in r.winfo_children()
         if isinstance(w, G.ctk.CTkLabel) and str(w.cget("text")).endswith("›")]
check([w.cget("text") for w in links] == ["Display settings ›",
                                          "Redo setup ›"],
      "fix links on the two problem rows")
links[0]._label.event_generate("<Button-1>")    # CTkLabel binds its inner label
app.update()
check(OPENED and OPENED[-1][0] == "ms-settings:display",
      "Display settings opens Windows' display page")
app._show_page("settings")
links[1]._label.event_generate("<Button-1>")
app.update()
check(app._page == "weapons", "Redo setup goes to the Weapons page")
check("heads up: auto detect found 2 to fix (windows scaling, weapon setup) "
      "on 1920x1080 at 175%" in open(G.LOG_PATH, encoding="utf-8").read(),
      "logged as a heads up")

G.display_scaling = lambda: 100
app._detect_preset()
end = time.time() + 2
while app._detect_busy and time.time() < end:
    app.update()
    time.sleep(0.02)
owner_pic = app.lbl_detect.cget("image")
check(app.lbl_detect.cget("text").rstrip().endswith(
          "all good · Same screen and scale as GlassMacro's owner")
      and (owner_pic is not None
           or app.lbl_detect.cget("text").endswith("🤑"))
      and app.lbl_detect.cget("text_color") == G.GREEN
      and len(app._detect_rows.winfo_children()) == 4
      and len(app._detect_notes) == 5,
      "pressed again at 100%: green, and the old rows are replaced, not added")
check(app.lbl_res.cget("text") == "1920×1080", "sidebar foot back to normal")
check("screen check: 1920x1080 at 100% (16:9) - all good"
      in open(G.LOG_PATH, encoding="utf-8").read(), "logged as a screen check")


def press():
    app._detect_preset()
    end = time.time() + 2
    while app._detect_busy and time.time() < end:
        app.update()
        time.sleep(0.02)


check(owner_pic is None or isinstance(owner_pic, G.ctk.CTkImage),
      "the money emoji is a colour picture after the words (Tk would draw it grey)")

# with the AI, at too much scaling: only the scaling is left to fix
G.ai_available = real_ai
G.display_scaling = lambda: 175
press()
links = [w for r in app._detect_rows.winfo_children() for w in r.winfo_children()
         if isinstance(w, G.ctk.CTkLabel) and str(w.cget("text")).endswith("›")]
check(not G.ai_available() or (
      app.lbl_detect.cget("text").endswith("1 thing to fix")
      and [w.cget("text") for w in links] == ["Display settings ›"]),
      "with the AI: only the scaling to fix, the weapons are the AI's job")
check(app.lbl_detect.cget("image") is None
      and str(app.lbl_detect._label.cget("image")) == "",
      "...and the owner's emoji is gone again on another scaling")

# Apply: a way back taught on 16:9, now on a 21:9 screen, is cleared
G.screen_size = lambda: (3440, 1440)
G.display_scaling = lambda: 100
app.cal = {"layout": [1920, 1080], "ffa_path": [[1, 2], [3, 4], [5, 6]],
           "place_id": "1"}
G.save_cal(app.cal)
press()
import json                                                  # noqa: E402
saved = json.load(open(G.CAL_PATH, encoding="utf-8"))
check("ffa_path" not in app.cal and "ffa_path" not in saved
      and saved.get("place_id") == "1",
      "Apply clears a way back from another screen shape (and only that)")
check(app.lbl_ffa_home.cget("text") == "Built in · the owner's own route",
      "...and Home says the built-in route is in use")
check("switched to the built-in route" in open(G.LOG_PATH,
                                               encoding="utf-8").read(),
      "...and says so in the log")
app.cal = {"layout": [2580, 1080], "ffa_path": [[1, 2], [3, 4], [5, 6]]}
press()
check(app.cal.get("ffa_path") == [[1, 2], [3, 4], [5, 6]],
      "a way back taught on this shape is kept")

# ---- at open, by itself: a new download on the owner's screen ----------------
TOASTS = []
app._toast = lambda text, kind="info", action=None, pic=None, ms=None:     TOASTS.append((text, pic, ms))
log_now = lambda: open(G.LOG_PATH, encoding="utf-8").read()
G.screen_size = lambda: (1920, 1080)
G.display_scaling = lambda: 100
G.ai_available = lambda: True           # a PC with text recognition
app.cal = None
app.settings.pop("screen_seen", None)
before = log_now().count("screen detected:")
app._detect_at_open()                    # this window is never shown
check(log_now().count("screen detected:") == before and not TOASTS,
      "at open, it waits for the window to be showing")
app._announce_screen()
check(app.settings.get("screen_seen") == [1920, 1080, 100]
      and "scale as GlassMacro's owner, so the owner's own way into FFA is "
          "set" in log_now(),
      "a new download on the owner's screen: detected by itself, the "
      "owner's way into FFA is set")
check(TOASTS and TOASTS[-1][2] == app.TOAST_MS + 3000,
      "...the note stays 3 s longer than a normal one")
check(TOASTS and TOASTS[-1][0].startswith("Same screen and scale as "
                                          "GlassMacro's owner")
      and (TOASTS[-1][1] is not None or G.emoji_image("x", 8) is None),
      "...with a note that has the money emoji")
check(app._detect_rows.winfo_manager() == "pack"
      and "GlassMacro's owner" in app.lbl_detect.cget("text"),
      "...and Settings already shows the result, no press needed")
n = len(TOASTS)
app._announce_screen()
check(len(TOASTS) == n, "next time it opens on the same screen: quiet")
G.screen_size = lambda: (2560, 1440)
app._announce_screen()
check(len(TOASTS) == n + 1 and "fits it" in TOASTS[-1][0]
      and TOASTS[-1][1] is None
      and "the owner's way into FFA, fitted to this screen" in log_now(),
      "another screen: the owner's way, fitted to it")
G.screen_size = lambda: (1920, 1080)
G.display_scaling = lambda: 175
app._announce_screen()
check(len(TOASTS) == n + 1, "a screen with problems: no 'all set' note "
                            "(the warning pop-up says what's wrong)")
# the owner's own PC: a taught way back that is the owner's exact clicks
OWNER = [[960, 886], [959, 764], [1122, 753]]
check(G.owner_route(OWNER, 1920, 1080) and G.owner_route(OWNER, 3840, 2160)
      and not G.owner_route([[1, 2], [3, 4], [5, 6]], 1920, 1080)
      and not G.owner_route(OWNER, 2560, 1080) and not G.owner_route(None, 1, 1),
      "the owner's three clicks count as the owner's route")
G.display_scaling = lambda: 100
app.cal = {"layout": [1920, 1080], "ffa_path": OWNER}
app.settings.pop("screen_seen", None)
n = len(TOASTS)
app._announce_screen()
check(len(TOASTS) == n + 1 and "GlassMacro's owner" in TOASTS[-1][0],
      "on the owner's own PC (their taught clicks): the owner note too")
check(G.detect_preset(1920, 1080, 100, app.cal)[3][3].startswith(
      "Built in · the owner's own route"), "...and the way back row says so")

pic = app._owner_pic()
if pic is not None:
    G.GlassMacro._toast(app, "owner", "ok", pic=pic)
    with_pic = (app._toast_glyph.cget("image") is pic
                and app._toast_glyph.cget("text") == "")
    G.GlassMacro._toast(app, "plain", "ok")
    check(with_pic and app._toast_glyph.cget("image") is None
          and str(app._toast_glyph._label.cget("image")) == ""
          and app._toast_glyph.cget("text") == "✓",
          "the real note shows the emoji picture, and the next note is back "
          "to its usual tick")

# ---- fullscreen is always kept: no switch, and an old "off" is ignored ------
texts = []


def walk(w):
    for c in w.winfo_children():
        try:
            texts.append(str(c.cget("text")))
        except Exception:
            pass
        walk(c)


walk(app.set_page)
check(not hasattr(app, "sw_fullscreen")
      and not any("fullscreen" in t.lower() for t in texts),
      "Settings has no fullscreen switch any more")
texts.clear()
walk(app._pages["wayback"])
check(not any("fullscreen" in t.lower() for t in texts)
      and any("The Reconnect switch is on the" in t for t in texts),
      "...and the Way back page doesn't point to one")
app.settings["keep_fullscreen"] = False          # someone who had it off
G.roblox_hwnd = lambda: 123
G.focused = lambda: True
G.roblox_fullscreen = lambda h: False
PRESSED = []
G.tap_key = lambda k: PRESSED.append(k)
app._fs = app._fresh_fs()
app._fullscreen_tick(lambda m: None)             # windowed: patience starts
app._fs["since"] -= 60
check(app._fullscreen_tick(lambda m: None) is False and PRESSED == [G.SCAN_F11],
      "Roblox windowed: F11 is pressed, even with the old switch saved as off")
app.destroy()

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
