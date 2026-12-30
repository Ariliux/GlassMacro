"""Check the status card, activity feed and setup guide still match the log.

    python test_ui_rules.py

The UI never talks to the macro directly - it reads the log lines the macro
writes. So if a log message is reworded, the rule that reads it silently stops
matching. This fails if any rule's text no longer appears in the code, and
pushes real log lines through the app to check what the card and feed show.
Sandboxed: LOCALAPPDATA points at a temp folder before import.
"""
import os
import re
import sys
import tempfile

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_rules_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
import tests_guard                                           # noqa: E402
tests_guard.start()                     # never let a test window keep the keyboard
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fkeys as keyboard                                              # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None                   # never arm F8
import glassmacro as G                                       # noqa: E402
G.latest_release = lambda *a, **k: None   # tests never touch the network
G.release_info = lambda *a, **k: None     # ...nor does the background update check
G.ask_to_update = lambda *a, **k: None    # never open the real update dialog

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR

class _FakeNotifier:
    """Records warning pop-ups instead of showing them - tests never open
    real ones on the screen."""
    shown = []

    def __init__(self):
        self.last = 0.0
        self.open = False

    def show(self, title, headline, details, settings_button=True):
        _FakeNotifier.shown.append((headline, details))
        return "ok"


G.WarningPopup = _FakeNotifier

src = open(os.path.join(HERE, "glassmacro.py"), encoding="utf-8").read()
# the rule tables themselves do not count as somewhere the text is logged
body = re.sub(r"(STATUS_RULES|FEED_RULES|EVENT_RULES) = \(.*?\n    \)\n", "", src,
              flags=re.S)
# lines built at runtime from pieces, exactly as the macro produces them
RUNTIME = [
    "hover GRENADE LAUNCHER and press F8",
    "hover the FIRST loadout slot at the top and press F8",
    "  got RANDOM at (812, 402)",
    "  got GRENADE LAUNCHER at (1268, 486)",
    "  got the FIRST loadout slot at the top at (970, 256)",
    "now hover FREE FOR ALL (scroll down to it first), F8",
    "now hover PLAY on the Free For All screen, F8",
]

fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


BODY_LINES = body.splitlines()


def logged(needle):
    """The needle sits inside a log( call (on its line or up to 2 lines
    above) - UI labels that merely mention it don't count, so rewording the
    real log line can't hide behind a checkbox or help text."""
    for i, line in enumerate(BODY_LINES):
        if needle in line and any("log(" in BODY_LINES[j]
                                  for j in range(max(0, i - 2), i + 1)):
            return True
    return False


for table in ("STATUS_RULES", "FEED_RULES", "EVENT_RULES"):
    for row in getattr(G.GlassMacro, table):
        needle = row[0]
        found = logged(needle) or any(needle in r for r in RUNTIME)
        check(found, f"{table}: {needle!r} is still logged somewhere")

# behaviour: real lines in, what does a person see?
app = G.GlassMacro()
app.withdraw()
# building the app must not pick a page by itself: a stray _show_page at the
# end of _bind_keys once saved "about" as the page to reopen on
check(hasattr(app, "_key_page") and app._page_pref is None,
      f"Ctrl+1-9 handler exists and building the app picks no page "
      f"(_page_pref={getattr(app, '_page_pref', '?')!r})")
SEQ = [
    ("started - F2 stops it", "Starting", "Started"),
    ("in the hub - joining FFA", "Joining Free For All",
     "Joining Free For All"),
    ("  in a match", "In a match", "Back in Free For All"),
    ("picker up (match 1.00) - choosing loadout", "Picking a loadout", None),
    ("  done, back to jumping", "In a match", "Picked a loadout"),
    ("  done, back to jumping", "In a match", "Picked a loadout"),
    ("PAUSED - Roblox is not the focused window", "Paused", "Paused"),
    ("Roblox is back in front - resuming", "Back in Rivals", "Resumed"),
    ("quiet for 12 min (not died, nothing to do - still playing) - saved x",
     "All quiet", "All quiet"),
]
for line, title, feed in SEQ:
    before = app._feed_rows
    top = app._feed_top
    app.log(line)
    app.update()
    check(app._state_title == title,
          f"card after {line[:40]!r}: {app._state_title!r} == {title!r}")
    if feed:
        first = app.feed._textbox.get("1.0", "1.end")
        check(feed in first, f"feed after {line[:40]!r} shows {feed!r}")
check("12 min" in app.lbl_detail.cget("text"), "quiet detail carries the minutes")
check(app.n_picks == 2 and app.n_joins == 1, "loadout and rejoin counters")
first = app.feed._textbox.get("1.0", "end")
check("×2" in first, "two picks in a row merge into one row with x2")
check("random 1/3" not in first and "match 1.00" not in first,
      "developer detail stays out of the feed")

# Windows scaling: fine while Rivals still gets a layout 720 tall (1080p: up to
# 150%). Past that it must warn everywhere; within it, say nothing.
real_scaling, real_size = G.display_scaling, G.screen_size
G.screen_size = lambda: (1920, 1080)
G.display_scaling = lambda: 175
lines_before = app.txt._textbox.get("1.0", "end").count("heads up")
app._warn_display()
app.update()
check(app._state_title == "Lower Windows scaling",
      f"175% scaling on 1080p: card says {app._state_title!r}")
check("175%" in app.lbl_detail.cget("text"), "the card names the current 175%")
check(app.lbl_res.cget("text").startswith("175% scaling")
      and "150% or less" in app.lbl_res.cget("text"),
      f"header warns and says what would work: {app.lbl_res.cget('text')!r}")
check("Too much Windows scaling" in app.feed._textbox.get("1.0", "1.end"),
      "the feed says there is too much scaling")
for pct, want in ((100, "1920×1080"), (125, "1920×1080 · 125%"),
                  (150, "1920×1080 · 150%")):
    G.display_scaling = lambda pct=pct: pct
    before = app.txt._textbox.get("1.0", "end").count("heads up")
    app._warn_display()
    app.update()
    check(app.txt._textbox.get("1.0", "end").count("heads up") == before,
          f"at {pct}% there is no heads-up at all")
    check(app.lbl_res.cget("text") == want,
          f"at {pct}% the header just says {want!r} "
          f"({app.lbl_res.cget('text')!r})")
G.screen_size = lambda: (1280, 1024)                  # 5:4, and too much scaling
G.display_scaling = lambda: 175
app._warn_display()
check("1280" in app.lbl_res.cget("text") and "175%" in app.lbl_res.cget("text"),
      f"both wrong: header names both ({app.lbl_res.cget('text')!r})")
# bigger screens, 16:10 and ultrawide are fine now - and 4K at its usual 150%
for size, pct in (((2560, 1440), 100), ((3840, 2160), 100), ((1366, 768), 100),
                  ((1920, 1200), 100), ((2560, 1080), 100), ((3440, 1440), 100),
                  ((3840, 2160), 150), ((2560, 1440), 125)):
    G.screen_size = lambda size=size: size
    G.display_scaling = lambda pct=pct: pct
    before = app.txt._textbox.get("1.0", "end").count("heads up")
    app._warn_display()
    app.update()
    want = f"{size[0]}×{size[1]}" + ("" if pct == 100 else f" · {pct}%")
    check(app.txt._textbox.get("1.0", "end").count("heads up") == before
          and app.lbl_res.cget("text") == want,
          f"{size[0]}x{size[1]} at {pct}%: no heads-up, header says {want}")
for size in ((1280, 1024), (2256, 1504), (5120, 1440), (1280, 600)):
    check(not G.screen_supported(*size), f"{size[0]}x{size[1]} is not supported")
G.screen_size = lambda: (1366, 768)                   # a small laptop at 125%
G.display_scaling = lambda: 125
app._warn_display()
app.update()
check("needs 100% or less" in app.lbl_res.cget("text"),
      f"768 tall at 125%: told to use 100% ({app.lbl_res.cget('text')!r})")

# fixing scaling WHILE THE APP IS OPEN clears every warning by itself - even
# during setup, where there is no Start button to press
G.screen_size = lambda: (1920, 1080)
G.display_scaling = lambda: 175
app._recheck_display()
app.update()
check(bool(app._warn_box.winfo_manager()) and "175%" in app.lbl_warn.cget("text")
      and "150% or less" in app.lbl_warn.cget("text"),
      "setup guide shows the scaling box at 175%, naming 150%")
G.display_scaling = lambda: 150
app._recheck_display()
app.update()
check(not app._warn_box.winfo_manager(),
      "after switching to 150% the guide's box disappears on its own")
check(app.lbl_res.cget("text") == "1920×1080 · 150%",
      "...and the header goes back to normal")
check("Screen settings look right" in app.feed._textbox.get("1.0", "1.end"),
      "...and the feed says the screen settings look right")
before = app.txt._textbox.get("1.0", "end").count("screen check")
app._recheck_display()
check(app.txt._textbox.get("1.0", "end").count("screen check") == before,
      "nothing changed = nothing logged (no spam every 5 seconds)")
G.display_scaling = lambda: 100
app._recheck_display()
app.update()

# the warning pop-up (faked here - tests never open real ones)
import time as _time                                         # noqa: E402


def wait_for(n):
    """The pop-up runs on its own thread - give it a moment."""
    for _ in range(50):
        if len(_FakeNotifier.shown) >= n:
            return
        _time.sleep(0.02)


_FakeNotifier.shown.clear()
if hasattr(app, "_popup"):
    del app._popup
G.screen_size = lambda: (1920, 1080)
G.display_scaling = lambda: 175
app._warn_display()
wait_for(1)
check(len(_FakeNotifier.shown) == 1
      and _FakeNotifier.shown[0][0] == "Windows scaling is 175%"
      and "Settings" in _FakeNotifier.shown[0][1]
      and "150% or less" in _FakeNotifier.shown[0][1],
      f"175%: one pop-up, naming 175%, what works and where to fix it ({_FakeNotifier.shown})")
app._warn_display()
wait_for(2)
check(len(_FakeNotifier.shown) == 1,
      "a second warning within a minute does NOT pop up again")
app._popup.last = 0.0                         # a minute later...
for pct in (100, 125, 150):
    G.display_scaling = lambda pct=pct: pct
    app._warn_display()
    wait_for(2)
    check(len(_FakeNotifier.shown) == 1, f"at {pct}% there is no pop-up")
G.display_scaling = lambda: 100
G.screen_size = lambda: (1280, 1024)
app._warn_display()
wait_for(2)
check(len(_FakeNotifier.shown) == 2 and "1280" in _FakeNotifier.shown[1][0],
      "a wrong screen shape pops up too")
app._popup.last = 0.0
app._popup.open = True                        # one already on screen
G.display_scaling = lambda: 175
app._warn_display()
wait_for(3)
check(len(_FakeNotifier.shown) == 2, "never two pop-ups at once")
app._popup.open = False

# a weapon setup only fits the layout it was made on: after a change of
# scaling (or screen) the app must say so, once, in plain words
G.screen_size = lambda: (1920, 1080)
app._popup.last = 0.0
_FakeNotifier.shown.clear()
real_ai = G.ai_available
G.ai_available = lambda: False      # a PC without text recognition: old way
kept_cal = app.cal
app.cal = dict(kept_cal or {}, layout=[1920, 1080])
G.display_scaling = lambda: 100
before = app.txt._textbox.get("1.0", "end").count("weapon setup was made")
app._warn_display()
wait_for(1)
check(app.txt._textbox.get("1.0", "end").count("weapon setup was made") == before
      and not _FakeNotifier.shown, "same layout as the setup: nothing said")
G.display_scaling = lambda: 150
app._warn_display()
app.update()
wait_for(1)
check(app.txt._textbox.get("1.0", "end").count("weapon setup was made") == before + 1,
      "setup made at 100%, now 150%: the log says to redo the weapon setup")
check(app._state_title == "Redo the weapon setup",
      f"...the card says so too ({app._state_title!r})")
check(len(_FakeNotifier.shown) == 1 and _FakeNotifier.shown[0][0] == "Redo the weapon setup",
      f"...and one pop-up ({_FakeNotifier.shown})")
app.cal = dict(kept_cal or {}, layout=[1920, 720])
app._popup.last = 0.0
before = app.txt._textbox.get("1.0", "end").count("weapon setup was made")
app._warn_display()
check(app.txt._textbox.get("1.0", "end").count("weapon setup was made") == before,
      "a setup MADE at 150% is fine at 150%")

# with the AI (the default): no pop-up, no "redo" - the next run reads it
G.ai_available = lambda: True
app.cal = dict(kept_cal or {}, layout=[1920, 1080])
app._popup.last = 0.0
_FakeNotifier.shown.clear()
before = app.txt._textbox.get("1.0", "end").count("AI setup: the screen changed")
app._warn_display()
app.update()
wait_for(1)
check(app.txt._textbox.get("1.0", "end").count("AI setup: the screen changed")
      == before + 1, "AI: a changed screen says the AI reads the picker again")
check(app._state_title == "Screen changed",
      f"...the card says 'Screen changed' ({app._state_title!r})")
check(not _FakeNotifier.shown, f"...and no pop-up ({_FakeNotifier.shown})")
G.ai_available = real_ai
app.cal = kept_cal
G.display_scaling, G.screen_size = real_scaling, real_size

# a run stopped within a second must report ITS length, not the last run's
import time                                                  # noqa: E402
app.running, app.session_start = True, time.time() - 7200    # run A: 2h
app.log("started - F2 stops it")
app.running, app.session_start = False, None
app.log("stopped")
check("Ran 2h" in app.lbl_detail.cget("text"), "a 2h run reports 2h")
app.running, app.session_start = True, time.time()           # run B: instant
app.log("started - F2 stops it")
app.running, app.session_start = False, None
app.log("stopped")
check("Ran 0s" in app.lbl_detail.cget("text"),
      f"an instant stop reports ~0s, not the last run "
      f"({app.lbl_detail.cget('text')!r})")

# 1.1 Activity filter: a filtered view never breaks the 'All' feed
app._set_feed_filter("Loadouts")
app.log("  done, back to jumping")
app.log("in the hub - joining FFA")
check("Picked a loadout" in app.feed._textbox.get("1.0", "1.end"),
      "Loadouts filter: the newest loadout is on top")
check("Joining" not in app.feed._textbox.get("1.0", "end"),
      "...and other events are left out")
app._set_feed_filter("All")
check("Joining Free For All" in app.feed._textbox.get("1.0", "1.end")
      and app._feed_rows == len(app._feed_items),
      "back on All: the newest event of any kind is on top again")
app.log("in the hub - joining FFA")
check("×2" in app.feed._textbox.get("1.0", "1.end"),
      "...and repeats still merge after a filter was used")

# 1.1 Log page: problem lines are coloured as they arrive
app.log("PAUSED - Roblox is not the focused window")
tb = app.txt._textbox
last = int(tb.index("end-1c").split(".")[0]) - 1
check("warn" in tb.tag_names(f"{last}.12"), "a PAUSED line is amber on the Log page")
app._set_log_mode("Problems")
app.log("in the hub - joining FFA")
last = int(tb.index("end-1c").split(".")[0]) - 1
check("hide" in tb.tag_names(f"{last}.0"), "Problems view hides an ordinary line")
app._set_log_mode("All")
check("hide" not in tb.tag_names(f"{last}.0"), "...and All shows it again")

# 1.1 the WHILE IT RUNS switches are saved now
app.sw_shots.toggle()
check(G.load_settings().get("save_shots") is False,
      "turning Save screenshots off is remembered")

# 1.1 polish: the shimmer follows the run's state, never a stored flag
app._run_mode, app._state_title, app._dot_colour = "RUNNING", "In a match", G.GREEN
check(app._shimmer_mode() == "run", "running: the shimmer runs")
app._state_title = "Paused"
check(app._shimmer_mode() == "amber", "paused: the shimmer turns amber")
app._run_mode, app._state_title, app._dot_colour = "IDLE", "Ready", G.MUTED
check(app._shimmer_mode() is None, "idle: no shimmer")
app._updating, app._state_detail = True, "Downloading · 42% of 60 MB"
check(app._shimmer_mode() == ("bar", 42), "downloading: a 42% bar")
app._updating = False
app.settings["motion"] = False
check(app._anim_delay() == 300, "Animations off: the clock idles at 300 ms")
app.settings["motion"] = True

# toasts: a run's own lines never raise one; the few that should, do
app._toast_hide()
for line, _t, _f in SEQ:
    app.log(line)
check(not app._toast_w.winfo_manager(), "a run's log lines show no toast")
app.log("stop the macro first")
check(app._toast_w.winfo_manager() == "place"
      and "Stop the macro" in app._toast_text.cget("text"),
      "'stop the macro first' shows a toast")
app._toast_hide()

# sidebar badges: unread Activity rows, cleared by looking
app._show_page("home")
app.log("  done, back to jumping")
check(app._unread > 0 and app._nav["activity"]["badge"][0] is not None,
      "a new feed row puts a count on Activity")
app._show_page("activity")
check(app._unread == 0 and app._nav["activity"]["badge"][0] is None,
      "...and opening Activity clears it")
app._show_page("home")
app.log("stopped on an error: test")
check(app._log_alert and app._nav["log"]["badge"][0] is not None,
      "an error line puts a red dot on Log")
app._show_page("log")
check(not app._log_alert, "...cleared once the Log page is opened")

# the narrow rail, and the footer on a short window
app._layout_for(700, 560)
check(app._rail, "under 830 across: the rail")
app._layout_for(840, 560)
check(app._rail, "830-850: stays as it was (no flicker while dragging)")
app._layout_for(900, 560)
check(not app._rail and app._foot_shown, "from 850: the full sidebar")
app._layout_for(900, 510)
check(not app._foot_shown and app.lnk_update.winfo_manager() == "",
      "under 520 high the footer goes; the update link keeps its own state")
app._layout_for(985, 550)

# the window comes back where it was - unless that's off every screen now
app.settings["window"] = {"w": 900, "h": 600, "x": 100, "y": 100}
check(app._saved_window(1.0) is not None, "a saved on-screen window is reused")
app.settings["window"] = {"w": 900, "h": 600, "x": -40000, "y": 100}
check(app._saved_window(1.0) is None, "a window off every screen is not")
app.settings["window"] = {"w": 900, "h": 600, "x": 100, "y": 100}
app.settings["remember"] = False
check(app._saved_window(1.0) is None, "Remember off: never reused")
app.settings.pop("window")
app.settings["remember"] = True

# Ctrl+T in a text box toggles the pin - and does NOT also swap the last
# two characters (Tk's Entry class binding: 0.82 would become 0.28)
# A key event only reaches a window that has keyboard focus, and the test
# window must never take focus - so this walks the entry's bindtags the way
# Tk dispatches a key press (widget, Entry class, root, all; a "break"
# stops the rest), running the real bound scripts.
app.tk.eval(r"""
proc ::gm_key {w seq} {
    set subs [list %W $w %K t %A ?? %N 116 %# 0 %b ?? %f ?? %h ?? %k 84 \
                   %s 4 %t 0 %T 2 %w ?? %x 0 %y 0 %X 0 %Y 0 %D ?? %E 0 %d ??]
    foreach tag [bindtags $w] {
        set s [bind $tag $seq]
        if {$s eq ""} continue
        set code [catch {uplevel #0 [string map $subs $s]} msg]
        if {$code == 3} return
        if {$code == 1} { error $msg }
    }
}
""")
pins = []
app._toggle_pin = lambda: pins.append(1)       # count, don't touch topmost
old_thresh = app.e_thresh.get()
for ent in (app.e_thresh, app.e_log, app.e_hook, app.e_uid):
    ent.delete(0, "end")
    ent.insert(0, "0.82")
    ent._entry.icursor("end")
    before = len(pins)
    app.tk.call("::gm_key", str(ent._entry), "<Control-t>")
    name = [k for k, v in vars(app).items() if v is ent][0]
    check(len(pins) == before + 1 and ent.get() == "0.82",
          f"Ctrl+T in {name}: pin toggled once, text kept "
          f"({len(pins) - before} toggles, {ent.get()!r})")
    ent.delete(0, "end")
del app._toggle_pin
app.e_thresh.insert(0, old_thresh)

# Ctrl+<digit> opens that page (through the real root binding)
third = list(G.GlassMacro.PAGE_INFO)[2]
app._show_page("home")
app.tk.call("::gm_key", str(app), "<Control-Key-3>")
check(app._page == third, f"Ctrl+3 opens {third} (on {app._page!r})")
app._show_page("home")

# a pinned full sidebar only where it fits
old_side = app.settings.get("sidebar")
app.settings["sidebar"] = "full"
app._layout_for(700, 500)
narrow = app._rail
app._layout_for(985, 550)
check(narrow and not app._rail,
      f"full sidebar pin: rail at 700 wide, full at 985 "
      f"(rail {narrow} / {app._rail})")
if old_side is None:
    app.settings.pop("sidebar", None)
else:
    app.settings["sidebar"] = old_side
app._layout_for(985, 550)

# removing the link or switching alerts off drops what is still queued
FAKE_HOOK = ("https://discord.com/api/webhooks/" + "1" * 18 + "/"
             + "a" * 68)
for how in ("remove", "switch off"):
    s = G.WebhookSender(FAKE_HOOK)
    s._start = lambda: None                 # no thread: nothing ever runs
    s.enqueue({"embed": G.build_embed("start", "t", "", 0, [], "f"),
               "mention": None})
    app._sender = s
    if how == "remove":
        app._hook_remove()
    else:
        app.sw_hook.deselect()
        app._hook_switched()
    check(s.dead and s.pump() == [] and app._sender is None,
          f"alerts {how}: queued alerts dropped (dead={s.dead})")

# the update notice is shown once, however many checks find it
seen = []
real_log = app.log
app.log = lambda m: seen.append(str(m))
app._ask_update = lambda: None
app._show_update("9.8.7", G.RELEASES_URL)
app._show_update("9.8.7", G.RELEASES_URL)
check(sum("update available" in m for m in seen) == 1,
      f"update found twice is announced once "
      f"({sum('update available' in m for m in seen)} lines)")
app.log = real_log
del app._ask_update
app.destroy()

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
