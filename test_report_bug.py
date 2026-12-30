"""Check Report a bug (1.3.1): what it copies, what it opens, and that the
Windows user name and webhook links never end up in a public bug report.
Offline: nothing is opened, the real clipboard is never touched.

    python test_report_bug.py

Sandboxed: LOCALAPPDATA points at a temp folder before import, the global
keyboard hook is faked, os.startfile and the clipboard go to lists.
"""
import os
import sys
import tempfile
import urllib.parse

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_bug_")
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
G._send = lambda inp: None                # nothing reaches Windows' input
OPENED = []
G.os.startfile = lambda target, *a, **k: OPENED.append(str(target))
G.roblox_hwnd = lambda: None              # whatever this PC is running

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


# ---- the user name and webhooks come out ----------------------------------
S = G.scrub_private
line = (r"could not save C:\Users\José Müller\AppData\Local\GlassMacro"
        r"\calibration.json: [Errno 13] Permission denied")
out = S(line, user="")
check("José" not in out and r"C:\Users\<you>\AppData\Local\GlassMacro" in out
      and out.endswith("[Errno 13] Permission denied"),
      "an accented name with a space comes out of a path, the rest stays")
check(S("C:/Users/Иван/Desktop/x.png", user="") == "C:/Users/<you>/Desktop/x.png",
      "a Russian name in a forward-slash path too")
check(S(r"c:\users\BOB\appdata", user="") == r"c:\users\<you>\appdata",
      "any case of C:\\Users")
check(S(r"saved to D:\Games\Marcus\shots\pick.png", user="marcus")
      == r"saved to D:\Games\<you>\shots\pick.png",
      "the name as a folder somewhere else is taken out too")
check(S("Marcus picked the launcher", user="marcus")
      == "Marcus picked the launcher",
      "...but not where it is just a word")
check(S(r"D:\ab\x", user="ab") == r"D:\ab\x",
      "a 2-letter name is too short to tell from a folder - left alone")
hook = "https://discord.com/api/webhooks/123456789/AbC-dEf_gh"
check(hook not in S(f"posted to {hook} ok", user="")
      and "<webhook link>" in S(f"posted to {hook} ok", user=""),
      "a Discord webhook link is blanked")
check("webhooks" not in S("https://canary.discordapp.com/api/webhooks/1/x",
                          user=""), "...on discordapp and canary too")
plain = "picked Random x3 and the Grenade Launcher in 2.4 s"
check(S(plain, user="marcus") == plain, "an ordinary line is untouched")

# ---- the end of the log ---------------------------------------------------
tmp = tempfile.mkdtemp(prefix="glass_tail_")
missing = os.path.join(tmp, "nope.txt")
check(G.log_tail(missing) == [], "no log.txt - nothing, no crash")
small = os.path.join(tmp, "small.txt")
with open(small, "w", encoding="utf-8") as fh:
    fh.write("one\n\ntwo\nthree\n")
check(G.log_tail(small, 2) == ["two", "three"], "the last lines, blanks skipped")
big = os.path.join(tmp, "big.txt")
with open(big, "wb") as fh:
    for i in range(40000):                       # ~1 MB, well past what it reads
        fh.write(f"2026-12-16 21:00:00  line number {i:05d} é\n".encode("utf-8"))
    fh.write(b"bad bytes \xff\xfe here\n")
tail = G.log_tail(big, 80)
check(len(tail) == 80 and tail[-1].startswith("bad bytes")
      and tail[-2].endswith("line number 39999 é")
      and all(t.startswith("2026") for t in tail[:-1]),
      "a 1 MB log: the last 80 whole lines, broken bytes don't stop it")
check(G.windows_name().startswith("Windows 1") and "build" in G.windows_name(),
      "Windows and its build: " + G.windows_name())

# ---- the button ----------------------------------------------------------
app = G.GlassMacro()
app.withdraw()
app.update()
CLIP = []
app.clipboard_clear = lambda: CLIP.clear()
app.clipboard_append = lambda s, **k: CLIP.append(s)
TOASTS = []
real_toast = app._toast
app._toast = lambda text, kind="info", **k: (TOASTS.append((text, kind)),
                                             real_toast(text, kind, **k))

check(app.btn_log_bug.cget("command") == app._report_bug,
      "the Log page has Report a bug")
app.log(r"could not open C:\Users\José Müller\AppData\Local\GlassMacro\x.png")
app.log(f"webhook test to {hook}")
app.log("LAST LINE before the report")
OPENED.clear()
app._report_bug()
app.update()
url = OPENED[-1] if OPENED else ""
q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
check(len(OPENED) == 1 and url.startswith(G.ISSUES_NEW_URL + "?")
      and url.startswith("https://github.com/Ariliux/GlassMacro/issues/new?"),
      "opens a new issue on GlassMacro's own GitHub")
body = q.get("body", [""])[0]
check(q.get("title") == ["Bug: "] and "What happened?" in body
      and "Ctrl+V" in body, "with a title and a body that says to paste")
check("José" not in url and "LAST LINE" not in url and "Screen" not in url,
      "the link carries no log and nothing about the PC")
clip = CLIP[-1] if CLIP else ""
check(clip.startswith("```\n") and clip.endswith("\n```"),
      "the clipboard holds a code block")
check(f"GlassMacro {G.APP_VER}" in clip and "% scaling" in clip
      and "Screen " in clip and "Roblox not open" in clip
      and "Weapon setup " in clip and "Windows 1" in clip,
      "version, Windows, screen, scaling, Roblox and setup are in it")
check("LAST LINE before the report" in clip and "lines of log.txt" in clip,
      "and the end of the log, newest line included")
check("José" not in clip and "Müller" not in clip and r"\Users\<you>" in clip,
      "the user name from the log is taken out")
check(hook not in clip and "<webhook link>" in clip,
      "the webhook link from the log is taken out")
check(TOASTS and "Ctrl+V" in TOASTS[-1][0] and TOASTS[-1][1] == "ok",
      "a toast says it's copied and to paste it")

# Roblox open in fullscreen shows as that
G.roblox_hwnd = lambda: 123
G.roblox_fullscreen = lambda h: True
check("Roblox fullscreen" in app._bug_info(), "Roblox open fullscreen")
G.roblox_fullscreen = lambda h: False
check("Roblox windowed" in app._bug_info(), "Roblox open in a window")
G.roblox_hwnd = lambda: None

# GitHub can't be opened: no crash, says so
def no_open(*a, **k):
    raise OSError("no browser")
G.os.startfile = no_open
TOASTS.clear()
try:
    app._report_bug()
    ok = True
except Exception:
    ok = False
check(ok and TOASTS and TOASTS[-1][1] == "warn"
      and "copied" in TOASTS[-1][0], "no browser: a warning, info still copied")
G.os.startfile = lambda target, *a, **k: OPENED.append(str(target))

# the clipboard fails: GitHub still opens, saying where to copy from
def no_clip(*a, **k):
    raise RuntimeError("clipboard busy")
app.clipboard_append = no_clip
OPENED.clear()
TOASTS.clear()
app._report_bug()
body = urllib.parse.parse_qs(urllib.parse.urlsplit(
    OPENED[-1] if OPENED else "").query).get("body", [""])[0]
check(OPENED and "Log page" in body and "Ctrl+V" not in body,
      "clipboard busy: the report says to copy from the Log page instead")
app.destroy()

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
