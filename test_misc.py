"""Check the 1.3 Misc page: themes, fonts, chat messages and the restart.
Offline, nothing is typed, clicked or started.

    python test_misc.py

Sandboxed: LOCALAPPDATA points at a temp folder before import, the global
keyboard hook is faked, and every key press the chat would make goes to a
list instead of Windows. The restart is a fake Popen - no copy is started.
"""
import ctypes
import os
import re
import sys
import tempfile

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_misc_")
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
# nothing may reach Windows' input queue from this test
SENT = []
G._send = lambda inp: SENT.append(inp)

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


# ---- chat: what gets pressed --------------------------------------------------
S, E = G.SCAN_SLASH, G.SCAN_ENTER
check(G.chat_steps("macro is yes") == [
    ("key", S), ("wait", G.CHAT_OPEN_WAIT), ("type", "macro is yes"),
    ("wait", 0.5), ("key", E)],
    "start message: / then type, Enter half a second later")
check(G.chat_steps("glass so hard :sob") == [
    ("key", S), ("wait", G.CHAT_OPEN_WAIT), ("type", "glass so hard :sob"),
    ("wait", 0.5), ("key", E), ("wait", 0.4), ("key", E)],
    "ending in :sob - Enter picks the emoji, Enter again 0.4 s later sends")
check(G.chat_steps(":sob")[-1] == ("key", E)
      and [s for s in G.chat_steps(":sob") if s == ("key", E)].__len__() == 2,
      "just an emoji code is two Enters too")
check(len([s for s in G.chat_steps("so sad :sob:") if s == ("key", E)]) == 1,
      "a closed :sob: is already an emoji - one Enter")
check(len([s for s in G.chat_steps(":sob in the middle") if s == ("key", E)])
      == 1, "an emoji code that isn't last - one Enter")
check(len([s for s in G.chat_steps("ratio:sob") if s == ("key", E)]) == 1,
      "a colon stuck to a word isn't an emoji code")
check(G.chat_steps("") == [] and G.chat_steps("   \n ") == []
      and G.chat_steps(None) == [], "an empty message presses nothing")
check(G.clean_chat("  two\nlines\tand  spaces ") == "two lines and spaces",
      "a line break would send half - the message is one line")
check(len(G.clean_chat("x" * 500)) == G.CHAT_MAX == 200,
      "cut to Roblox's 200 letters")

# ---- chat: send_chat gives up the moment Roblox isn't in front ---------------
log = []
ok = G.send_chat("hi :sob", lambda: True, sleep=lambda s: log.append(("wait", s)),
                 key=lambda sc: log.append(("key", sc)),
                 char=lambda c: log.append(("char", c)))
typed = "".join(x[1] for x in log if x[0] == "char")
check(ok and typed == "hi :sob" and log[0] == ("key", S)
      and log[-1] == ("key", E) and log.count(("key", E)) == 2,
      "the whole message: /, every letter, two Enters")

for cut in (1, 4, 9):
    log, n = [], [0]

    def still():
        n[0] += 1
        return n[0] <= cut
    ok = G.send_chat("glass so hard :sob", still, sleep=lambda s: None,
                     key=lambda sc: log.append(("key", sc)),
                     char=lambda c: log.append(("char", c)))
    check(not ok and ("key", E) not in log,
          f"focus lost after {cut} checks - stops, never presses Enter")
check(not G.send_chat("", lambda: True, sleep=lambda s: None,
                      key=lambda sc: 1 / 0, char=lambda c: 1 / 0),
      "an empty message presses nothing at all")

# ---- chat: real key events, into the fake _send --------------------------------
ev = G.char_keys("a")
check(all(not f & G.KEYEVENTF_UNICODE for _vk, _sc, f in ev) and len(ev) == 2
      and all(f & G.KEYEVENTF_SCANCODE for _vk, _sc, f in ev),
      "'a' is a real key press (scancode), not pasted text")
ev = G.char_keys("A")
check(len(ev) == 4 and ev[0][1] == G.SCAN_LSHIFT
      and ev[-1][1] == G.SCAN_LSHIFT and ev[-1][2] & G.KEYEVENTF_KEYUP,
      "'A' holds Shift around the key")
ev = G.char_keys("\U0001F62D")                            # the sob emoji itself
check(len(ev) == 4 and all(f & G.KEYEVENTF_UNICODE for _vk, _sc, f in ev),
      "a pasted emoji goes as Unicode (two halves, down and up)")
ev = G.char_keys(":")
check(all(f & G.KEYEVENTF_SCANCODE for _vk, _sc, f in ev),
      "':' is a key press too (Shift + ;)")
# 1.3.0 bug hunt: with Caps Lock on, the message came out in flipped case
ev = G.char_keys("a", caps=True)
check(len(ev) == 4 and ev[0][1] == G.SCAN_LSHIFT,
      "Caps Lock on: a small 'a' holds Shift (Caps Lock alone would make it 'A')")
ev = G.char_keys("A", caps=True)
check(len(ev) == 2 and all(sc != G.SCAN_LSHIFT for _vk, sc, _f in ev),
      "Caps Lock on: a capital 'A' is the plain key")
check(G.char_keys(":", caps=True) == G.char_keys(":")
      and G.char_keys("1", caps=True) == G.char_keys("1"),
      "Caps Lock changes letters only - ':' and '1' type the same")
check("char_keys(ch, caps_lock_on())" in open(
          os.path.join(HERE, "glassmacro.py"), encoding="utf-8").read(),
      "typing reads the real Caps Lock")
SENT.clear()
G.type_char("x")
# 2 key events, or 4 with Shift when this PC's Caps Lock happens to be on
check(len(SENT) == len(G.char_keys("x", G.caps_lock_on()))
      and SENT[0].type == G.INPUT_KEYBOARD,
      "type_char sends through SendInput (here: the fake)")

# ---- themes -------------------------------------------------------------------
HEX = re.compile(r"^#[0-9a-f]{6}$")
base = dict(G._BASE_COLOURS)
for name in G.THEMES:
    used = G.apply_theme(name)
    vals = []
    for n in G.THEMED:
        v = getattr(G, n)
        vals += list(v) if isinstance(v, tuple) else [v]
    lum = lambda c: sum(int(c[i:i + 2], 16) for i in (1, 3, 5)) / 765
    check(used == name and all(HEX.match(v) for v in vals)
          and lum(G.TEXT) > 0.8 and lum(G.BG) < 0.1
          and G.GREEN == "#4ade80" and G.RED == "#f87171"
          and G.AMBER == "#fbbf24",
          f"{name}: every colour valid, text light on dark, status colours kept")
G.apply_theme("Ruby")
ruby = G.ACCENT
check(ruby != base["ACCENT"] and G.DAY_BAR != base["DAY_BAR"],
      "Ruby really changes the accent and the chart")
check(G.apply_theme("no such theme") == "Glass"
      and all(getattr(G, n) == base[n] for n in G.THEMED),
      "an unknown theme is Glass - and Glass is exactly the original colours")
G.apply_theme("Ghost")
r, g, b = (int(G.ACCENT[i:i + 2], 16) for i in (1, 3, 5))
check(r == g == b, "Ghost is grey")
G.apply_theme("Glass")
check(G.tint("#5ecbff") == "#5ecbff", "Glass leaves colours alone")

# ---- fun numbers -------------------------------------------------------------
check("touch grass" in G.fun_facts(0, 0, 0, 0)[0], "nothing yet: go touch grass")
f = G.fun_facts(5400 * 3, 12, 4, 2)
check("3.0 Shrek movies" in f[0] and any("12 Grenade" in x for x in f)
      and any("2 runs" in x for x in f), "Shrek movies, launchers, runs")
check(G._amount(1234.4) == "1,234" and G._amount(2.5) == "2.5",
      "numbers read well: 2.5, then 1,234")

# ---- the app: defaults ---------------------------------------------------------
app = G.GlassMacro()
app.withdraw()
app.update()
check("misc" in app._pages and app.PAGE_INFO["misc"][0] == "Misc",
      "there is a Misc page")
check(list(app.PAGE_INFO)[9] == "misc" and app.bind("<Control-Key-0>"),
      "Misc is the 10th page - Ctrl+0")
ch = app.settings["chat"]
check(ch == {"on": False, "start": "", "rejoin": "glass wrap so hard :sob",
             "opt_in": True}
      and app.sw_chat.get() == 0,
      "chat is OFF when downloaded (1.3.2)")
check(app.e_chat["start"].get() == ""
      and app.e_chat["rejoin"].get() == "glass wrap so hard :sob",
      "the boxes show the messages")
# a player who never touched the boxes moves to the new messages; one who
# typed their own keeps it
app.settings["chat"] = {"on": True, "start": "macro is yes",
                        "rejoin": "glass so hard :sob"}
app._settings_defaults()
check(app.settings["chat"] == {"on": False, "start": "", "opt_in": True,
                               "rejoin": "glass wrap so hard :sob"},
      "the old untouched messages (macro is yes) move to the new ones, off")
app.settings["chat"] = {"on": False, "start": "hi", "rejoin": "gg"}
app._settings_defaults()
check(app.settings["chat"] == {"on": False, "start": "hi", "rejoin": "gg",
                               "opt_in": True},
      "messages the player typed are kept")
app.settings["chat"] = dict(ch)
check(app._theme_name == "Glass" and not app.restart_bar.winfo_manager(),
      "Glass theme, nothing waiting for a restart")

# ---- the app: picking a theme and a font ---------------------------------------
app._theme_picked("Toxic")
check(G.load_settings().get("theme") == "Toxic"
      and app.restart_bar.winfo_manager()
      and "Toxic" in app.lbl_restart.cget("text"),
      "picking Toxic saves it and offers Restart now")
check(app._swatches["Toxic"].cget("border_color") == G.TEXT
      and app._swatches["Glass"].cget("border_color") == G.CARD,
      "the picked swatch has the ring")
app._theme_picked("Glass")
check(not app.restart_bar.winfo_manager(), "back to Glass: no restart needed")
fam = next((f for f in G.FONT_CHOICES if f in app._font_families), None)
if fam:
    app._font_picked(fam)
    check(G.load_settings().get("font") == fam
          and app.restart_bar.winfo_manager()
          and app._font_sample.cget("family") == fam,
          f"picking {fam} saves it and previews it")
    app._font_picked(app.FONT_NORMAL)
    check(G.load_settings().get("font") == ""
          and not app.restart_bar.winfo_manager(), "Normal font again")

# ---- the app: chat settings --------------------------------------------------
app.sw_chat.deselect()
app._chat_switched()
check(G.load_settings()["chat"]["on"] is False, "turning chat off is saved")
said = []
real_send = G.send_chat
G.send_chat = lambda text, ok, **k: said.append(text) or True
app.running = True
check(app._chat("start", lambda m: None, ok=lambda: True) is False
      and not said, "chat off: says nothing")
app.sw_chat.select()
app._chat_switched()
app._entry_set(app.e_chat["start"], "hello")
app._chat_save("start", True)
check(app._chat("start", lambda m: None, ok=lambda: True) is True
      and said == ["hello"], "chat on: says the start message")
check(app._chat("start", lambda m: None, ok=lambda: False) is False
      and len(said) == 1, "Roblox not in front: says nothing")
app._entry_set(app.e_chat["rejoin"], "  gg   ez :skull ")
app._chat_save("rejoin", True)
check(G.load_settings()["chat"]["rejoin"] == "gg ez :skull"
      and app.e_chat["rejoin"].get() == "gg ez :skull",
      "an edited message is saved tidied")
app._chat("rejoin", lambda m: None, ok=lambda: True)
check(said[-1] == "gg ez :skull", "...and that's what it says")
app._entry_set(app.e_chat["start"], "")
app._chat_save("start", True)
n = len(said)
check(G.load_settings()["chat"]["start"] == ""
      and app._chat("start", lambda m: None, ok=lambda: True) is False
      and len(said) == n, "an emptied message says nothing")
app._chat_try("start")
check("empty" in app.lbl_chat.cget("text"), "Try it on an empty message says so")
app._entry_set(app.e_chat["start"], "hello")
app._chat_save("start", True)
app._chat_try("start")
check("Stop GlassMacro first" in app.lbl_chat.cget("text"),
      "Try it never types while a run is using the keyboard")
# 1.3.0 bug hunt: Start pressed DURING Try it's 3-second countdown
app.running = False
n = len(said)
real_after, real_focused = app.after, G.focused
G.focused = lambda: True


def after_then_start(ms, fn=None, *a):
    app.running = True                  # Start went in during the countdown
    return fn() if fn else None


app.after = after_then_start
app._chat_try("start")
app.after = real_after
G.focused = real_focused
check(len(said) == n and "A run started" in app.lbl_chat.cget("text"),
      "Start during Try it's countdown: nothing is typed into the run")
app.running = False
G.send_chat = real_send

# ---- the run is wired up -------------------------------------------------------
src = open(os.path.join(HERE, "glassmacro.py"), encoding="utf-8").read()
worker = src[src.index("    def _run_worker(self):"):
             src.index("    def _snap(self, pos, gx, gy, tag, img=None):")]
check(worker.index('self._chat("start", wlog)') < worker.index("if at_hub():"),
      "the start message goes out right after the start, before joining")
check(worker.count("self._chat_after_join = True") == 1
      and 'self._chat("rejoin", wlog)' in worker
      and worker.index('self._chat("rejoin", wlog)')
      > worker.index('if self._pick(pos):'),
      "a reconnect arms the FFA message, said after the next loadout")
for fn in ("    def _roblox_closed_check(self, log):",
           "    def _frozen_check(self, log):"):
    body = src[src.index(fn):]
    body = body[:body.index("\n    def ", 10)]
    check(body.index("relaunch_roblox(") < body.index(
          "self._chat_after_join = True"),
          f"{fn.split('(')[0].split()[-1]} arms it after restarting Roblox")
join = src[src.index("    def rejoin_ffa(self, log):"):]
join = join[:join.index("\n    def ", 10)]
check("_chat_after_join" not in join
      and "        self._chat_after_join = False\n        self.val_picks" in src,
      "a plain join or a new run never arms it - only a disconnect does")
check(app.CHAT_ROWS[1][1] == "Back in Free For All after a disconnect",
      "the box says when it's said")

# ---- restart ------------------------------------------------------------------
cmd = G.restart_command(4321)
check(cmd[-2:] == ["--after", "4321"] and cmd[1].endswith("glassmacro.py"),
      "from source: python glassmacro.py --after <pid>")
calls = []
G.restart_self(77, popen=lambda c, **k: calls.append((c, k)))
check(calls and calls[0][0][-1] == "77"
      and calls[0][1]["env"].get("PYINSTALLER_RESET_ENVIRONMENT") == "1",
      "the new copy is its own one-file app, not a child of this one")
# 1.3.3: main() closes with REOPEN_CODE after Restart now; GlassMacro.exe opens it again
iss = open(os.path.join(HERE, "windows", "GlassMacro.iss"), encoding="utf-8-sig").read()
check(f"ReopenCode = {G.REOPEN_CODE};" in iss
      and G.SINGLE_INSTANCE_MUTEX in iss,
      "GlassMacro.exe and the app agree on the reopen code and the lock")
real_main = (G.claim_single_instance, G.rotate_log, G.GlassMacro, sys.argv)


class Closed:
    def mainloop(self):
        G._reopen = again


ended = []
for again in (False, True):
    G._reopen = False
    G.claim_single_instance = lambda: True
    G.rotate_log = lambda: None
    G.GlassMacro = Closed
    sys.argv = ["GlassMacro.exe", "--exe", "C:\\x\\GlassMacro.exe"]
    try:
        G.main()
        ended.append(0)
    except SystemExit as e:
        ended.append(e.code)
check(ended == [0, G.REOPEN_CODE]
      and os.environ.pop("GLASSMACRO_EXE") == "C:\\x\\GlassMacro.exe",
      f"closing is 0, Restart now is the reopen code ({ended})")
G.claim_single_instance, G.rotate_log, G.GlassMacro, sys.argv = real_main
G._reopen = False
app.update_idletasks()
check(G.pin_to_own_exe(ctypes.windll.user32.GetParent(app.winfo_id()),
                       "C:\\x\\GlassMacro.exe"),
      "Windows takes the taskbar pin that opens people's own GlassMacro.exe")
started, closed = [], []
G.restart_self = lambda pid, popen=None: started.append(pid)
app._close = lambda: closed.append(1)
app.running = True
app._restart_app()
check(not started and not closed, "Restart now does nothing mid-run")
app.running = False
app._restart_app()
check(started == [os.getpid()] and closed == [1],
      "Restart now starts the new copy and closes this one")
app.destroy()

# ---- a fresh start uses the saved theme and font ------------------------------
data = G.load_settings()
data["theme"] = "Ruby"
data["font"] = fam or ""
G.save_settings(data)
app = G.GlassMacro()
app.withdraw()
app.update()
check(app._theme_name == "Ruby" and G.ACCENT == ruby
      and app.cget("fg_color") == G.BG,
      "after a restart the whole window is Ruby")
check(app._font_name == (fam or "") and (not fam or app.F(13).cget("family") == fam),
      "...in the picked font")
check(not app.restart_bar.winfo_manager(), "nothing waiting any more")
app.destroy()
G.apply_theme("Glass")

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
