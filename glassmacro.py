"""GlassMacro - AFK Rivals FFA: pick Grenade Launcher + Random x3, then jump.

Why this exists rather than a coordinate macro: the weapon grid MOVES. The
"LIMITED TIME EVENT" banner pushes it down about a row, and Random sits
directly above Grenade Launcher in the same column - so a recorded click picks
the wrong weapon whenever the layout shifts. TinyTask replays coordinates and
cannot see that happen.

This finds the Random tile on screen and works out everything relative to it,
so the grid can sit wherever it likes. The picker appearing is also the signal
that a new round started, so no separate match-end detection is needed: picker
up means choose a loadout, picker down means hold jump, which respawns you and
skips end screens.
"""
import colorsys
import ctypes
import ctypes.wintypes as wintypes
import difflib
import json
import math
import os
import io
import queue
import re
import shutil
import sys
import subprocess
import threading
import time
import unicodedata

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageGrab, ImageTk

import customtkinter as ctk
import tkinter as tk
import tkinter.font as tkfont
import fkeys as keyboard          # only looks at the keys GlassMacro uses

APP_NAME, APP_VER = "GlassMacro", "1.3.3"

# Calibration lives in AppData, never beside the exe: an update replaces the
# files there, and the exe can be moved or deleted.
_LOCAL = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
DATA_DIR = os.path.join(_LOCAL, "GlassMacro")
# This was called Rivals AFK first. Carry an existing setup across once, so the
# rename does not quietly throw away someone's calibration. The screenshot
# folders are left behind - they are diagnostics, and can run to hundreds of MB.
_OLD_DIR = os.path.join(_LOCAL, "RivalsAFK")
if not os.path.isdir(DATA_DIR) and os.path.isdir(_OLD_DIR):
    try:
        shutil.copytree(_OLD_DIR, DATA_DIR,
                        ignore=shutil.ignore_patterns("picks", "stalls"))
    except Exception:
        pass
os.makedirs(DATA_DIR, exist_ok=True)


def resource(name):
    """A file shipped with the app: _MEIPASS is its FILES_DIR folder."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def own_exe():
    """The GlassMacro.exe people have and open. From 1.3.3 that one unpacks the
    app into LOCALAPPDATA\\GlassMacro\\app the first time, starts it with --exe
    <itself>, and uses those files again after that (windows/GlassMacro.iss).
    So sys.executable is only the unpacked copy: updates, pins and folders go
    by this one."""
    path = os.environ.get("GLASSMACRO_EXE", "")
    if getattr(sys, "frozen", False) and path.lower().endswith(".exe") \
            and os.path.isfile(path):
        return os.path.abspath(path)
    return os.path.abspath(sys.executable)


def unpacked_copy():
    """Is this the copy GlassMacro.exe unpacked and is waiting for?"""
    return bool(getattr(sys, "frozen", False)) and (
        own_exe().lower() != os.path.abspath(sys.executable).lower())


# Run from source, Windows groups the window under python and shows its icon on
# the taskbar, not ours. Not for the built exe: there the id comes from the exe
# path, and pin_to_own_exe() makes a pin open the GlassMacro.exe people have.
if not getattr(sys, "frozen", False):
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "GlassMacro.App")
    except Exception:
        pass
CAL_PATH = os.path.join(DATA_DIR, "calibration.json")
TEMPLATE_PATH = os.path.join(DATA_DIR, "random_tile.png")
# The launcher gets its own picture so the click can be CHECKED rather than
# trusted. Matching Random alone was not enough: one bad match put the click
# on Permafrost - a different row AND column - because every position is
# computed from that single anchor.
GL_TEMPLATE_PATH = os.path.join(DATA_DIR, "launcher_tile.png")
# Every pick gets photographed with a marker drawn where it clicked. Three
# runs picked Permafrost, Minigun and RPG - different rows AND columns each
# time - and no amount of adjusting an offset fixes a target that moves.
# The picture says what it actually saw.
SHOT_DIR = os.path.join(DATA_DIR, "picks")
STALL_DIR = os.path.join(DATA_DIR, "stalls")
# Nothing recognised for this long means something is on screen that no detector
# knows. A heartbeat reading "no picker (match 0.61)" for eight and a half hours
# says nothing about WHAT - so take a picture instead of a number.
STALL_AFTER = 300.0        # 5 minutes with nothing recognised
STALL_EVERY = 900.0        # then one more every 15
# Quiet that long, the AI checks the match is even running: an EMPTY server
# waits for players with its clock stuck (3:12-3:13 on 3 of the 6 real stall
# shots) and nothing ever happens there.
STUCK_LOOK_EVERY = 60.0    # read the match clock this often while quiet
STUCK_SAME_READS = 3       # the same time this many reads running (2 min)
STUCK_NO_CLOCK = 900.0     # or no match clock on screen at all this long
RUN_CLICK_GAP = 0.6        # a 2nd click on Start/Stop this soon is a double-click, not a new order

# A long stretch with nothing recognised is usually an EMPTY server - alive,
# nobody to kill you, so the picker never comes back. That is the best case, not
# a fault: the point is time in-game, and not dying is more of it. So it is left
# alone. (Rivals also reloads by itself; a red 0 0 means empty until you die.)
# A full screen PNG is a few MB and a long session takes hundreds of them, so
# only the most recent are kept. Stalls get a bigger allowance because they are
# the rare ones worth looking at.
KEEP_PICKS = 40
KEEP_STALLS = 60
# Every click on something it DETECTED (a dialog, a Join prompt) gets a picture
# too. A log line reading "clicking the right-hand button at (1190, 530)" was
# unexplainable afterwards - nothing showed what it had seen there.
EVENT_DIR = os.path.join(DATA_DIR, "events")
KEEP_EVENTS = 40


def trim_folder(folder, keep):
    """Delete all but the newest `keep` files. Never raises."""
    try:
        files = [os.path.join(folder, f) for f in os.listdir(folder)]
        files = [f for f in files if os.path.isfile(f)]
        files.sort(key=os.path.getmtime, reverse=True)
        for old in files[keep:]:
            try:
                os.remove(old)
            except Exception:
                pass
    except Exception:
        pass
# The in-window log dies with the app, which made an overnight run
# impossible to explain: eight hours of silence between the last pick and a
# disconnect, with no way to tell whether it was jumping at nothing or
# Roblox had simply lost focus. This file survives.
LOG_PATH = os.path.join(DATA_DIR, "log.txt")
# Jumping logs nothing, so a quiet stretch is ambiguous. A line every few
# minutes saying what it can see turns that into a readable record.
HEARTBEAT = 180.0

# Rivals. Retry on the "Connection Failed" dialog never actually reconnects, so
# the fallback is to close Roblox and rejoin the place directly through the
# roblox:// handler.
RIVALS_PLACE = "17625359962"


def save_cal(cal):
    """Write the calibration, dropping anything not JSON-safe.

    load_cal() parks the launcher template in this dict under "_gl_tile". It is
    a numpy array, so a plain json.dump throws PART WAY THROUGH and leaves a
    truncated file - which silently destroyed a whole calibration, ffa_path and
    all. Everything private starts with an underscore, so strip those.

    1.3.1: written to a .tmp first and swapped in whole, so a crash or power
    cut mid-save (the AI also saves DURING a run when it relearns the
    picker) can never leave a half-written setup; numpy numbers are saved
    as plain numbers instead of failing.
    """
    def plain(v):
        if hasattr(v, "tolist"):                 # numpy number or array
            return v.tolist()
        raise TypeError(f"can't save a {type(v).__name__} in the setup")
    data = {k: v for k, v in cal.items() if not k.startswith("_")}
    tmp = CAL_PATH + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, default=plain)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, CAL_PATH)


# OpenCV's own imread / imwrite can't open a path with letters like é, ü or
# Cyrillic on Windows - and every path here holds the Windows user name
# (AppData, and the temp folder the exe unpacks to). So pictures go through
# numpy + imdecode / imencode, which take any path.
def read_gray(path):
    """cv2.imread(path, IMREAD_GRAYSCALE) for any path. None if unreadable."""
    try:
        data = np.fromfile(path, dtype=np.uint8)
        if not data.size:
            return None
        return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    except Exception:
        return None


def write_png(path, img):
    """cv2.imwrite(path, img) for any path, and whole or not at all: written
    to a .tmp and swapped in, so a crash mid-write can't leave a broken
    template (load_cal then drops the whole setup). True if written."""
    tmp = path + ".tmp"
    try:
        ok, buf = cv2.imencode(".png", img)
        if not ok:
            return False
        with open(tmp, "wb") as fh:
            fh.write(buf.tobytes())
        os.replace(tmp, path)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
RELAUNCH_WAIT = 120.0       # at most this long for a restarted Roblox to
                            # load - it goes on the moment the hub shows
RECONNECT_WAIT = 60.0       # the same after clicking Reconnect
RELOAD_LEAST = 5.0          # never look sooner: the old window may linger
LOAD_SETTLE = 1.5           # the hub just showed - let its menus appear
# Start pressed with Roblox closed: the new Roblox is what you asked for, so
# it goes in front once you leave the keys this long (not KEEP_FRONT_IDLE's
# minute), at most this often. 7 Dec: Rivals loaded but wasn't the window in
# front, and the macro waited in silence for a hub it never looked at.
START_FRONT_IDLE = 2.0
START_FRONT_EVERY = 5.0
START_AWAY_TELL = 10.0      # Roblox not in front this long: say so in the log
LOAD_SLOW = 30.0            # in front this long with no hub: say so (+ picture)
# How long to watch for the weapon picker before deciding this is the main
# lobby. This is a GUESS, and a weak one: an FFA intermission looks exactly the
# same - in the game, waiting, no picker - so a short window makes the macro
# try to scroll a menu that is not there. Long enough that a match starting
# resolves it by itself. Replace this with a real lobby detector when there is
# a screenshot of the Play screen to work from.
JOIN_WATCH = 30.0

# After scrolling to the bottom the list settles slightly lower than where the
# cursor sat while the wheel was turning, so the click goes a little above the
# spot it scrolled at.
FFA_CLICK_UP = 20
# The final Play button sits slightly higher than the taught point when you are
# spectating a match in progress, which is where a join usually lands.
GO_CLICK_UP = 10

# The end of a round shows a scoreboard for ~20s and the next match starts on
# its own. The Join prompt can flash up during that, and clicking it cuts the
# transition short for no reason. So the button has to STAY there this long
# before it counts as actually being stuck in spectate.
JOIN_BUTTON_PATIENCE = 12.0

# After a match ends there is a scoreboard, then map choosing, then the next
# match - a minute of screens that are none of the macro's business. Acting
# during them is how it "chose" a map and then decided a map screen was a
# connection dialog and restarted Roblox. So for this long after the weapon
# picker was last seen, it does nothing but jump.
POST_MATCH_QUIET = 60.0

# After the last Play click, how long to wait for the weapon picker before
# deciding the join did not take, and how many times to walk the menu again.
# Clicking through the menu is not the same as landing in a match - it can end
# up spectating, with a "Join this game!" prompt and no picker.
REJOIN_CONFIRM = 10.0
# Spectate's Join this game: the picker takes a few seconds after the click.
# It used to click Join three times in four seconds and still keep the first
# 10 s deadline - the picker came up just after it, so it walked the menu
# again while already in the match (6 of 13 failed joins in a real log).
JOIN_RECLICK_GAP = 4.0      # never click Join again sooner than this
JOIN_PICKER_WAIT = 8.0      # after a Join click, wait at least this long
JOIN_LOOK_EVERY = 1.5       # joining, nothing by colour: the AI reads the screen
REJOIN_TRIES = 3

# Everything below was worked out on a real setup and is shipped so nobody else
# has to. The ONLY thing a new user teaches is where the weapons are, because
# that genuinely differs - the grid moves whenever an event adds or removes a
# weapon.
#
# The menu path is stored as FRACTIONS of the screen, not pixels, so it still
# lands correctly on a display that is not 1920x1080.
DEFAULT_FFA_FRAC = [
    [0.500000, 0.820370],   # Play, in the lobby
    [0.499479, 0.707407],   # Free For All, once scrolled to the bottom
    [0.584375, 0.697222],   # Play, on the Free For All screen
]
DEFAULT_THRESHOLD = 0.82
DEFAULT_RANDOMS = 3         # slots to fill after the launcher
DEFAULT_NUDGE3 = 20         # the third tab's Random sits this much higher
DEFAULT_GL_NUDGE = [0, 0]
DEFAULT_SCROLL_SECS = 4.0


def default_ffa_path():
    """The shipped menu path, in the 1080-tall picture (see VIRT_H)."""
    sw, sh = virt_size()
    return [[int(round(fx * sw)), int(round(fy * sh))]
            for fx, fy in DEFAULT_FFA_FRAC]

GRAB = 110              # px captured around the cursor during calibration
SETTLE = 0.45           # the menu animates in; clicking instantly misses
BETWEEN_CLICKS = 0.55
# 1.3.3: a pick watches the menu instead of waiting a fixed time after every
# click. Standing still in the picker got players killed before their first
# shot. On a real recording the next tab was on screen 1-3 frames after a click
# and changed 21-53% of the weapon grid; without a click nothing changed more
# than 10% of it (a tile lighting up under the mouse, icons still loading).
# SETTLE and BETWEEN_CLICKS are now the MOST it waits, for a slow PC.
PICK_CHANGED = 0.14         # this much of the grid is different: the click worked
PICK_STILL = 0.05           # less than this: the menu has stopped moving
PICK_LOOK_GAP = 0.03        # between two looks (a look itself takes ~25 ms)
PICK_READY = 0.06           # the new tab just showed: let it finish drawing
PICK_MOVE_SETTLE = 0.08     # a Random click; the launcher keeps MOVE_SETTLE
# Only long enough to stop it fighting the menu while that animates. It used
# to be 8s, which meant dying part way through choosing left the macro idle
# for the rest of the countdown while the picker sat open waiting. Against
# someone killing you the instant you spawn, even a couple of seconds is too
# long to be standing still.
REPICK_LOCKOUT = 1.0

_user32 = ctypes.windll.user32

# ---- same palette as SolariMacro, so the two tools look related -----------
# Ice on deep blue-black - glass, not the violet it shared with SolariMacro.
# Surfaces step up in brightness BG < PANEL < CARD < CARD_HI; with no shadows
# available in Tk, that layering plus a 1px border is the only depth there is.
ACCENT, ACCENT_SOFT, ACCENT_DEEP = "#5ecbff", "#a5e4ff", "#1f7fbf"
INK = "#06131d"                         # text on an accent-filled button
BG, PANEL, CARD, CARD_HI = "#070b11", "#0c121b", "#111a26", "#182334"
LINE, TEXT, SUBTLE, MUTED = "#203047", "#e8f0f8", "#8ea2b8", "#7389a0"
GREEN, RED, AMBER = "#4ade80", "#f87171", "#fbbf24"
VIOLET, VIOLET_SOFT = ACCENT, ACCENT_SOFT   # older call sites use these names


# ----------------------------------------------------------------- input ---
# SendInput, not PostMessage: Roblox reads gameplay input from Raw Input, which
# only reaches the focused window.
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE = 0x0001, 0x8000
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x0002, 0x0008
SCAN_SPACE = 0x39


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


def _send(inp):
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


# Roblox needs time to notice the cursor moved before the click lands. With
# only 20ms between the two, it still believed the mouse was wherever it had
# been sitting and selected THAT tile - which is why a screenshot could show the
# crosshair dead centre on Grenade Launcher while the game handed over
# Distortion, Minigun or RPG depending on where the mouse happened to rest.
MOVE_SETTLE = 0.14


def _move_rel(dx, dy):
    """One relative mouse move. This is what Roblox actually listens to."""
    _send(INPUT(type=INPUT_MOUSE,
                u=_UNION(mi=MOUSEINPUT(dx=int(dx), dy=int(dy), mouseData=0,
                                       dwFlags=MOUSEEVENTF_MOVE, time=0,
                                       dwExtraInfo=None))))


def move_to(x, y, tries=60, fast=False):
    """Walk the cursor to x,y with RELATIVE moves, correcting as it goes.

    Roblox takes mouse input from Raw Input, the same as the keyboard. Absolute
    SendInput moves and SetCursorPos both shift the Windows cursor without
    producing a raw event, so Roblox's own cursor never followed and it kept
    selecting whatever was under the position it still believed in.

    Relative moves do produce raw events. They also pass through pointer
    acceleration, so the distance asked for is not the distance travelled -
    hence stepping towards the target and re-reading the real cursor each time
    rather than computing one jump.

    x, y are in the 1080-tall picture (see VIRT_H); on a bigger or smaller
    screen they're scaled to real pixels here, with more steps for the
    longer way across.

    fast (the weapon picker): each step covers 40% of what is left, so a long
    way takes ~12 steps instead of ~30. Still corrected at every step.
    """
    s = screen_scale()
    if s != 1.0:
        x, y = int(round(x * s)), int(round(y * s))
        tries = int(round(tries * max(1.0, s)))
    for _ in range(tries):
        p = wintypes.POINT()
        _user32.GetCursorPos(ctypes.byref(p))
        dx, dy = int(x) - p.x, int(y) - p.y
        if abs(dx) <= 1 and abs(dy) <= 1:
            return True
        # Windows "enhance pointer precision" scales a delta by how fast it
        # looks, so one big step lands nowhere near where it was asked to.
        # Long moves go in chunks, and the last few pixels go one at a time,
        # where acceleration has no effect to apply.
        far = max(abs(dx), abs(dy))
        step = 40 if far > 120 else (12 if far > 30 else 3)
        if fast:
            step = max(step, min(160, int(far * 0.4)))
        sx = max(-step, min(step, dx))
        sy = max(-step, min(step, dy))
        _move_rel(sx, sy)
        time.sleep(0.010)
    p = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(p))
    return abs(p.x - int(x)) <= 3 and abs(p.y - int(y)) <= 3


def click(x, y, settle=0.05, move_settle=None, fast=False, look=None):
    """Move there for real, then press. False if the cursor never arrived.

    move_settle overrides MOVE_SETTLE for a press where the cursor is already
    sitting on the spot (nothing moved, so there is nothing for Roblox to catch
    up on; nudge_in_place still makes it look again). look() runs once the
    cursor is there, just before the press; its time is part of that wait."""
    how = {"fast": True} if fast else {}
    if not move_to(x, y, **how):
        # the real mouse got bumped on the way: one more go before giving up
        time.sleep(0.1)
        if not move_to(x, y, **how):
            return False
    wait = MOVE_SETTLE if move_settle is None else move_settle
    if look:
        there = time.perf_counter()
        look()
        wait = max(0.0, wait - (time.perf_counter() - there))
    time.sleep(wait)
    nudge_in_place()
    for flags in (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP):
        _send(INPUT(type=INPUT_MOUSE,
                    u=_UNION(mi=MOUSEINPUT(dx=0, dy=0, mouseData=0,
                                           dwFlags=flags, time=0,
                                           dwExtraInfo=None))))
        time.sleep(0.04)
    time.sleep(settle)
    return True


def nudge_in_place():
    """One pixel over and straight back, just before a press.

    Roblox only re-reads what is under its cursor when the mouse MOVES. A
    menu that animated in under a cursor that had already stopped (the
    picker opening where the last pick left the mouse, the next tab sliding
    in) could take the press as if it landed on what was there a moment
    before. A fresh move right before the press makes it look again. One
    pixel is below anything pointer acceleration changes, so it ends where
    it started.
    """
    _move_rel(1, 0)
    time.sleep(0.015)
    _move_rel(-1, 0)
    time.sleep(0.03)


MOUSEEVENTF_WHEEL = 0x0800


# The scroll watches the list and ends once it can't go any further. On a real
# recording the list was at the bottom after 1.1 s and the wheel kept turning
# for 3 more. The middle of the screen changes by 27-60 while it scrolls and by
# 0-0.4 once it stands still.
SCROLL_MOVED = 3.0         # changed by more than this: it's moving
SCROLL_STILL = 0.35        # this long without moving, wheel turning: the bottom
SCROLL_BURST = 5           # wheel notches between two looks...
SCROLL_GAP = 0.006         # ...this far apart
MENU_CHANGED = 8.0         # a menu opened: this different from before the click
MENU_STILL = 0.20          # ...and it stopped sliding in


def list_picture():
    """The middle of the screen, small and grey, to see if a menu moves. None
    if the screen can't be read right now."""
    try:
        a = np.array(ImageGrab.grab().convert("L"))
    except Exception:
        return None
    h, w = a.shape[:2]
    return a[int(0.10 * h):int(0.92 * h):8,
             int(0.27 * w):int(0.73 * w):8].astype(np.int16)


def picture_change(a, b):
    """How different two of those are (0 = the same), None if unknown."""
    if a is None or b is None or a.shape != b.shape or not a.size:
        return None
    return float(np.abs(a - b).mean())


def wait_menu_open(before, most, stop=None):
    """After a click that opens a menu: wait until the screen has changed and
    stands still again, at most this many seconds. before: list_picture()
    from just before the click."""
    end = time.time() + most
    last, still = list_picture(), time.time()
    while time.time() < end:
        if stop is not None and stop():
            return False
        time.sleep(0.04)
        now = list_picture()
        moved = picture_change(now, last)
        if moved is None or moved > SCROLL_MOVED:
            still = time.time()
        elif ((picture_change(now, before) or 0.0) > MENU_CHANGED
                and time.time() - still >= MENU_STILL):
            return True
        last = now
    return True


def scroll_down_for(x, y, seconds, stop=None, watch=False):
    """Hold the wheel down at x,y for a while, to reach the bottom of a list.

    watch: scroll faster and look at the list while doing it - "bottom" as
    soon as it moved and then can't go any further. A list that is never seen
    moving gets the whole time, like before.

    Counting notches meant the click position only worked if the list happened
    to land exactly where it was when the spot was taught. Scrolling to the END
    instead makes the bottom of the list the reference, which is the same every
    time no matter where the list started.

    stop() is asked between notches: Stop (F2) ends the scroll at once
    instead of after the whole few seconds. False if it was stopped.
    """
    move_to(x, y)
    time.sleep(0.15)
    end = time.time() + max(0.0, float(seconds))
    last = list_picture() if watch else None
    moved, still, notch = False, time.time(), 0
    while time.time() < end:
        if stop is not None and stop():
            return False
        _send(INPUT(type=INPUT_MOUSE,
                    u=_UNION(mi=MOUSEINPUT(dx=0, dy=0, mouseData=-120,
                                           dwFlags=MOUSEEVENTF_WHEEL, time=0,
                                           dwExtraInfo=None))))
        time.sleep(SCROLL_GAP if watch else 0.05)
        notch += 1
        if not watch or notch % SCROLL_BURST:
            continue
        now = list_picture()
        change = picture_change(now, last)
        if change is None or change > SCROLL_MOVED:
            moved = moved or change is not None
            still = time.time()
        elif moved and time.time() - still >= SCROLL_STILL:
            return "bottom"
        last = now
    return True


def click_here():
    """Left-click without moving the cursor.

    Deliberately no move: while jumping we are in the game, not a menu, and
    yanking the mouse would swing the camera. Only the button is sent.
    """
    for flags in (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP):
        _send(INPUT(type=INPUT_MOUSE,
                    u=_UNION(mi=MOUSEINPUT(dx=0, dy=0, mouseData=0,
                                           dwFlags=flags, time=0,
                                           dwExtraInfo=None))))
        time.sleep(0.02)


def tap_key(scan):
    for up in (0, KEYEVENTF_KEYUP):
        _send(INPUT(type=INPUT_KEYBOARD,
                    u=_UNION(ki=KEYBDINPUT(wVk=0, wScan=scan,
                                           dwFlags=KEYEVENTF_SCANCODE | up,
                                           time=0, dwExtraInfo=None))))
        time.sleep(0.03)


def tap_space():
    tap_key(SCAN_SPACE)


# ---- 1.3 chat. Off-switch and both messages are on the Misc page. Typed
# like a person would: "/" opens the chat bar, the letters are real key
# presses (scancodes, so Roblox turns them into text), Enter sends.
SCAN_SLASH, SCAN_ENTER, SCAN_LSHIFT = 0x35, 0x1C, 0x2A
KEYEVENTF_UNICODE = 0x0004
CHAT_MAX = 200             # Roblox cuts a chat message off here
CHAT_OPEN_WAIT = 0.35      # the chat bar takes a moment to take the keyboard
CHAT_SEND_WAIT = 0.5       # typed, then Enter half a second later
CHAT_EMOJI_WAIT = 0.4      # ":sob" pops up Roblox's emoji list: the 1st Enter
                           # picks the emoji, the 2nd (this much later) sends
CHAT_TYPE_GAP = 0.03       # between letters
CHAT_AFTER_PICK = 1.2      # the weapon picker animates away first
# the message ends in an emoji code like :sob (with no closing colon - Roblox
# turns ":sob:" into the emoji by itself, ":sob" waits for an Enter)
EMOJI_TAIL = re.compile(r"(?:^|\s):[A-Za-z0-9_+\-]+$")


def chat_defaults():
    # 1.3.2: OFF until you turn it on. "opt_in" marks settings saved since
    # then, so a switch you turned on yourself stays on (_chat_opt_in)
    return {"on": False, "start": "",
            "rejoin": "glass wrap so hard :sob", "opt_in": True}


# what the boxes said before 1.3.0. Still saved word for word = never changed
# by the player, so it moves to the new default ("macro is yes" is gone).
OLD_CHAT_DEFAULTS = {"start": "macro is yes", "rejoin": "glass so hard :sob"}


def clean_chat(text):
    """One line, no outside spaces, at most CHAT_MAX letters. A line break
    would be an Enter half way through, sending half the message."""
    text = " ".join(str(text or "").split())
    return text[:CHAT_MAX].rstrip()


def chat_steps(text):
    """What typing `text` takes, as data the tests can read: ("key", scan),
    ("type", text) and ("wait", seconds). Empty text is nothing at all."""
    text = clean_chat(text)
    if not text:
        return []
    steps = [("key", SCAN_SLASH), ("wait", CHAT_OPEN_WAIT), ("type", text),
             ("wait", CHAT_SEND_WAIT), ("key", SCAN_ENTER)]
    if EMOJI_TAIL.search(text):
        steps += [("wait", CHAT_EMOJI_WAIT), ("key", SCAN_ENTER)]
    return steps


def _key_event(vk=0, scan=0, flags=0):
    _send(INPUT(type=INPUT_KEYBOARD,
                u=_UNION(ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags,
                                       time=0, dwExtraInfo=None))))


def _vk_scan(ch):
    """VkKeyScanW: the key (low byte) and Shift/Ctrl/Alt (high byte) that
    type `ch` on this layout, or -1. It returns a SHORT, so the return type
    must say so - read as an int, the upper bits are garbage."""
    f = _user32.VkKeyScanW
    f.restype, f.argtypes = ctypes.c_short, [ctypes.c_wchar]
    return int(f(ch))


def caps_lock_on():
    """Caps Lock is switched on (its light is lit)."""
    try:
        return bool(_user32.GetKeyState(0x14) & 1)        # VK_CAPITAL
    except Exception:
        return False


def type_char(ch):
    for ev in char_keys(ch, caps_lock_on()):
        _key_event(*ev)
        time.sleep(0.01)


def char_keys(ch, caps=False):
    """How to type one character on this PC's keyboard layout: a list of
    (vk, scan, flags) key events. A key on the layout is pressed as its
    scancode (with Shift when it needs it); anything else, like an emoji
    pasted in, goes as a Unicode character. caps: Caps Lock is on, which
    flips a letter key's case - so a letter takes Shift the other way round
    (with it on, the message came out "GLASS WRAP SO HARD")."""
    r = _vk_scan(ch) if len(ch) == 1 and ord(ch) < 0x10000 else -1
    if r != -1 and not (r >> 8) & 0x06:                   # no Ctrl / Alt
        scan = _user32.MapVirtualKeyW(r & 0xFF, 0)        # VK -> scancode
        if scan:
            shift = (r >> 8) & 0x01
            if caps and ch.isalpha():
                shift ^= 1
            ev = [(0, scan, KEYEVENTF_SCANCODE),
                  (0, scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP)]
            if shift:
                ev = ([(0, SCAN_LSHIFT, KEYEVENTF_SCANCODE)] + ev
                      + [(0, SCAN_LSHIFT, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP)])
            return ev
    units = ch.encode("utf-16-le")
    ev = []
    for i in range(0, len(units), 2):
        u = int.from_bytes(units[i:i + 2], "little")
        ev += [(0, u, KEYEVENTF_UNICODE),
               (0, u, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
    return ev


def send_chat(text, still_ok, sleep=time.sleep, key=None, char=None):
    """Say `text` in Roblox chat. `still_ok()` is asked before every step
    and every letter - the moment Roblox isn't in front (or the run was
    stopped) it gives up, and never presses Enter on a half message or in
    another window. True if the whole message went out."""
    key = key or tap_key
    char = char or type_char
    steps = chat_steps(text)
    if not steps:
        return False
    for step in steps:
        if not still_ok():
            return False
        if step[0] == "key":
            key(step[1])
        elif step[0] == "wait":
            sleep(step[1])
        else:
            for c in step[1]:
                if not still_ok():
                    return False
                char(c)
                sleep(CHAT_TYPE_GAP)
    return True


def roblox_hwnd():
    found = []

    def cb(h, _):
        n = ctypes.create_unicode_buffer(256)
        _user32.GetWindowTextW(h, n, 256)
        if _user32.IsWindowVisible(h) and n.value.strip() == "Roblox":
            found.append(h)
        return True

    _user32.EnumWindows(
        ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_int, ctypes.c_int)(cb), 0)
    return found[0] if found else 0


def focused():
    h = roblox_hwnd()
    return bool(h) and _user32.GetForegroundWindow() == h


# Covered by another window, the macro can only sit on "Paused" (a whole
# night was lost like that). So bring Roblox back - but only once you've left
# the keys this long, so it never jumps over your typing, and at most this often.
KEEP_FRONT_IDLE = 60.0
KEEP_FRONT_EVERY = 120.0


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def user_idle_seconds():
    """Seconds since the last key or mouse input on this PC (0 if unknown)."""
    li = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO), 0)
    try:
        if not _user32.GetLastInputInfo(ctypes.byref(li)):
            return 0.0
        now = ctypes.windll.kernel32.GetTickCount()
        return ((now - li.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return 0.0


def bring_roblox_front():
    """Put Roblox in front (restoring it if minimised). Windows only lets the
    program that got the latest input change the front window, so tap ALT
    first; if that isn't enough, join the two windows' input queues for a
    moment. Never Alt+Tab (that can land on any window). True if it worked."""
    h = roblox_hwnd()
    if not h:
        return False
    try:
        if _user32.GetForegroundWindow() == h:
            return True
        if _user32.IsIconic(h):
            _user32.ShowWindow(h, 9)                     # SW_RESTORE
        _user32.keybd_event(0x12, 0, 0, 0)               # ALT down
        _user32.keybd_event(0x12, 0, 2, 0)               # ALT up
        _user32.SetForegroundWindow(h)
        for _ in range(15):
            if _user32.GetForegroundWindow() == h:
                return True
            time.sleep(0.02)
        k32 = ctypes.windll.kernel32
        me = k32.GetCurrentThreadId()
        others = {_user32.GetWindowThreadProcessId(_user32.GetForegroundWindow(), None),
                  _user32.GetWindowThreadProcessId(h, None)}
        attached = [o for o in others if o and o != me and _user32.AttachThreadInput(me, o, True)]
        try:
            _user32.BringWindowToTop(h)
            _user32.SetForegroundWindow(h)
        finally:
            for o in attached:
                _user32.AttachThreadInput(me, o, False)
        for _ in range(25):
            if _user32.GetForegroundWindow() == h:
                return True
            time.sleep(0.02)
    except Exception:
        pass
    return False


# Every click and every detector here is lined up for Roblox FULLSCREEN, and
# was measured on a 1920x1080 screen. In a window the title bar and taskbar
# shift everything, so the macro puts it back in fullscreen itself. Any other
# widescreen works through VIRT_H below.
SCAN_F11 = 0x57
# Roblox switches ITSELF to fullscreen part way through starting up when that
# is the saved setting, and F11 is a toggle - pressed during that switch it
# would flip the window straight back. So Roblox has to have sat windowed, in
# front, for this long first.
FULLSCREEN_PATIENCE = 3.0
# Per Roblox window. Two, not one or three: if the test below ever misreads a
# window, two presses toggle it there and back and leave it exactly as it was,
# rather than flipping someone's game every few seconds forever.
FULLSCREEN_TRIES = 2
# The menus re-lay out for the new size after the switch; clicking the join
# path straight away would aim at where things were a moment ago.
FULLSCREEN_SETTLE = 1.5
# Start pressed with Roblox closed: F11 goes in as soon as the new window is
# up. Long enough for ONE press (after FULLSCREEN_PATIENCE) and as long again
# to see it take. If Roblox ignored it that early, the try is handed back and
# the normal F11 before the join has its full budget.
START_FULLSCREEN_WAIT = 2 * FULLSCREEN_PATIENCE
START_FRONT_WAIT = 5.0      # at most this long for the new window to be in front


def screen_size():
    """Primary screen in real pixels (CustomTkinter makes us DPI aware)."""
    return _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)


# Bigger (and smaller) screens. Everything was measured on 1920x1080, so on
# any other screen the macro works in that same 1080-tall picture: every
# screenshot is resized to 1080 tall before anything looks at it, every spot
# it remembers is in that picture, and every click is scaled back up to the
# real screen in move_to(). At exactly 1080 tall nothing is resized, so a
# 1920x1080 screen behaves exactly as before.
VIRT_H = 1080


def screen_scale():
    """Real pixels per pixel of the 1080-tall picture: 1.0 on 1920x1080,
    1.333 on 2560x1440, 2.0 on 3840x2160."""
    sh = screen_size()[1]
    return sh / VIRT_H if sh > 0 else 1.0


def virt_size():
    """The main screen's size in the 1080-tall picture (1920x1080 for 16:9)."""
    sw, sh = screen_size()
    if sh <= 0:
        return sw, sh
    return int(round(sw * VIRT_H / sh)), VIRT_H


def screen_supported(sw, sh):
    """Widescreens from 16:10 through 16:9 to 21:9, at least 720 tall:
    1920x1080, 2560x1440, 3840x2160, 1366x768, 1920x1200, 2560x1600,
    2560x1080, 3440x1440... Rivals keeps its menus centred and sizes them by
    the screen's height on all of those - measured on real 16:9, 16:10 and
    21:9 layouts (2026-11-13). Squarer screens (3:2, 4:3) and 32:9 were
    never measured, so they still get the warning."""
    return sh >= 720 and 1.55 <= sw / sh <= 2.45


def _virt(arr):
    """A screenshot (numpy) resized to 1080 tall; untouched if it already is."""
    h, w = arr.shape[:2]
    if h == VIRT_H or h < 2:
        return arr
    size = (max(1, int(round(w * VIRT_H / h))), VIRT_H)
    return cv2.resize(arr, size, interpolation=(cv2.INTER_AREA if h > VIRT_H
                                                 else cv2.INTER_LINEAR))


def grab_bgr():
    """The main screen, BGR, in the 1080-tall picture."""
    return _virt(np.array(ImageGrab.grab()))[:, :, ::-1]


# Windows display scaling. Roblox lays its menus out for a screen of
# (size / scaling) and draws them that much bigger: 1920x1080 at 150% shows
# the layout of a 1280x720 screen. Rivals' menus were measured on layouts from
# 720 to 1080 tall (2026-11-13, a Roblox window of each size - a window at
# 100% lays out exactly like a screen at that scaling). Below 720 they were
# never seen, so that is where the warning starts.
SUPPORTED_SCALING = 100             # the answer when Windows won't say
MIN_LAYOUT_H = 720
SCALINGS = (100, 125, 150, 175, 200, 225, 250, 300, 350)


def layout_height(sh=None, pct=None):
    """How tall Roblox lays its menus out for: the screen's height divided by
    Windows scaling. 1080 at 150% -> 720; 2160 at 150% -> 1440."""
    sh = screen_size()[1] if sh is None else sh
    pct = display_scaling() if pct is None else pct
    return sh * 100.0 / max(1, pct)


def scaling_supported(sh, pct):
    """This much Windows scaling still leaves Rivals a layout 720 tall."""
    return layout_height(sh, pct) >= MIN_LAYOUT_H - 0.5


def best_scaling(sh):
    """The most Windows scaling a screen this tall can have: 150 for 1080."""
    return max([p for p in SCALINGS if scaling_supported(sh, p)] or [100])


def layout_tag(sw=None, sh=None, pct=None):
    """[width, height] of the layout Rivals is using right now, with the width
    taken at 1080 tall: [1920, 1080] on plain 1080p, [1920, 720] at 150%,
    [2580, 1080] on an ultrawide. Saved with the weapon setup, which only fits
    the layout it was made on."""
    if sw is None or sh is None:
        sw, sh = screen_size()
    if sh <= 0:
        return [0, 0]
    return [int(round(sw * VIRT_H / sh)), int(round(layout_height(sh, pct)))]


def ui_growth(sh=None, pct=None):
    """How much bigger Rivals draws its weapon tiles in the 1080-tall picture
    than on a plain 1920x1080 screen at 100%.

    Not 1.0, and not the scaling either: measured from Random to the launcher
    tile, 631px on a 1080-tall layout, 660 on 864 (1080p at 125%) and 688 on
    720 (150%). About 18% of a tile's size does not shrink with the layout.
    On a bigger layout (4K at 100%) the same rule makes them a little smaller.
    """
    lh = layout_height(sh, pct)
    return 1.0 + 0.18 * (VIRT_H / lh - 1.0) if lh > 0 else 1.0


def display_scaling():
    """Windows display scaling of the MAIN screen, in percent (100, 125...).

    GLASSMACRO_TEST_SCALING=150 in the environment pretends, so the built app
    can be checked end to end without touching anyone's display settings.

    The main screen, not wherever this window sits: that is the screen every
    screenshot here is taken of. Needs DPI awareness (CustomTkinter turns it
    on), or Windows answers 100% whatever the truth is.
    """
    fake = os.environ.get("GLASSMACRO_TEST_SCALING", "")
    if fake.isdigit():
        return int(fake)
    try:
        u = ctypes.WinDLL("user32")          # own handle: own argtypes
        u.MonitorFromPoint.restype = wintypes.HMONITOR
        u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        sh = ctypes.WinDLL("shcore")
        sh.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int,
                                        ctypes.POINTER(ctypes.c_uint),
                                        ctypes.POINTER(ctypes.c_uint)]
        mon = u.MonitorFromPoint(wintypes.POINT(0, 0), 1)  # the primary one
        dx, dy = ctypes.c_uint(), ctypes.c_uint()
        if sh.GetDpiForMonitor(mon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
            return round(dx.value * 100 / 96)
    except Exception:
        pass
    try:
        return round(_user32.GetDpiForSystem() * 100 / 96)
    except Exception:
        return SUPPORTED_SCALING


# ---- auto detect preset (Settings) ----
ASPECTS = ((16, 9), (16, 10), (21, 9), (3, 2), (4, 3), (5, 4), (32, 9))


def aspect_name(sw, sh):
    """'16:9', '16:10', '21:9'... the nearest common shape within 4%, else
    the plain ratio ('1.85:1'). 3440x1440 and 2560x1080 both read 21:9."""
    if sw <= 0 or sh <= 0:
        return "?"
    r = sw / sh
    w, h = min(ASPECTS, key=lambda a: abs(a[0] / a[1] - r))
    if abs(w / h - r) <= r * 0.04:
        return f"{w}:{h}"
    return f"{r:.2f}:1"


def same_layout(was, now):
    """A setup's saved layout_tag still matches this one (within 2%)."""
    if not (isinstance(was, list) and len(was) == 2 and was[1]):
        return True                       # nothing saved to compare against
    return (abs(was[0] - now[0]) <= now[0] * 0.02
            and abs(was[1] - now[1]) <= now[1] * 0.02)


# The creator's own screen: 1920x1080 at 100% (and anything that lays Rivals
# out the same, like 4K at 200%). The built-in way into FFA is the creator's
# own three clicks, taught there.
CREATOR_LAYOUT = [1920, 1080]
OWNER_LINE = "Same screen and scale as GlassMacro's owner"
OWNER_EMOJI = "\U0001F911"    # drawn as a colour picture where Tk would go grey


def creator_screen(sw, sh, pct):
    """This screen lays Rivals out exactly like the creator's."""
    return same_layout(CREATOR_LAYOUT, layout_tag(sw, sh, pct))


def owner_route(path, sw, sh):
    """A taught way back that IS the owner's three clicks (the built-in route
    was made from them) - on the owner's own PC, for one."""
    if not (isinstance(path, list) and len(path) == 3) or sh <= 0:
        return False
    vw = sw * VIRT_H / sh
    try:
        return all(abs(p[0] - fx * vw) <= 4 and abs(p[1] - fy * VIRT_H) <= 4
                   for p, (fx, fy) in zip(path, DEFAULT_FFA_FRAC))
    except (TypeError, IndexError):
        return False


def preset_misfits(sw, sh, cal):
    """What the Apply part of the button clears: a way back taught on a screen
    of another SHAPE (its spots are off across; the menus are centred). The
    run already ignores it there - this makes it official, so the Way back page
    says "Built in" too. [] when nothing needs clearing."""
    cal = cal or {}
    was = cal.get("layout")
    wide = int(round(sw * VIRT_H / sh)) if sh > 0 else 0
    if (cal.get("ffa_path") and isinstance(was, list) and len(was) == 2
            and was[0] and abs(was[0] - wide) > wide * 0.02):
        return ["ffa_path"]
    return []


def detect_preset(sw, sh, pct, cal=None, ai=False):
    """What the Auto detect preset button reports, as rows of
    (key, ok, title, note): ok is True, False (needs fixing) or None (not
    done yet). The macro already follows the screen it finds; this says
    whether everything it was taught still fits. ai: Windows text recognition
    is there, so the AI sets up (and redoes) the weapons by itself."""
    rows = []
    shape = aspect_name(sw, sh)
    if screen_supported(sw, sh):
        rows.append(("screen", True, "Screen",
                     f"{sw}×{sh} · {shape} · supported"))
    else:
        rows.append(("screen", False, "Screen",
                     f"{sw}×{sh} · {shape} · made for 16:9, "
                     f"16:10 and 21:9, so clicks may miss"))
    most = best_scaling(sh)
    if scaling_supported(sh, pct):
        rows.append(("scaling", True, "Windows scaling",
                     f"{pct}% · anything up to {most}% works here"))
    else:
        rows.append(("scaling", False, "Windows scaling",
                     f"{pct}% · too much, set {most}% or less"))
    now = layout_tag(sw, sh, pct)
    usable = bool(cal and cal.get("tab_offset"))
    if not usable and ai:
        rows.append(("weapons", True, "Weapon setup",
                     "The AI reads your weapon picker the first time it "
                     "opens"))
    elif not cal:
        rows.append(("weapons", None, "Weapon setup",
                     "Not done yet · three hovers, about 30 seconds"))
    elif same_layout(cal.get("layout"), now):
        rows.append(("weapons", True, "Weapon setup",
                     "Made on this screen and scaling"))
    elif ai:
        rows.append(("weapons", True, "Weapon setup",
                     "Made on another screen · the AI reads the picker "
                     "again when you press Start"))
    else:
        rows.append(("weapons", False, "Weapon setup",
                     "Made on another screen or scaling · redo it"))
    route = ("the owner's own route, made on this same screen"
             if creator_screen(sw, sh, pct) else
             "the owner's own route, fitted to this screen")
    if ai:
        route += " · the AI reads Free For All"
    taught = (cal or {}).get("ffa_path")
    if not taught or owner_route(taught, sw, sh):
        rows.append(("wayback", True, "Way back", "Built in · " + route))
    elif preset_misfits(sw, sh, cal):
        rows.append(("wayback", True, "Way back",
                     "Taught on another screen shape · using the "
                     "built-in one"))
    else:
        rows.append(("wayback", True, "Way back", "Taught on this PC"))
    return rows


def preset_summary(sw, sh, pct, rows):
    """One line for the button's card: 'Ready · 1920×1080 · 100% · 16:9',
    or how many things want fixing."""
    head = f"{sw}×{sh} · {pct}% · {aspect_name(sw, sh)}"
    bad = [r for r in rows if r[1] is False]
    todo = [r for r in rows if r[1] is None]
    if bad:
        n = len(bad)
        return f"{head} · {n} thing{'s' if n > 1 else ''} to fix", False
    if todo:
        return f"{head} · set up your weapons next", None
    if creator_screen(sw, sh, pct):
        return f"{head} · all good · {OWNER_LINE} {OWNER_EMOJI}", True
    return f"{head} · all good", True

def emoji_image(ch, size):
    """A colour emoji as a cropped PIL picture, drawn with Segoe UI Emoji.
    Tk draws emoji flat and grey; a picture keeps the colour. None if the
    font is missing."""
    try:
        from PIL import ImageFont
        font = ImageFont.truetype(os.path.join(
            os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "seguiemj.ttf"),
            size)
        img = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((size // 4, size // 4), ch, font=font,
                                 embedded_color=True)
        box = img.getbbox()
        return img.crop(box) if box else None
    except Exception:
        return None


class BracketBar(tk.Canvas):
    """A long, square, boxed button with a bracket on each corner - for the
    one thing on a page that matters most. A canvas, because no CustomTkinter
    button draws corner marks. Colours are read each time it draws, so it
    follows the theme."""

    def __init__(self, parent, text, command, px, font, image=None,
                 height=48):
        super().__init__(parent, height=px(height), bg=CARD, bd=0,
                         highlightthickness=0, cursor="hand2")
        self._px, self._image = px, image
        self._font = tkfont.Font(root=self, font=font)
        self.command, self.text = command, text
        self.enabled, self.hover = True, False
        self.bind("<Configure>", lambda _e: self.draw())
        self.bind("<Enter>", lambda _e: self._hovered(True))
        self.bind("<Leave>", lambda _e: self._hovered(False))
        self.bind("<ButtonRelease-1>", self._released)

    def set(self, text=None, enabled=None):
        if text is not None:
            self.text = text
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "watch")
        self.draw()

    def _hovered(self, on):
        self.hover = on
        self.draw()

    def _released(self, e):
        # a press dragged off the bar before letting go is not a click
        if (self.enabled and 0 <= e.x < self.winfo_width()
                and 0 <= e.y < self.winfo_height()):
            self.command()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 8 or h < 8:
            return
        p, lit = self._px, self.hover and self.enabled
        m = p(4)                          # the box sits inside the brackets
        self.create_rectangle(
            m, m, w - m - 1, h - m - 1, width=1, tags="box",
            fill=blend(CARD, ACCENT, 0.22 if lit else 0.13),
            outline=blend(CARD, ACCENT, 0.55 if lit else 0.32))
        arm, t = p(9), p(2)
        o = t / 2                         # keep the whole stroke on the canvas
        col = (ACCENT_SOFT if lit else ACCENT) if self.enabled else MUTED
        for cx, cy, dx, dy in ((o, o, 1, 1), (w - o, o, -1, 1),
                               (o, h - o, 1, -1), (w - o, h - o, -1, -1)):
            self.create_line(cx, cy + dy * arm, cx, cy, cx + dx * arm, cy,
                             fill=col, width=t, joinstyle="miter",
                             tags="bracket")
        iw = self._image.width() if self._image is not None else 0
        gap = p(10) if iw else 0
        x = (w - (iw + gap + self._font.measure(self.text))) / 2
        if iw:
            self.create_image(x, h / 2, image=self._image, anchor="w")
        self.create_text(x + iw + gap, h / 2, text=self.text, anchor="w",
                         font=self._font, tags="label",
                         fill=TEXT if self.enabled else SUBTLE)

def roblox_fullscreen(h):
    """True if the Roblox window covers the whole screen, None if unreadable.

    Fullscreen Roblox is a borderless window exactly the size of the screen.
    Windowed - even maximised - never is: a maximised window stops at the
    taskbar and hangs its border 8px past every edge. Compared against the
    primary screen, because that is the one every screenshot here is taken of.
    """
    r = wintypes.RECT()
    if not h or not _user32.GetWindowRect(h, ctypes.byref(r)):
        return None
    sw, sh = screen_size()
    return (r.left, r.top, r.right, r.bottom) == (0, 0, sw, sh)


def cursor_pos():
    """Where the cursor is, in the 1080-tall picture."""
    p = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(p))
    s = screen_scale()
    return int(round(p.x / s)), int(round(p.y / s))


def key_is_down(name):
    """Is the F key `name` (F1-F24) held right now? Asked of Windows itself,
    so it is right even about a press no hook was listening for."""
    m = re.fullmatch(r"F(\d{1,2})", str(name or ""))
    if not m or not 1 <= int(m.group(1)) <= 24:
        return False
    try:                                         # VK_F1 is 0x70
        return bool(_user32.GetAsyncKeyState(0x6F + int(m.group(1))) & 0x8000)
    except Exception:
        return False


def wait_key_release(name, timeout=3.0, poll=0.02, is_down=None,
                     sleep=time.sleep, clock=time.time):
    """Wait (up to `timeout`) until the setup key is let go. A key held a
    moment too long repeats by itself - Windows sends it again ~30 times a
    second - and every repeat used to count as the NEXT press, saving the
    launcher on the very spot Random was just saved on (GitHub issue #3:
    "it shows that its like same as random")."""
    is_down = is_down or key_is_down
    end = clock() + timeout
    while is_down(name) and clock() < end:
        sleep(poll)


# Two setup spots closer than this are one tile pressed twice.
SAME_SPOT = 40


def grab_gray():
    """The main screen, greyscale, in the 1080-tall picture."""
    return _virt(cv2.cvtColor(np.array(ImageGrab.grab()), cv2.COLOR_RGB2GRAY))


# ------------------------------------------------------------ detection ---
def load_cal():
    if not (os.path.exists(CAL_PATH) and os.path.exists(TEMPLATE_PATH)):
        return None, None
    try:
        with open(CAL_PATH, encoding="utf-8") as fh:
            cal = json.load(fh)
        tile = read_gray(TEMPLATE_PATH)
        if tile is None:
            return None, None
        if cal_to_1080(cal):
            tile = read_gray(TEMPLATE_PATH)
        if not isinstance(cal.get("layout"), list):
            # a setup from before 1.1.4: taken to be made on this layout, so
            # a LATER change of screen or scaling can be noticed
            cal["layout"] = layout_tag()
            save_cal(cal)
        cal["_gl_tile"] = read_gray(GL_TEMPLATE_PATH)
        return cal, tile
    except Exception:
        return None, None


def cal_to_1080(cal):
    """Setups taught before 1.1.3 were saved in the real screen's pixels. One
    taught on a screen that isn't 1080 tall is moved into the 1080-tall
    picture once: every spot and both pictures are resized and saved again
    (the old files are kept next to them as .bak-native). True if it did."""
    scr = cal.get("screen")
    ok = isinstance(scr, list) and len(scr) == 2 and scr[1]
    w, h = (scr[0], scr[1]) if ok else screen_size()
    if not h or h == VIRT_H:
        return False
    f = VIRT_H / h

    def pt(v):
        return [int(round(v[0] * f)), int(round(v[1] * f))]

    for key in ("anchor_offset", "gl_offset", "tab_offset", "gl_nudge"):
        v = cal.get(key)
        if isinstance(v, list) and len(v) == 2:
            cal[key] = pt(v)
    if isinstance(cal.get("ffa_path"), list):
        cal["ffa_path"] = [pt(p) for p in cal["ffa_path"]]
    if isinstance(cal.get("nudge3"), (int, float)):
        cal["nudge3"] = int(round(cal["nudge3"] * f))
    cal["screen"] = [int(round(w * f)), VIRT_H]
    for path in (TEMPLATE_PATH, GL_TEMPLATE_PATH):
        t = read_gray(path) if os.path.exists(path) else None
        if t is None:
            continue
        shutil.copy2(path, path + ".bak-native")
        th, tw = t.shape
        write_png(path, cv2.resize(
            t, (max(1, int(round(tw * f))), max(1, int(round(th * f)))),
            interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR))
    shutil.copy2(CAL_PATH, CAL_PATH + ".bak-native")
    save_cal(cal)
    return True


# How far the grid extends from Random - about five tiles across and four
# down, with slack. Searching this whole area instead of one spot is what makes
# the macro survive the roster changing: a weekend event unlocked an extra
# weapon, and when it ended on the Monday everything shifted one place left,
# moving Grenade Launcher from row 2 column 1 to row 1 column 5. A stored
# offset pointed at Minigun.
GRID_RIGHT, GRID_DOWN, GRID_UP, GRID_LEFT = 820, 620, 90, 90
# A hunt over twenty tiles finds SOMETHING that looks a bit like the launcher,
# so it needs a firmer match than one spot does, however low the Random
# threshold has been turned down. The real launcher scores 0.91-0.92 there; a
# wrong tile once passed at 0.71 (2026-09-28) and got clicked.
GRID_MIN = 0.80


# A fresh weapon setup is checked against the screenshot it was taken from.
# Measured on 40 real pick screenshots (2026-12-04): a real tile's 110px crop
# has a contrast (grey std) of 44-65, plain background 2-3; the Random tile's
# best look-alike elsewhere on screen scored at most 0.65, the launcher's
# best look-alike in the grid 0.78.
SETUP_PLAIN = 12.0


def _runner_up(img, tpl, own):
    """Best match of tpl in img away from its own spot (own = top-left)."""
    th, tw = tpl.shape[:2]
    if img.shape[0] < th or img.shape[1] < tw:
        return 0.0
    res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
    x, y = own
    res[max(0, y - th // 2):max(0, y + th // 2 + 1),
        max(0, x - tw // 2):max(0, x + tw // 2 + 1)] = -1.0
    return float(res.max())


def setup_notes(shot, spots, threshold, growth=1.0):
    """What could make a fresh weapon setup miss: [(why, toast)]. The
    worker logs each why as "NOTE: setup check: <why>".

    Plain spots (background, not a tile), a Random tile something else on
    screen also passes for, a launcher a neighbouring weapon also passes for,
    and a loadout slot that isn't above the grid. Empty when it looks fine.
    """
    (rx, ry), (gx, gy), (tx, ty) = spots
    h, w = shot.shape[:2]

    def crop(x, y):
        x0, y0 = max(0, x - GRAB // 2), max(0, y - GRAB // 2)
        return shot[y0:min(h, y0 + GRAB), x0:min(w, x0 + GRAB)], (x0, y0)

    rt, r_at = crop(rx, ry)
    gt, g_at = crop(gx, gy)
    notes = []
    for name, tpl in (("Random", rt), ("Grenade Launcher", gt)):
        if tpl.size and float(tpl.std()) < SETUP_PLAIN:
            notes.append((f"the {name} spot is mostly "
                          f"plain - hover the middle of the {name} tile and "
                          f"redo setup",
                          f"The {name} spot looks empty \u00b7 redo setup"))
    if not notes:
        score = _runner_up(shot, rt, r_at)
        if score >= threshold:
            notes.append((f"something else on screen "
                          f"looks like the Random tile (match {score:.2f}) - "
                          f"redo setup with the weapon picker open",
                          "Random has a look-alike \u00b7 redo setup"))
        x0, y0 = max(0, rx - int(GRID_LEFT * growth)), max(0, ry - int(
            GRID_UP * growth))
        win = shot[y0:min(h, ry + int(GRID_DOWN * growth)),
                   x0:min(w, rx + int(GRID_RIGHT * growth))]
        score = _runner_up(win, gt, (g_at[0] - x0, g_at[1] - y0))
        if score >= GRID_MIN:
            notes.append((f"another weapon looks like the "
                          f"Grenade Launcher (match {score:.2f}) - hover the "
                          f"middle of its picture and redo setup",
                          "The launcher has a look-alike \u00b7 redo setup"))
    if ty > ry - SAME_SPOT:
        notes.append(("the loadout slot should be the "
                      "first slot ABOVE the weapon grid - redo setup",
                      "The loadout slot is in the wrong place \u00b7 redo "
                      "setup"))
    return notes


# ----------------------------------------------------------- auto setup ---
# Auto setup READS the weapon picker instead of being shown it. Windows' own
# text recognition (part of Windows 10/11 - nothing to download) finds the
# names "Random" and "Grenade Launcher" printed under their tiles, and a
# built-in picture of the Random tile pins the exact spot. Going by the NAME
# is what makes it work with any launcher skin: a skin changes the picture,
# never the name. Measured on real pickers at 1920x1080 / 100% (scale 1.0);
# every distance grows with the UI. Tested (2026-12-04) on real pickers at
# 1280x720, 1536x864 and 1920x1080, 40 real pick screenshots, 67 screens that
# are not a picker, and the 1080 picker remade at 12 other sizes and UI
# scales plus darker, brighter, blurred and noisy.
AUTO_LABEL_W = 105.0          # width of the word "Random" under its tile
# A "random" narrower than this share of AUTO_LABEL_W is somebody's chat, not
# the tile's name: real names read 105-110px wide, chat ~50. Chat saying
# "random" used to count as an open picker - the AI stopped jumping and told
# you to set up by hand.
AUTO_LABEL_MIN = 0.7
AUTO_PITCH = 158.0            # one tile to the next, across or down
AUTO_LABEL_UP = 52.0          # a tile's click spot is this far above its name
AUTO_SLOT = (158.0, -146.0)   # the first loadout slot, from Random
AUTO_SLOT_BOX = 96.0          # that slot's white outline, edge to edge
# "white enough to be a name". The names on yellow tiles only read once the
# picture is cut down to white text; the lower pass catches small screens and
# dark maps, and the last one only runs when the first two missed something.
AUTO_PASSES = (170, 140)
AUTO_LAST_PASS = 115
AUTO_RANDOM_REF = resource("auto_random.png")
AUTO_SHOT_PATH = os.path.join(DATA_DIR, "auto_setup.png")
_AUTO = {}


def ocr_engine():
    """Windows' text recognition, or None. English when this PC has it -
    the names it reads are English when Roblox is - else the user's own
    language. An engine for Russian, say, read "Random" with Cyrillic
    look-alike letters."""
    if "eng" not in _AUTO:
        eng = None
        try:
            from winrt.windows.media.ocr import OcrEngine
            try:
                from winrt.windows.globalization import Language
                for tag in ("en-US", "en-GB", "en"):
                    lang = Language(tag)
                    if OcrEngine.is_language_supported(lang):
                        eng = OcrEngine.try_create_from_language(lang)
                        if eng is not None:
                            break
            except Exception:
                eng = None
            if eng is None:
                eng = OcrEngine.try_create_from_user_profile_languages()
        except Exception:
            eng = None
        _AUTO["eng"] = eng
    return _AUTO["eng"]


def ocr_engines_more():
    """Windows' readers for the languages Rivals comes in that aren't
    written in Latin letters (SCRIPT_LANGS), those this PC has, besides the
    main one: [(tag, engine)]. A PC set to Russian or Japanese has its own
    language's reader; the English one reads Cyrillic or Japanese as junk."""
    if "more" not in _AUTO:
        out = []
        try:
            from winrt.windows.media.ocr import OcrEngine
            main = ocr_engine()
            main_tag = (str(main.recognizer_language.language_tag).lower()
                        if main is not None else "")
            for lang in OcrEngine.available_recognizer_languages:
                tag = str(lang.language_tag)
                if (tag.split("-")[0].lower() in SCRIPT_LANGS
                        and tag.lower() != main_tag):
                    eng = OcrEngine.try_create_from_language(lang)
                    if eng is not None:
                        out.append((tag, eng))
        except Exception:
            out = []
        _AUTO["more"] = out
    return _AUTO["more"]


def ocr_words(gray, eng=None):
    """[(text, x, y, w, h, line)] Windows reads off a greyscale picture.
    eng: one of ocr_engines_more(); the main reader if None."""
    eng = ocr_engine() if eng is None else eng
    if eng is None or not gray.size:
        return []
    import asyncio
    from winrt.windows.graphics.imaging import (BitmapPixelFormat,
                                                SoftwareBitmap)
    from winrt.windows.storage.streams import DataWriter
    h, w = gray.shape[:2]
    dw = DataWriter()
    dw.write_bytes(np.ascontiguousarray(gray, dtype=np.uint8).tobytes())
    bmp = SoftwareBitmap.create_copy_from_buffer(
        dw.detach_buffer(), BitmapPixelFormat.GRAY8, w, h)

    async def read():
        return await eng.recognize_async(bmp)
    out = []
    for i, line in enumerate(asyncio.run(read()).lines):
        for word in line.words:
            r = word.bounding_rect
            out.append((word.text, r.x, r.y, r.width, r.height, i))
    return out


def white_text(bgr, lim):
    """Black text on white: only the near-white, colourless pixels kept."""
    b, g, r = (c.astype(np.int16) for c in cv2.split(bgr))
    lo = np.minimum(np.minimum(b, g), r)
    hi = np.maximum(np.maximum(b, g), r)
    return 255 - ((lo > lim) & (hi - lo < 60)).astype(np.uint8) * 255


def read_words(bgr, passes=AUTO_PASSES, eng=None, tag=None):
    """Every word on a screenshot, placed in the 1080-tall picture:
    [(text, x, y, w, h, (pass, line))]. Read bigger than life - the names
    are small - but at most 9990px wide, Windows' limit. eng/tag: another
    language's reader; its words say ((pass, tag), line), so its lines are
    never mixed up with the main reader's."""
    h, w = bgr.shape[:2]
    if h < 2 or w < 2:
        return []
    up = max(1.0, min(4.0, 2160.0 / h, 9990.0 / w))
    k = VIRT_H / h / up
    words = []
    for lim in passes:
        big = cv2.resize(white_text(bgr, lim), None, fx=up, fy=up,
                         interpolation=cv2.INTER_CUBIC)
        key = lim if tag is None else (lim, tag)
        for t, x, y, ww, hh, line in ocr_words(big, eng):
            words.append((t, x * k, y * k, ww * k, hh * k, (key, line)))
    return words


# letters a text reader in another language gives for the Latin ones it saw
# (Cyrillic and Greek look-alikes, Turkish dotless i)
_LOOKALIKE = str.maketrans("авекмнорстухіјѕԁӏαβεικνορτυχωı",
                           "abekmhopctyxijsdlabeiknoptuxwi")


def _letters(t):
    """Just the letters a-z: accents off ("Aléatoire" -> "aleatoire") and
    look-alike letters turned back into the Latin ones."""
    t = unicodedata.normalize("NFKD", t.lower()).translate(_LOOKALIKE)
    return re.sub(r"[^a-z]", "", t)


def _like(t, want):
    a = _letters(t)
    return difflib.SequenceMatcher(None, a, want).ratio() if a else 0.0


# The two names the AI looks for, as Rivals may show them when Roblox
# translates the game: English first, then Spanish/Portuguese, French,
# German, Italian, Turkish, Indonesian, Polish, Vietnamese and Dutch.
# Only the English ones were ever seen on a real screen; the rest are the
# usual words for them, and a name only counts where the picker's own layout
# (and the Random picture) agrees.
RANDOM_WORDS = ("random", "aleatorio", "aleatoire", "zufallig", "casuale",
                "rastgele", "acak", "losowy", "losowo", "losowa",
                "ngaunhien", "willekeurig")
LAUNCHER_WORDS = ("grenade launcher", "lanzagranadas", "lancagranadas",
                  "lancegrenades", "granatwerfer", "lanciagranate",
                  "bombaatar", "elbombasiatar", "peluncurgranat",
                  "granatnik", "sungphongluu", "granaatwerper")
# the plain grenade - a UTILITY in Rivals, in the same languages. Read on its
# own it is that item, not a piece of the launcher's name: on the utility tab
# "Grenade" sat right on its tile and only luck kept it off the grid
GRENADE_WORDS = ("grenade", "granada", "granata", "granate", "granat",
                 "granaat", "grenada", "bomba")

# ---- 1.3.1 Rivals in a language not written in Latin letters: Russian,
# Japanese, Korean, Chinese, Thai and Arabic, the rest of Roblox's own
# languages. Reading them takes Windows' reader for that language (it comes
# with the language, nothing to download), and they're matched a whole line
# of characters at a time: Chinese and Japanese have no spaces, so a name can
# come as one word or as one word per character. Like the Latin ones these
# are the usual words, never seen on a real screen, and a name only counts
# where the picker's own layout (and the Random picture) agrees.
SCRIPT_LANGS = ("ru", "ja", "ko", "zh", "th", "ar")
SCRIPT_RANDOM = ("случайно", "случайный", "случайное", "рандом",
                 "ランダム", "무작위", "랜덤", "随机", "隨機", "สุ่ม",
                 "عشوائي")
SCRIPT_LAUNCHER = ("гранатомёт", "グレネードランチャー", "유탄발사기",
                   "그레네이드런처", "수류탄발사기", "榴弹发射器", "榴彈發射器",
                   "เครื่องยิงลูกระเบิด", "ปืนยิงลูกระเบิด",
                   "قاذفةالقنابل", "قاذفةقنابل", "قاذفالقنابل")
# the plain grenade (a UTILITY), so "Граната" never passes for "Гранатомёт"
SCRIPT_GRENADE = ("граната", "グレネード", "수류탄", "手榴弹", "手榴彈",
                  "ระเบิดมือ", "ลูกระเบิด", "قنبلة", "قنبلةيدوية")
SCRIPT_MATCH = 0.75           # this close to a name (a misread letter or two)
# what a reader may give for Japanese's long-vowel mark ー
_GLYPH_SAME = str.maketrans({"一": "ー", "－": "ー", "‐": "ー", "-": "ー",
                             "—": "ー", "ｰ": "ー"})


def _glyphs(t):
    """The non-Latin letters of a word, for matching: lower case, no spaces,
    accents, Thai and Arabic vowel marks and Japanese voicing marks off (a
    reader misses those first), Latin letters out (_letters has those)."""
    t = unicodedata.normalize("NFKC", str(t)).lower().translate(_GLYPH_SAME)
    return "".join(c for c in unicodedata.normalize("NFKD", t)
                   if not c.isascii()
                   and (unicodedata.category(c)[0] == "L" or c == "ー"))


def _is_script(t):
    """Mostly non-Latin letters: a name in Russian, Japanese, Arabic..."""
    g = _glyphs(t)
    return len(g) >= 2 and len(g) >= len(_letters(t))


# ---- 1.3.2 every language Roblox comes in. Per language, the words the AI
# reads: Random, Grenade Launcher, the plain Grenade, the hub's Play button,
# the Free For All tile, "Teleporting" and "Join this game!" (alternatives
# split by |). Like the 1.3/1.3.1 names these are the usual words, never seen
# on a real screen, so each one only counts where the screen's layout agrees.
# Windows has no text reader for Hindi, Bengali, Georgian, Burmese, Khmer or
# Sinhala: Rivals in those is found by its pictures, as it always was.
LANG_WORDS = {
    "es": ("aleatorio|al azar", "lanzagranadas", "granada", "jugar",
           "todos contra todos|libre para todos",
           "teletransportando|teletransporte",
           "únete a este juego|unirse a este juego|unirse a esta partida"),
    "pt": ("aleatório", "lança-granadas", "granada", "jogar",
           "todos contra todos|cada um por si",
           "teletransportando|teleportando",
           "entre neste jogo|junte-se a este jogo|entrar neste jogo"),
    "fr": ("aléatoire|au hasard", "lance-grenades", "grenade", "jouer",
           "chacun pour soi|mêlée générale", "téléportation",
           "rejoindre cette partie|rejoins cette partie|rejoindre ce jeu"),
    "de": ("zufällig", "granatwerfer", "granate", "spielen",
           "jeder gegen jeden", "teleportieren|wird teleportiert",
           "diesem spiel beitreten|tritt diesem spiel bei"),
    "it": ("casuale", "lanciagranate", "granata", "gioca",
           "tutti contro tutti", "teletrasporto",
           "unisciti a questo gioco|unisciti a questa partita"),
    "tr": ("rastgele", "bombaatar|el bombası atar", "bomba|el bombası",
           "oyna", "herkes herkese karşı", "ışınlanıyor|ışınlanma",
           "bu oyuna katıl"),
    "id": ("acak", "peluncur granat", "granat", "main|mainkan",
           "bebas untuk semua|semua lawan semua",
           "berteleportasi|teleportasi",
           "gabung ke game ini|bergabunglah dengan game ini"),
    "ms": ("rawak", "pelancar bom tangan|pelancar grenad",
           "bom tangan|grenad", "main", "bebas untuk semua",
           "sedang teleport", "sertai permainan ini"),
    "pl": ("losowo|losowy|losowa", "granatnik", "granat", "graj",
           "każdy na każdego|wszyscy na wszystkich",
           "teleportowanie|teleportacja", "dołącz do tej gry"),
    "vi": ("ngẫu nhiên", "súng phóng lựu", "lựu đạn", "chơi",
           "hỗn chiến|tự do cho tất cả", "đang dịch chuyển",
           "tham gia trò chơi này"),
    "nl": ("willekeurig", "granaatwerper", "granaat", "spelen|speel",
           "ieder voor zich|iedereen tegen iedereen", "teleporteren",
           "doe mee aan dit spel|neem deel aan dit spel"),
    "sq": ("rastësor|i rastësishëm", "hedhës granatash", "granatë", "luaj",
           "të gjithë kundër të gjithëve", "duke u teleportuar",
           "bashkohu në këtë lojë"),
    "bs": ("nasumično", "bacač granata", "granata", "igraj",
           "svi protiv svih", "teleportovanje|teleportiranje",
           "pridruži se ovoj igri"),
    "hr": ("nasumično", "bacač granata", "granata", "igraj",
           "svi protiv svih", "teleportiranje", "pridruži se ovoj igri"),
    "cs": ("náhodně|náhodný|náhodná", "granátomet", "granát", "hrát|hrej",
           "všichni proti všem", "teleportování|teleportace",
           "připoj se k této hře|připojit se ke hře"),
    "sk": ("náhodne|náhodný|náhodná", "granátomet", "granát", "hrať|hraj",
           "všetci proti všetkým", "teleportovanie|teleportácia",
           "pripoj sa k tejto hre|pripojiť sa k hre"),
    "sl": ("naključno", "metalec granat", "granata", "igraj",
           "vsi proti vsem", "teleportiranje", "pridruži se tej igri"),
    "da": ("tilfældig", "granatkaster", "granat", "spil", "alle mod alle",
           "teleporterer|teleportering", "deltag i dette spil"),
    "nb": ("tilfeldig", "granatkaster", "granat", "spill", "alle mot alle",
           "teleporterer|teleportering", "bli med i dette spillet"),
    "sv": ("slumpmässig|slumpmässigt", "granatkastare", "granat", "spela",
           "alla mot alla", "teleporterar|teleportering",
           "gå med i det här spelet|gå med i spelet"),
    "fi": ("satunnainen", "kranaatinheitin", "kranaatti", "pelaa",
           "kaikki kaikkia vastaan", "teleportataan|teleporttaus",
           "liity tähän peliin"),
    "et": ("juhuslik", "granaadiheitja", "granaat", "mängi",
           "kõik kõigi vastu", "teleporteerumine", "liitu selle mänguga"),
    "lv": ("nejaušs|nejauši", "granātmetējs", "granāta", "spēlēt|spēlē",
           "visi pret visiem", "teleportēšana", "pievienojies šai spēlei"),
    "lt": ("atsitiktinis|atsitiktinai", "granatsvaidis", "granata",
           "žaisti|žaisk", "visi prieš visus",
           "teleportuojama|teleportavimas", "prisijunk prie šio žaidimo"),
    "hu": ("véletlenszerű|véletlen", "gránátvető", "gránát",
           "játék|játssz", "mindenki mindenki ellen", "teleportálás",
           "csatlakozz ehhez a játékhoz"),
    "ro": ("aleatoriu", "lansator de grenade", "grenadă", "joacă",
           "toți contra toți|fiecare pentru el", "teleportare",
           "alătură-te acestui joc"),
    "fil": ("random", "grenade launcher|panghagis ng granada", "granada",
            "maglaro|laro", "lahat laban sa lahat", "nagte-teleport",
            "sumali sa larong ito"),
    "ru": ("случайно|случайный|случайное|рандом", "гранатомёт|гранатомет",
           "граната", "играть", "каждый сам за себя|все против всех",
           "телепортация", "присоединиться к этой игре|присоединиться к игре"),
    "uk": ("випадково|випадкова|випадковий", "гранатомет", "граната",
           "грати", "кожен сам за себе|всі проти всіх", "телепортація",
           "приєднатися до цієї гри|приєднатися до гри"),
    "bg": ("случаен|произволно|случайно", "гранатомет", "граната", "играй",
           "всеки срещу всеки", "телепортиране",
           "присъедини се към тази игра"),
    "sr": ("насумично", "бацач граната", "граната", "играј",
           "сви против свих", "телепортовање", "придружи се овој игри"),
    "kk": ("кездейсоқ", "гранатомет", "граната", "ойнау",
           "бәрі бәріне қарсы", "телепортация", "осы ойынға қосылу"),
    "el": ("τυχαίο|τυχαία", "εκτοξευτής χειροβομβίδων", "χειροβομβίδα",
           "παίξε|παιχνίδι", "όλοι εναντίον όλων", "τηλεμεταφορά",
           "μπες σε αυτό το παιχνίδι|συμμετοχή στο παιχνίδι"),
    "ja": ("ランダム", "グレネードランチャー", "グレネード", "プレイ",
           "フリーフォーオール|個人戦|バトルロイヤル", "テレポート中",
           "このゲームに参加"),
    "ko": ("무작위|랜덤", "유탄발사기|그레네이드런처|수류탄발사기", "수류탄",
           "플레이", "개인전|자유대전", "텔레포트중|순간이동중",
           "이게임에참가|이게임에참여"),
    "zh": ("随机|隨機", "榴弹发射器|榴彈發射器", "手榴弹|手榴彈",
           "开始|開始|游玩|遊玩", "自由混战|自由混戰|个人竞技|個人競技",
           "传送中|傳送中", "加入此游戏|加入這個遊戲|加入此遊戲"),
    "th": ("สุ่ม", "เครื่องยิงลูกระเบิด|ปืนยิงลูกระเบิด",
           "ระเบิดมือ|ลูกระเบิด", "เล่น", "ตัวใครตัวมัน", "กำลังเทเลพอร์ต",
           "เข้าร่วมเกมนี้"),
    "ar": ("عشوائي", "قاذفة القنابل|قاذفة قنابل|قاذف القنابل",
           "قنبلة|قنبلة يدوية", "العب|لعب", "الكل ضد الكل", "جار النقل",
           "انضم إلى هذه اللعبة"),
}
(LW_RANDOM, LW_LAUNCHER, LW_GRENADE, LW_PLAY, LW_FFA, LW_TELEPORT,
 LW_JOIN) = range(7)


def _lang_words(i, script):
    """Column i of LANG_WORDS: the Latin ones as _letters (script False),
    or the ones in other letters as written (script True); no repeats."""
    out = []
    for row in LANG_WORDS.values():
        for a in row[i].split("|"):
            if _is_script(a) != script:
                continue
            w = a if script else _letters(a)
            if w and w not in out:
                out.append(w)
    return tuple(out)


def _more(old, new):
    return tuple(old) + tuple(w for w in new if w not in old)


RANDOM_WORDS = _more(RANDOM_WORDS, _lang_words(LW_RANDOM, False))
LAUNCHER_WORDS = _more(LAUNCHER_WORDS, _lang_words(LW_LAUNCHER, False))
GRENADE_WORDS = _more(GRENADE_WORDS, _lang_words(LW_GRENADE, False))
SCRIPT_RANDOM = _more(SCRIPT_RANDOM, _lang_words(LW_RANDOM, True))
SCRIPT_LAUNCHER = _more(SCRIPT_LAUNCHER, _lang_words(LW_LAUNCHER, True))
SCRIPT_GRENADE = _more(SCRIPT_GRENADE, _lang_words(LW_GRENADE, True))
SCRIPT_LANGS = _more(SCRIPT_LANGS, ("uk", "bg", "sr", "kk", "el"))
PLAY_WORDS = _more(("play",), _lang_words(LW_PLAY, False))
PLAY_SCRIPT = _lang_words(LW_PLAY, True)
FFA_WORDS = _lang_words(LW_FFA, False)
FFA_SCRIPT = _lang_words(LW_FFA, True)
TELEPORT_WORDS = _more(("teleporting",), _lang_words(LW_TELEPORT, False))
TELEPORT_SCRIPT = _lang_words(LW_TELEPORT, True)
JOIN_WORDS = _lang_words(LW_JOIN, False)
JOIN_SCRIPT = _lang_words(LW_JOIN, True)
PHRASE_MATCH = 0.82           # a Latin phrase this close (a letter or two off)


def phrase_hits(words, phrases, min_h=0.0):
    """Where one of `phrases` (_letters, no spaces) reads on one line, as one
    word or a few side by side: [(cx, cy, h, score)], the best first. Words
    of one line a big gap apart never join."""
    lines = {}
    for t, x, y, ww, hh, key in words:
        lt = _letters(t)
        if lt and hh >= min_h:
            lines.setdefault(key, []).append((x, y, ww, hh, lt))
    hits = []
    for ws in lines.values():
        ws.sort(key=lambda v: v[0])
        for i in range(len(ws)):
            text = ""
            for j in range(i, min(len(ws), i + 7)):
                if j > i and ws[j][0] - (ws[j - 1][0] + ws[j - 1][2]) \
                        > 2.5 * max(ws[j][3], ws[j - 1][3]):
                    break
                text += ws[j][4]
                for p in phrases:
                    if abs(len(text) - len(p)) > max(2, len(p) // 4):
                        continue
                    r = difflib.SequenceMatcher(None, text, p).ratio()
                    if r >= PHRASE_MATCH:
                        x0, x1 = ws[i][0], ws[j][0] + ws[j][2]
                        hh = max(v[3] for v in ws[i:j + 1])
                        cy = sum(v[1] + v[3] / 2 for v in ws[i:j + 1]) \
                            / (j - i + 1)
                        hits.append(((x0 + x1) / 2, cy, hh, r, x1 - x0))
    # the closest first, and of those the whole phrase over a piece of it
    hits.sort(key=lambda v: (-v[3], -v[4]))
    return [v[:4] for v in hits]


def _cyr_junk(t):
    """How Windows' English reader writes a word in Cyrillic: Latin look-
    alikes with capitals inside a word ("rpaHaTOMeT" for "Гранатомёт").
    Never a real name - "Lance-Grenades" is two words. Such junk is only
    held against the English names: as junk it is the Czech "Granatomet"."""
    for run in re.findall(r"[^\W\d_]+", str(t)):
        low = False
        for c in run:
            if c.islower():
                low = True
            elif c.isupper() and low:
                return True
    return False


def other_lang_words(bgr, passes=AUTO_PASSES):
    """read_words with each reader for a language not in Latin letters this
    PC has (none on most PCs): Rivals in Russian, Japanese, Greek..."""
    words = []
    for tag, eng in ocr_engines_more():
        words += read_words(bgr, passes, eng, tag)
    return words


def script_phrase_hits(words, names, min_h=0.0):
    """script_hits for a phrase in other letters, big enough: [(cx, cy, h)]."""
    return [(cx, cy, h) for cx, cy, h, _s, _n in script_hits(words, names)
            if h >= min_h]


def _rtl(g):
    return sum(unicodedata.bidirectional(c) in ("R", "AL") for c in g) \
        > len(g) / 2


def _script_lines(words):
    """Each line read, as one string of _glyphs with every character's
    middle (left to right, or right to left for Arabic) and height:
    [(text, xs, ys, hs)]."""
    lines = {}
    for t, x, y, ww, hh, key in words:
        g = _glyphs(t)
        if g:
            lines.setdefault(key, []).append((x, y, ww, hh, g))
    out = []
    for ws in lines.values():
        rtl = _rtl("".join(w[4] for w in ws))
        ws.sort(key=lambda w: w[0], reverse=rtl)
        text, xs, ys, hs = "", [], [], []
        for x, y, ww, hh, g in ws:
            cw = ww / len(g)
            for i in range(len(g)):
                xs.append(x + ww - (i + 0.5) * cw if rtl
                          else x + (i + 0.5) * cw)
            ys += [y + hh / 2] * len(g)
            hs += [hh] * len(g)
            text += g
        out.append((text, xs, ys, hs))
    return out


def script_hits(words, names, avoid=()):
    """Where one of `names` (non-Latin) reads on the screen, one per line:
    [(cx, cy, h, score, name)]. A misread character or two still counts; a
    piece that's closer to a word of `avoid` (the plain grenade) doesn't.
    The middle is the WHOLE name's, from where the piece lines up with it,
    so a character the reader missed at one end doesn't move it."""
    want = [(n, _glyphs(n)) for n in names]
    shun = [_glyphs(a) for a in avoid]
    hits = []
    for text, xs, ys, hs in _script_lines(words):
        best = None
        for name, g in want:
            if len(set(g) & set(text)) < len(set(g)) / 2:
                continue                         # another script, or chat
            sm = difflib.SequenceMatcher(None, "", g)
            for size in range(max(1, len(g) - 2), len(g) + 3):
                for i in range(max(1, len(text) - size + 1)):
                    piece = text[i:i + size]
                    # quick_ratio is never below ratio: a piece that can't
                    # pass, or can't beat the best one, isn't compared in full
                    sm.set_seq1(piece)
                    top = sm.quick_ratio()
                    if top < SCRIPT_MATCH or (best and top <= best[0]):
                        continue
                    r = sm.ratio()
                    if best is None or r > best[0]:
                        best = (r, i, i + len(piece), name)
        if best is None or best[0] < SCRIPT_MATCH:
            continue
        r, i, j, name = best
        if shun and max(difflib.SequenceMatcher(None, text[i:j], a).ratio()
                        for a in shun) >= r:
            continue
        g = _glyphs(name)
        # one character to the next (negative right to left), and the
        # longest run of the piece that is the name, to pin it with
        step = ((xs[j - 1] - xs[i]) / (j - 1 - i) if j - 1 > i else
                hs[i] * (-1 if _rtl(g) else 1))
        a, b, _n = max(difflib.SequenceMatcher(
            None, text[i:j], g).get_matching_blocks(), key=lambda m: m[2])
        cx = xs[i + a] + ((len(g) - 1) / 2 - b) * step
        hits.append((cx, sum(ys[i:j]) / (j - i), max(hs[i:j]), r, name))
    return hits


def random_label(t, width):
    """The word of RANDOM_WORDS a word read off the screen is, if it's the
    Random tile's name - as wide as that name is, not a word of chat - else
    None."""
    for w in RANDOM_WORDS:
        if (_like(t, w) >= 0.8 and width
                >= AUTO_LABEL_MIN * AUTO_LABEL_W * len(w) / len("random")):
            return w
    return None


def is_random_label(t, width):
    """A word read off the screen is the Random tile's name: it says Random
    and is as wide as that name is, not a word of chat."""
    return random_label(t, width) is not None


def _random_ref():
    if "ref" not in _AUTO:
        ref = None
        for path in (AUTO_RANDOM_REF, TEMPLATE_PATH):
            if ref is None and os.path.exists(path):
                ref = read_gray(path)
        _AUTO["ref"] = ref
    return _AUTO["ref"]


def match_random_ref(gray, near, s, reach):
    """The built-in Random picture at sizes around s, near a point (None:
    anywhere). (score, (x, y) of its click spot, size it matched at)."""
    ref = _random_ref()
    best = (0.0, None, s)
    if ref is None:
        return best
    H, W = gray.shape[:2]
    for k in np.arange(0.85, 1.21, 0.05):
        sc = s * k
        tpl = cv2.resize(ref, None, fx=sc, fy=sc, interpolation=(
            cv2.INTER_AREA if sc < 1 else cv2.INTER_LINEAR))
        th, tw = tpl.shape
        if near is None:
            x0, y0, x1, y1 = 0, 0, W, H
        else:
            x0 = int(max(0, near[0] - reach - tw / 2))
            y0 = int(max(0, near[1] - reach - th / 2))
            x1 = int(min(W, near[0] + reach + tw / 2))
            y1 = int(min(H, near[1] + reach + th / 2))
        win = gray[y0:y1, x0:x1]
        if win.shape[0] < th or win.shape[1] < tw:
            continue
        _, score, _, loc = cv2.minMaxLoc(
            cv2.matchTemplate(win, tpl, cv2.TM_CCOEFF_NORMED))
        if score > best[0]:
            best = (float(score),
                    (x0 + loc[0] + tw / 2, y0 + loc[1] + th / 2), sc)
    return best


def find_slot_box(gray, guess, s):
    """The middle of the selected loadout slot's white outline near guess,
    or None. The brightness bar follows the screen, so dark maps work."""
    H, W = gray.shape[:2]
    r = int(70 * s)
    x0, y0 = max(0, int(guess[0] - r)), max(0, int(guess[1] - r))
    win = gray[y0:min(H, int(guess[1] + r)), x0:min(W, int(guess[0] + r))]
    if not win.size:
        return None
    lim = max(120.0, min(225.0, float(np.percentile(win, 99.5)) - 20))
    n, _, stats, _ = cv2.connectedComponentsWithStats(
        (win > lim).astype(np.uint8))
    side = AUTO_SLOT_BOX * s
    best = None
    for x, y, w, h, area in stats[1:n]:
        if 0.7 * side < w < 1.3 * side and 0.7 * side < h < 1.3 * side \
                and area < 0.5 * w * h:      # an outline, not a filled block
            c = (x0 + x + w / 2, y0 + y + h / 2)
            d = abs(c[0] - guess[0]) + abs(c[1] - guess[1])
            if best is None or d < best[1]:
                best = (c, d)
    return best[0] if best else None


def _find_in(gray, words):
    out = {"random": None, "launcher": None, "slot": None, "scale": 1.0,
           "how": {}, "why": [], "short": ""}

    def miss(why, short):
        out["why"].append(why)
        out["short"] = out["short"] or short

    # Random: its name says roughly where and how big, its picture pins it
    best = None
    for t, x, y, ww, hh, _ in words:
        word = random_label(t, ww)
        if word is None:
            continue
        # how big the UI is, from how wide its name reads
        s = max(0.6, min(2.5, ww / (AUTO_LABEL_W * len(word) / 6)))
        label = (x + ww / 2, y + hh / 2)
        guess = (label[0], label[1] - AUTO_LABEL_UP * s)
        score, pt, sc = match_random_ref(gray, guess, s, 40 * s)
        if word != "random" and score < 0.75:
            continue          # a name in another language needs the picture
        cand = ((score, pt, sc, label) if score >= 0.75
                else (score, guess, s, label))
        if best is None or cand[0] > best[0]:
            best = cand
    if best is None:
        # its name not in Latin letters: how big the UI is can't be told
        # from how wide the name reads, so the picture is tried at sizes
        # from 0.7 to 2.4 above it, and has to match
        for cx, cy, _h, _r, _name in script_hits(words, SCRIPT_RANDOM):
            for base in (0.8, 1.0, 1.25, 1.6, 2.0):
                score, pt, sc = match_random_ref(
                    gray, (cx, cy - AUTO_LABEL_UP * base), base, 40 * base)
                if score >= 0.75 and (best is None or score > best[0]):
                    best = (score, pt, sc, (cx, cy))
    if best is None:
        # no name read: the picture alone, across the screen at UI sizes
        # from 0.85 to 1.7, held to a higher bar
        for base in (1.0, 1.4):
            score, pt, sc = match_random_ref(gray, None, base, 0)
            if score >= 0.85 and (best is None or score > best[0]):
                best = (score, pt, sc, None)
                out["how"]["random"] = f"picture only ({score:.2f})"
    if best is None:
        miss("there's no Random tile on screen - open the weapon picker in "
             "Free For All first", "open the weapon picker first")
        return out
    score, pt, s, rlabel = best
    rx, ry = int(round(pt[0])), int(round(pt[1]))
    out["random"], out["scale"] = (rx, ry), s
    out["how"].setdefault("random", f"name + picture ({score:.2f})"
                          if score >= 0.75 else "name")
    pitch = AUTO_PITCH * s

    # Grenade Launcher: any readable piece of its name ("Launcher",
    # "Gr enode", "ncher") says where the WHOLE name is, so its middle - the
    # tile's middle - comes out right either way
    lines = {}
    for t, x, y, ww, hh, key in words:
        low = _letters(t)
        if len(low) < 3 or _is_script(t):
            continue        # 1.3.2: a word in other letters (Russian...) is
                            # script_hits' - as look-alike Latin letters it
                            # matched the Czech "Granatomet" a little off
        # the name it is a piece of - in English, or in another language
        m, full = None, None
        for name in (LAUNCHER_WORDS[:1] if _cyr_junk(t) else LAUNCHER_WORDS):
            mm = difflib.SequenceMatcher(None, low, name).find_longest_match(
                0, len(low), 0, len(name))
            if m is None or mm.size > m.size:
                m, full = mm, name
        if m.size < 3 or m.size < 0.6 * len(low):
            continue
        if m.size < 4 and not ("aunch" in low or "renad" in low):
            continue
        cw = ww / len(low)
        cx = x + (m.a - m.b) * cw + len(full) * cw / 2
        cy = y + hh / 2
        plain = max(difflib.SequenceMatcher(None, low, g).ratio()
                    for g in GRENADE_WORDS) >= 0.85
        lines.setdefault((key[0], round(cy / (12 * s))), []).append(
            (cx, cy, m.size, plain))
    def place(cx, cy, n, name=""):
        # every name in a row sits at one height, so the click spot is as
        # far above the launcher's name as Random's is above its own
        gpt = (cx, cy + (ry - rlabel[1]) if rlabel else
               cy - AUTO_LABEL_UP * s)
        col, row = (gpt[0] - rx) / pitch, (gpt[1] - ry) / pitch
        c, r = round(col), round(row)
        on_grid = (abs(col - c) < 0.3 and abs(row - r) < 0.3
                   and 0 <= r <= 6 and 0 <= c <= 4 and (c, r) != (0, 0))
        return (on_grid, n, gpt, c, r, name)

    found = []
    for parts in lines.values():
        n = sum(p[2] for p in parts)
        if n < 5:                            # a real chunk of the name
            continue
        if all(p[3] for p in parts):
            continue                         # just "Grenade": the utility
        found.append(place(sum(p[0] * p[2] for p in parts) / n,
                           sum(p[1] * p[2] for p in parts) / n, n))
    if not any(f[0] for f in found):
        # not in Latin letters: Russian, Japanese, Korean, Chinese, Thai...
        for cx, cy, _h, score, name in script_hits(words, SCRIPT_LAUNCHER,
                                                   SCRIPT_GRENADE):
            found.append(place(cx, cy, score * len(_glyphs(name)), name))
    found.sort(key=lambda f: (f[0], f[1]), reverse=True)
    if found and found[0][0]:
        _, _, gpt, c, r, name = found[0]
        out["launcher"] = (int(round(gpt[0])), int(round(gpt[1])))
        out["how"]["launcher"] = (f"name{f' {name}' if name else ''}, "
                                  f"column {c + 1} row {r + 1}")
    elif found:
        miss("read a Grenade Launcher name, but it isn't on the weapon grid",
             "the launcher isn't on the grid")
    else:
        miss("couldn't read Grenade Launcher - is the primary weapons tab "
             "showing?", "couldn't read Grenade Launcher")

    # the first loadout slot: a fixed spot above the grid, snapped onto its
    # white outline when that's there
    guess = (rx + AUTO_SLOT[0] * s, ry + AUTO_SLOT[1] * s)
    box = find_slot_box(gray, guess, s)
    spt = box or guess
    out["slot"] = (int(round(spt[0])), int(round(spt[1])))
    out["how"]["slot"] = "white outline" if box else "measured spot"
    return out


PICKER_HINT_REF = 0.80        # the built-in Random picture, anywhere on screen


def random_ref_quick(gray):
    """The built-in Random picture looked for anywhere on a 1080-tall grey
    screenshot, at half size: 4x quicker than full size (0.15 s, not 0.65)
    and within 0.02 of its score. Clean pickers 0.90-1.00; nothing else on
    69 other screens went over 0.77."""
    half = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    return match_random_ref(half, None, 0.5, 0)[0]


def picker_hint(bgr, gray=None, words=None):
    """The AI's cheap first look: could a weapon picker be open? One quick
    read for the word Random, else the built-in Random picture. About 0.4 s,
    where the full read of a screen with no picker on it took 3-5 s - and the
    run can't jump or react while it reads. Right on all 109 test screens:
    every real picker (3 layouts, 40 real pick shots) and nothing else.
    words: a list that gets the words this read, for find_setup to reuse."""
    got = read_words(bgr, AUTO_PASSES[:1])
    if words is not None:
        words.extend(got)
    if any(is_random_label(w[0], w[3]) for w in got):
        return True
    if gray is None:
        gray = _virt(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
    return random_ref_quick(gray) >= PICKER_HINT_REF


def find_setup(bgr, first=None):
    """Find Random, Grenade Launcher and the first loadout slot on a weapon
    picker screenshot (BGR, any size). All spots in the 1080-tall picture:
    {"random", "launcher", "slot": (x, y) or None, "scale", "how": {...},
    "why": [...], "short": "..."}. first: the words picker_hint already read
    off this same screenshot (its first pass), so they aren't read twice."""
    gray = _virt(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
    words = (list(first) + read_words(bgr, AUTO_PASSES[1:])
             if first is not None else read_words(bgr))
    res = _find_in(gray, words)

    def got(r):
        return (r["random"] is not None) + (r["launcher"] is not None)
    if got(res) < 2:
        more = read_words(bgr, (AUTO_LAST_PASS,))
        if more:
            words = words + more
            again = _find_in(gray, words)
            if got(again) > got(res):
                res = again
    if got(res) < 2:
        # Rivals in Russian, Japanese...: read again with this PC's reader
        # for that language. Never on a PC that only has Latin languages.
        for tag, eng in ocr_engines_more():
            words = words + read_words(bgr, AUTO_PASSES, eng, tag)
            again = _find_in(gray, words)
            if got(again) > got(res):
                res = again
            if got(res) == 2:
                break
    return res


def draw_setup(bgr, res, path):
    """What auto setup found, ringed on a COPY of the screenshot (1080
    tall). _virt hands a 1080 screen back as-is, and drawing on that put
    rings into the pictures the setup then saved."""
    img = np.array(_virt(bgr), copy=True)
    for key, colour in (("random", (90, 220, 90)), ("launcher", (80, 80, 255)),
                        ("slot", (255, 200, 60))):
        pt = res.get(key)
        if pt:
            cv2.circle(img, pt, 16, colour, 3)
            cv2.putText(img, key, (pt[0] + 20, pt[1] + 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, colour, 2)
    write_png(path, img)


# ---- 1.3 the AI is the default: Start works with no setup at all. The run
# reads the weapon picker the first time it opens (two looks that agree, so a
# menu still sliding in isn't saved), saves the setup and picks at once. It
# reads it again when the screen changed since the setup, when picks keep
# failing, or when the saved Random picture stops matching an open picker.
AI_LOOK_EVERY = 0.4        # between looks while it waits for the first picker
                           # (0.8 before 1.3's faster first pick; a look at a
                           # screen with no picker takes ~0.25 s)
AI_AGREE_PX = 6            # the two looks must agree this closely
AI_QUICK_GAP = 0.15        # the second look: this long after the first read
AI_RELEARN_FAILS = 3       # failed picks in a row before it reads again
AI_RELEARN_GAP = 120.0     # ...but not more often than this
AI_PEEK_AFTER = 120.0      # no picker matched for this long: look with the AI
AI_PEEK_EVERY = 20.0       # ...this often
AI_GLANCE_AFTER = 3.0      # no picker matched for this long: glance for one
AI_GLANCE_EVERY = 2.0      # ...this often, with the built-in Random picture
AI_GLANCE_BACKOFF = 20.0   # a glance that was wrong: none for this long
AI_GIVE_HINT_AFTER = 3     # unreadable pickers before it says set up by hand
AI_TAB_GAP = 20.0          # at most one "show the weapons tab" click this often


def ai_available():
    """Can this PC run the AI setup (Windows text recognition)?"""
    return ocr_engine() is not None


def setups_agree(a, b, px=AI_AGREE_PX):
    """Two find_setup results found Random and the launcher in the same
    places (within px)."""
    for key in ("random", "launcher"):
        p, q = a.get(key), b.get(key)
        if p is None or q is None:
            return False
        if max(abs(p[0] - q[0]), abs(p[1] - q[1])) > px:
            return False
    return True


def find_launcher_in_grid(cal, random_pos, threshold):
    """Hunt the whole weapon grid for the launcher. (score, (x, y) or None)."""
    gl = cal.get("_gl_tile")
    if gl is None:
        return None, None
    try:
        shot = grab_gray()
    except Exception:
        return 0.0, None
    h, w = shot.shape
    th, tw = gl.shape
    g = max(1.0, ui_growth())       # with Windows scaling the tiles are bigger
    x0 = max(0, random_pos[0] - int(GRID_LEFT * g))
    y0 = max(0, random_pos[1] - int(GRID_UP * g))
    x1 = min(w, random_pos[0] + int(GRID_RIGHT * g))
    y1 = min(h, random_pos[1] + int(GRID_DOWN * g))
    win = shot[y0:y1, x0:x1]
    if win.shape[0] < th or win.shape[1] < tw:
        return 0.0, None
    res = cv2.matchTemplate(win, gl, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    if score < threshold:
        return score, None
    return score, (x0 + loc[0] + tw // 2, y0 + loc[1] + th // 2)


def verify_launcher(cal, expect, threshold, search=30):
    """Is the Grenade Launcher really where we think? (score, (x, y) or None).

    Searches a small window AROUND the expected point rather than testing one
    pixel, so slight drift is corrected instead of fatal. The window is kept
    well under one tile: weapon art is mostly dark barrels, several tiles look
    alike in grayscale, and a wide search let the Grenade Launcher template
    match the Minigun sitting next to it.
    """
    gl = cal.get("_gl_tile")
    if gl is None:
        return None, None            # older calibration: nothing to check with
    shot = grab_gray()
    h, w = shot.shape
    th, tw = gl.shape
    x0 = max(0, expect[0] - tw // 2 - search)
    y0 = max(0, expect[1] - th // 2 - search)
    x1 = min(w, expect[0] + tw // 2 + search)
    y1 = min(h, expect[1] + th // 2 + search)
    win = shot[y0:y1, x0:x1]
    if win.shape[0] < th or win.shape[1] < tw:
        return 0.0, None
    res = cv2.matchTemplate(win, gl, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    if score < threshold:
        return score, None
    return score, (x0 + loc[0] + tw // 2, y0 + loc[1] + th // 2)


# Roblox has (at least) two of these dialogs and they are the SAME widget:
#   Disconnected     -> Leave / Reconnect   button at (992, 626), 175x36
#   Connection Failed -> Cancel / Retry     button at (1052, 626), 175x36
# Same size, same height on screen; the right-hand button is the one to press.
# Retry is dimmer than Reconnect and its background is the loading screen
# rather than black, which is why a white-only, near-black-only test caught
# just the first one.
#
# Measured across both dialogs, the weapon picker, the melee tab, in-game, and
# five real pick screenshots: these two together fire on the dialogs and on
# nothing else.
DIALOG_DARK = 60.0        # dimmed background behind a modal
DIALOG_LIGHT = 150        # the button is lighter than anything around it


def roblox_running():
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq RobloxPlayerBeta.exe"],
            capture_output=True, text=True, timeout=10,
            creationflags=0x08000000).stdout
        return "RobloxPlayerBeta" in out
    except Exception:
        return False


# Roblox gone for this long in the middle of a run = it closed or crashed.
# Without this the macro sat on "Paused" forever - fatal for an overnight run.
ROBLOX_GONE_AFTER = 45.0
ROBLOX_REOPENS_PER_HOUR = 3       # never a crash-and-relaunch loop
RECONNECTS_PER_HOUR = 6           # presses of Reconnect: then it waits
# Running with no window this long = stuck (crash box, never-exited client).
ROBLOX_STUCK_AFTER = 90.0
# The game picture not changing AT ALL for this long, while the macro keeps
# jumping and firing, means Roblox froze: it lost the server, and only shows
# the 277 disconnect many minutes later, if ever. Rivals never holds that
# still - even alone in an empty server, the jumping moves the view.
FROZEN_AFTER = 240.0
FROZEN_CHECK_EVERY = 5.0
FRAME_SAME = 2              # thumbnails this close are the same picture


def frame_thumb():
    """A 64x36 greyscale thumbnail of the screen, or None."""
    try:
        return cv2.resize(grab_gray(), (64, 36),
                          interpolation=cv2.INTER_AREA).astype(np.int16)
    except Exception:
        return None


# CONTINUOUS | SYSTEM | DISPLAY: the PC stays awake AND the screen stays on.
# The screen matters too: everything GlassMacro does starts from a picture of
# it, and a screen that Windows has turned off can stop giving fresh pictures
# (MayhemMacro went blind overnight that way until it asked for DISPLAY too).
AWAKE_FLAGS = 0x80000000 | 0x00000001 | 0x00000002


def keep_awake(on):
    """While a run is going, keep the PC awake and the screen on - a sleeping
    PC ends an AFK session for good, and a dark screen leaves the macro blind.
    Per thread, so call it from the Tk thread."""
    try:
        flags = AWAKE_FLAGS if on else 0x80000000  # off: back to normal
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:
        return False


LOG_KEEP_BYTES = 5 * 1024 * 1024


def rotate_log(path=None, limit=LOG_KEEP_BYTES):
    """At start-up, a log over `limit` becomes log.old.txt (replacing the
    previous one) - day-long runs grew it without end. True if rotated."""
    path = path or LOG_PATH
    try:
        if os.path.getsize(path) > limit:
            os.replace(path, os.path.splitext(path)[0] + ".old.txt")
            return True
    except OSError:
        pass
    return False


REPORT_LOG_LINES = 80          # the end of log.txt a bug report carries
_TAIL_BYTES = 256 * 1024       # plenty for that, from a log of megabytes


def log_tail(path=None, n=REPORT_LOG_LINES):
    """The last n lines of log.txt, [] if there is none. Reads only the end:
    a day-long run leaves megabytes."""
    path = path or LOG_PATH
    try:
        with io.open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - _TAIL_BYTES))
            data = fh.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    if size > _TAIL_BYTES:
        lines = lines[1:]              # the first one starts mid-line
    return [ln for ln in lines if ln.strip()][-n:]


# A bug report is public. The Windows user name hides in paths (an error
# saying C:\Users\José\AppData\...), and a Discord webhook link lets anyone
# who has it post in that channel.
_USER_DIR_RE = re.compile(
    r"(?i)\b([a-z]:[\\/]+(?:users|documents and settings)[\\/]+)"
    r"[^\\/\r\n\"'<>|:*?]+")
_WEBHOOK_RE = re.compile(
    r"(?i)https?://(?:[\w-]+\.)?discord(?:app)?\.com/api/webhooks/\S+")


def scrub_private(text, user=None):
    """Text with the Windows user name out of every path and webhook links
    blanked: C:\\Users\\José\\AppData -> C:\\Users\\<you>\\AppData."""
    text = _WEBHOOK_RE.sub("<webhook link>", str(text))
    text = _USER_DIR_RE.sub(r"\1<you>", text)
    user = os.environ.get("USERNAME", "") if user is None else user
    if len(user) >= 3:                 # a path somewhere else: D:\José\...
        text = re.sub(r"(?i)(?<=[\\/])" + re.escape(user) + r"(?=[\\/])",
                      "<you>", text)
    return text


def windows_name():
    """'Windows 11 (build 26100)'. From the build: Windows 11 still calls
    itself 10 everywhere else."""
    try:
        b = sys.getwindowsversion().build
    except Exception:
        return "Windows"
    return f"Windows {'11' if b >= 22000 else '10'} (build {b})"


SINGLE_INSTANCE_MUTEX = "Local\\GlassMacro.SingleInstance"


def claim_single_instance():
    """True if no other GlassMacro is running. Two copies would both press
    keys and click in the same game; a second start just brings the open
    one to the front instead."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL,
                                 wintypes.LPCWSTR]
    handle = k32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
    # 183 = already exists. 5 = access denied, which is what a normal copy
    # gets when the first one was started with "Run as administrator".
    if ctypes.get_last_error() in (183, 5) or not handle:
        try:
            u = ctypes.windll.user32
            h = u.FindWindowW("TkTopLevel", APP_NAME) or 0
            if h:
                u.ShowWindow(h, 9)                  # SW_RESTORE
                u.SetForegroundWindow(h)
        except Exception:
            pass
        return False
    globals()["_instance_mutex"] = handle        # held until the app exits
    return True


def pin_to_own_exe(hwnd, exe=None):
    """Make "Pin to taskbar" open the GlassMacro.exe people have. Without this
    Windows pins the unpacked copy, which is gone once GlassMacro closes.
    True if Windows took it."""
    exe = exe or own_exe()

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16),
                    ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    class PropertyKey(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]

    class PropVariant(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_uint16), ("pad", ctypes.c_uint16 * 3),
                    ("text", ctypes.c_wchar_p), ("more", ctypes.c_void_p)]

    def guid(text):
        g = GUID()
        ctypes.oledll.ole32.CLSIDFromString(text, ctypes.byref(g))
        return g

    try:
        iid = guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")  # IPropertyStore
        fmt = guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}")  # AppUserModel
        store = ctypes.c_void_p()
        get = ctypes.oledll.shell32.SHGetPropertyStoreForWindow
        get.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p]
        get(hwnd, ctypes.byref(iid), ctypes.byref(store))
        table = ctypes.cast(store, ctypes.POINTER(
            ctypes.POINTER(ctypes.c_void_p))).contents
        set_value = ctypes.WINFUNCTYPE(
            ctypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p)(table[6])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])
        try:
            # 2 command, 3 icon, 4 name, and 5 the id last: it makes the
            # other three count
            for pid, text in ((2, f'"{exe}"'), (3, f"{exe},0"),
                              (4, APP_NAME), (5, "GlassMacro.App")):
                key = PropertyKey(fmt, pid)
                value = PropVariant(31, text=text)              # VT_LPWSTR
                set_value(store, ctypes.byref(key), ctypes.byref(value))
        finally:
            release(store)
        return True
    except Exception:
        return False


def relaunch_roblox(place_id, log=None):
    """Close Roblox and rejoin the place through the roblox:// handler.

    Retry on the Connection Failed dialog does not reconnect - pressing it just
    fails again - so when clicking the dialog has not helped, the only way back
    in is a fresh client.
    """
    log = log or (lambda m: None)
    log("closing Roblox")
    try:
        subprocess.run(["taskkill", "/F", "/IM", "RobloxPlayerBeta.exe"],
                       capture_output=True, timeout=15,
                       creationflags=0x08000000)
    except Exception as exc:
        log(f"  could not close it: {exc}")
    time.sleep(4.0)
    return launch_roblox(place_id, log)


def launch_roblox(place_id, log=None):
    """Open the place through the roblox:// handler. True if it launched."""
    log = log or (lambda m: None)
    url = f"roblox://experiences/start?placeId={place_id}"
    log(f"launching {url}")
    try:
        os.startfile(url)
    except Exception as exc:
        log(f"  could not launch: {exc}")
        return False
    return True


def in_lobby():
    """True when the main hub is on screen.

    A POSITIVE test, which the start-up check badly needed. Waiting for the
    weapon picker and giving up cannot tell the hub from an FFA intermission -
    both are "in the game, no picker" - so starting during an intermission made
    the macro try to scroll a menu that was not there.

    The red "To Hub" button is the signal: a solid rounded rectangle of
    saturated red, low and left of centre. Checked against the hub, both
    spectate screens, all three weapon tabs, in-game, both connection dialogs
    and six gameplay screenshots - including one full of bright red characters.
    No false positives.
    """
    try:
        img = grab_bgr()
    except Exception:
        return None
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    red = (cv2.inRange(hsv, (0, 140, 110), (10, 255, 255))
           | cv2.inRange(hsv, (170, 140, 110), (180, 255, 255)))
    nlab, _, stats, cent = cv2.connectedComponentsWithStats(red, 8)
    for i in range(1, nlab):
        x, y, bw, bh, area = stats[i]
        cx, cy = cent[i]
        if not (0.06 * w <= bw <= 0.20 * w and 0.04 * h <= bh <= 0.09 * h):
            continue
        if area < bw * bh * 0.75:
            continue
        if not (cy > 0.75 * h and 0.25 * w < cx < 0.55 * w):
            continue
        return (float(cx), float(cy))
    return None


def find_play_button():
    """Where to click the main hub's green Play button, or None.

    in_lobby() above knows the Free For All server's lobby. A fresh start, or
    being sent back, lands in the MAIN hub instead: no red button there, just
    this green Play one at the bottom centre.

    Found by colour rather than clicked at a remembered spot, because a red
    "Claim your FREE reward now!" banner often covers its lower half - and
    with Windows scaling the button is bigger and sits higher, so the old spot
    (960, 886) lands on the banner at 125% and 150%. The click goes to the
    middle of the green that is showing.

    Measured on eight layouts (16:9, 16:10 and 21:9, 720 to 1080 tall), with
    and without the banner: the visible green is 222-256 wide and 39-63 tall,
    centred across, between 0.76 and 0.86 of the way down. Checked against
    400 other screenshots - menus, picker, spectate, in-game and the death
    screen, whose green Respawn button is the same width but higher up (0.72).
    """
    try:
        img = grab_bgr()
    except Exception:
        return None
    h, w = img.shape[:2]
    y0 = int(0.70 * h)
    band = np.ascontiguousarray(img[y0:int(0.92 * h)])
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (35, 110, 120), (80, 255, 255))
    nlab, _, stats, cent = cv2.connectedComponentsWithStats(mask, 8)
    best = None
    merged = False
    for i in range(1, nlab):
        x, y, bw, bh, area = (int(v) for v in stats[i])
        cx, cy = float(cent[i][0]), float(cent[i][1]) + y0
        if not (170 <= bw <= 300 and 16 <= bh <= 90):
            # green over the button's spot that is too big to be it: the
            # button ran into green around it (a glowing green pad right
            # above it, on a real hub). The AI reads "Play" instead.
            if (area >= 2000 and x <= w / 2 <= x + bw
                    and y0 + y <= PLAY_AT * h <= y0 + y + bh):
                merged = True
            continue
        if abs(cx - w / 2) > 50 or not 0.75 * h <= cy <= 0.88 * h:
            continue
        if area < bw * bh * 0.50:           # a filled button, text and all
            continue
        if best is None or area > best[2]:
            best = (x + bw / 2.0, y0 + y + bh * 0.45, area)
    if best:
        return (float(best[0]), float(best[1]))
    return read_play_button(img) if merged else None


PLAY_AT = 0.82                # the hub's Play button, down the screen
PLAY_WORD_H = (18.0, 48.0)    # "Play" on it: 30px tall at 100%, more scaled


def read_play_button(img):
    """The hub's Play button found by its word, for when its green ran into
    green around it: "Play" read at the bottom centre, with the button's
    green right around the word. img: the 1080-tall BGR picture. (x, y) or
    None. Only a strip of the screen is read, so it's quick."""
    if ocr_engine() is None:
        return None
    h, w = img.shape[:2]
    x0 = max(0, int(w / 2 - 260))
    y0 = int(0.72 * h)
    crop = np.ascontiguousarray(img[y0:int(0.90 * h), x0:int(w / 2 + 260)])
    if crop.size == 0:
        return None
    green = cv2.inRange(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV),
                        (35, 110, 120), (80, 255, 255))
    up = 2.0
    # 1.3.2: "Play" in any language - this PC's main reader first, then its
    # readers for languages not in Latin letters (if it has any)
    readers = [None] + [e for _tag, e in ocr_engines_more()]
    for eng, lim in [(e, lim) for e in readers for lim in (170, 140)]:
        big = cv2.resize(white_text(crop, lim), None, fx=up, fy=up,
                         interpolation=cv2.INTER_CUBIC)
        got = ocr_words(big, eng)
        boxes = [(x, y, ww, hh) for t, x, y, ww, hh, _ in got
                 if _letters(t) in PLAY_WORDS]
        if eng is not None:
            boxes += [(cx - hh, cy - hh / 2, 2 * hh, hh) for cx, cy, hh
                      in script_phrase_hits(got, PLAY_SCRIPT)]
        for x, y, ww, hh in boxes:
            x, y, ww, hh = x / up, y / up, ww / up, hh / up
            cx, cy = x0 + x + ww / 2, y0 + y + hh / 2
            if not PLAY_WORD_H[0] <= hh <= PLAY_WORD_H[1]:
                continue
            if abs(cx - w / 2) > 50 or not 0.75 * h <= cy <= 0.88 * h:
                continue
            # a green button around the word, not white "Play" on anything
            box = green[int(max(0, y - 0.4 * hh)):int(y + 1.4 * hh),
                        int(max(0, x - 0.6 * ww)):int(x + 1.6 * ww)]
            if box.size and (box > 0).mean() >= 0.45:
                return (float(cx), float(cy))
    return None


def at_hub():
    """Somewhere the menu has to be walked from: the Free For All lobby (red
    To Hub button) or the main hub (green Play button)."""
    return in_lobby() or find_play_button()


FFA_TITLE_MIN_H = 30          # the tile's title is ~70px tall; chat is ~12


def find_ffa_title(bgr=None):
    """Where "Free For All" is written on the mode list, in the 1080-tall
    picture, or None (no text recognition, or not on screen).

    The AI reads the name rather than trusting a remembered spot, so a list
    that changed - an event adds a mode below it - still gets the right tile.
    Read on all eight layouts (16:9, 16:10 and 21:9, 720 to 1080 tall), and
    nothing on 60 other screens: the title is big "Free ... All" on one line,
    so a word or two of chat never counts.
    """
    if ocr_engine() is None:
        return None
    if bgr is None:
        bgr = np.ascontiguousarray(np.array(ImageGrab.grab())[:, :, ::-1])
    vw = bgr.shape[1] * VIRT_H / max(1, bgr.shape[0])
    every = read_words(bgr)
    words = [(x, y, w, h, _letters(t)) for t, x, y, w, h, _ in every
             if h >= FFA_TITLE_MIN_H and _letters(t) in ("free", "for", "all")]
    best = None
    for fx, fy, fw, fh, ft in words:
        if ft != "free":
            continue
        mid = fy + fh / 2
        # "All" on the same line, a word's gap to the right. "For" is often
        # not read on small layouts, so it isn't required.
        alls = [w for w in words if w[4] == "all" and w[0] > fx + fw * 0.5
                and abs(w[1] + w[3] / 2 - mid) < fh / 2
                and w[0] - (fx + fw) < 5 * fh]
        a3 = min(alls, key=lambda w: w[0]) if alls else None
        if not a3:
            continue
        cx, cy = (fx + a3[0] + a3[2]) / 2, mid
        if not (0.2 * vw < cx < 0.8 * vw and 0.15 * VIRT_H < cy < 0.95 * VIRT_H):
            continue
        if best is None or fh > best[2]:
            best = (cx, cy, fh)
    if best is None:
        # 1.3.2: Rivals in another language - its name for Free For All
        hits = [(cx, cy, h) for cx, cy, h, _r
                in phrase_hits(every, FFA_WORDS, FFA_TITLE_MIN_H)]
        if FFA_SCRIPT and ocr_engines_more():
            hits += script_phrase_hits(other_lang_words(bgr), FFA_SCRIPT,
                                       FFA_TITLE_MIN_H)
        for cx, cy, h in hits:
            if (0.2 * vw < cx < 0.8 * vw and 0.15 * VIRT_H < cy < 0.95 * VIRT_H
                    and (best is None or h > best[2])):
                best = (cx, cy, h)
    return (best[0], best[1]) if best else None


JOIN_TEXT_MIN_H = 15          # "Join this game!" is ~19-25px; chat is ~12
JOIN_TEXT_TO_BUTTON = 4.6     # the green Play sits this many word-heights
                              # below the middle of the words (3.9-4.9 on
                              # the 8 layouts and 2 real spectate shots)
REJOIN_TELEPORT_EXTRA = 15.0  # teleporting takes a while: wait this much more


def read_after_ffa(bgr=None):
    """What the screen says right after Free For All is clicked, read by the
    AI: ("teleport", None) - Rivals is already taking you into the game, so
    there is no Play to press (the blind click used to land on the loading
    screen); ("join", (x, y)) - spectating, and (x, y) is the green Play
    under "Join this game!", in the 1080-tall picture; or None (nothing
    read: the remembered spot is used).

    The words must be big and in the middle of the screen, so the same
    words typed in chat (small, top left) never count.
    """
    if ocr_engine() is None:
        return None
    if bgr is None:
        bgr = np.ascontiguousarray(np.array(ImageGrab.grab())[:, :, ::-1])
    vw = bgr.shape[1] * VIRT_H / max(1, bgr.shape[0])
    lines = {}
    every = read_words(bgr)
    if any(r for *_c, r in phrase_hits(every, TELEPORT_WORDS,
                                       JOIN_TEXT_MIN_H)) or any(
            h >= JOIN_TEXT_MIN_H and ("teleport" in _letters(t)
                                      or "teletransport" in _letters(t))
            for t, _x, _y, _w, h, _l in every):
        return ("teleport", None)
    for t, x, y, w, h, line in every:
        lt = _letters(t)
        if lt in ("join", "this", "game") and h >= JOIN_TEXT_MIN_H:
            lines.setdefault(line, {})[lt] = (x, y, w, h)
    for ws in lines.values():
        # "Join" itself is sometimes not read (21:9): "this game" is enough
        if "this" not in ws or "game" not in ws:
            continue
        tx, ty, tw, th = ws["this"]
        gx, gy, gw, gh = ws["game"]
        jx = ws["join"][0] if "join" in ws else tx - (gx - tx)
        if not jx < tx < gx < tx + 6 * th:
            continue
        cx, cy = (jx + gx + gw) / 2, ty + th / 2
        if not (0.3 * vw < cx < 0.8 * vw and 0.4 * VIRT_H < cy < 0.85 * VIRT_H):
            continue
        return ("join", (cx, cy + JOIN_TEXT_TO_BUTTON * th))
    # 1.3.2: Rivals in another language - "Join this game!" in it
    hits = [(cx, cy, h) for cx, cy, h, _r
            in phrase_hits(every, JOIN_WORDS, JOIN_TEXT_MIN_H)]
    if ocr_engines_more():
        more = other_lang_words(bgr)
        if script_phrase_hits(more, TELEPORT_SCRIPT, JOIN_TEXT_MIN_H):
            return ("teleport", None)
        hits += script_phrase_hits(more, JOIN_SCRIPT, JOIN_TEXT_MIN_H)
    for cx, cy, h in hits:
        if 0.3 * vw < cx < 0.8 * vw and 0.4 * VIRT_H < cy < 0.85 * VIRT_H:
            return ("join", (cx, cy + JOIN_TEXT_TO_BUTTON * h))
    return None


MATCH_CLOCK = re.compile(r"\d{1,2}:\d{2}")


def read_match_clock(bgr=None):
    """The match clock at the top middle ("3:13"), read by the AI, or None
    (no clock on screen, or no text recognition). It sits in its own dark
    box, so it reads the same on any map: read on all 6 real stall shots."""
    if ocr_engine() is None:
        return None
    if bgr is None:
        bgr = np.ascontiguousarray(np.array(ImageGrab.grab())[:, :, ::-1])
    vw = bgr.shape[1] * VIRT_H / max(1, bgr.shape[0])
    # the whole screen, not just the top: a cut-off strip read worse
    for t, x, y, w, h, _ in read_words(bgr):
        if (MATCH_CLOCK.fullmatch(t) and h >= 10
                and 0.42 * vw < x + w / 2 < 0.58 * vw and y < 0.08 * VIRT_H):
            return t
    return None


# ---- 1.3 the AI checks every pick. Rivals prints the weapon in your hands
# over the hotbar, bottom right, ending at the screen's right edge: on a 1080
# screen "Grenade Launcher" reads at x 1568-1904, y ~870, 27-38px tall (gold
# on the owner's PC; other names are white). The death screen's text sits in
# the same rows but ends near x 1600, so only a name that reaches the right
# edge counts. Read right on 4 real stall shots and 2 other in-game shots
# ("Wildcat", "Fists"); nothing on 9 death screens counted.
HELD_BOX = (700, 340, 125)    # width from the right, top and bottom from the
                              # bottom edge - 1080 tall, UI at 100%. Not lower:
                              # with the hotbar in the picture "Fists" was
                              # never read
HELD_EDGE = 50.0              # the name ends this close to the right edge
HELD_MIN_H = 20.0             # ...and is at least this tall
HELD_FIRST = 2.5              # after a pick, before the first read
HELD_AGAIN = 1.0              # between reads
HELD_FOR = 15.0               # nothing read this long after a pick: let it be
HELD_GIVE_UP = 3              # "wrong weapon" this many times in a row: the
                              # name can't be read right here, stop checking
SCAN_1 = 0x02                 # key 1: the first (primary) weapon


def _held_pictures(crop):
    """The two ways the held name reads: plain grey (white names) and only
    the gold pixels (the gold name on a bright wall was lost in plain grey)."""
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    gold = ((hsv[..., 0] >= 15) & (hsv[..., 0] <= 40) & (hsv[..., 1] > 90)
            & (hsv[..., 2] > 170))
    return (cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY),
            255 - gold.astype(np.uint8) * 255)


def held_name_is(t):
    """A name read over the hotbar: "launcher", "other", or None when it's
    too close to call. The English name may read a little garbled
    ("Grenaaed.un?her" is 0.79 like it); a name in another language must
    read nearly whole, or "Grenade" (a utility) would pass for the French
    "Lance-grenades". Checked on every Rivals weapon name: all "other".
    Not in Latin letters (Russian, Japanese...): like a SCRIPT_LAUNCHER name
    and not the plain grenade, or "other" when it's nothing like one."""
    low = _letters(t)
    g = _glyphs(t)
    if _is_script(t):
        rl = max(difflib.SequenceMatcher(None, g, _glyphs(n)).ratio()
                 for n in SCRIPT_LAUNCHER)
        rg = max(difflib.SequenceMatcher(None, g, _glyphs(n)).ratio()
                 for n in SCRIPT_GRENADE)
        if rl >= SCRIPT_MATCH and rl > rg:
            return "launcher"
        return "other" if rl < 0.6 or rg >= rl else None
    if len(low) < 3:
        return None
    en = difflib.SequenceMatcher(None, low, "grenadelauncher").ratio()
    tr = 0.0 if _cyr_junk(t) else max(
        difflib.SequenceMatcher(None, low, _letters(w)).ratio()
        for w in LAUNCHER_WORDS[1:])
    # 1.3.2: the plain grenade ("Granat" is 0.8 like the Polish "Granatnik")
    gr = max(difflib.SequenceMatcher(None, low, _letters(g)).ratio()
             for g in GRENADE_WORDS)
    if "aunch" in low or en >= 0.7 or (tr >= 0.8 and tr > gr):
        return "launcher"
    if gr == 1.0 and tr < 1.0:
        return "other"                  # exactly a plain grenade's name
    if en < 0.66 and tr < 0.75:
        return "other"
    return None


def read_held(bgr, s=None):
    """What's in your hands, read off a screenshot (BGR, any size):
    ("launcher" | "other" | None, the name read). None: no name read, or
    one too garbled to call. s: the UI size (ui_growth())."""
    if ocr_engine() is None:
        return None, ""
    img = np.ascontiguousarray(_virt(bgr))       # grab_bgr() is a view
    H, W = img.shape[:2]
    s = max(1.0, ui_growth() if s is None else s)
    bw, top, bot = HELD_BOX
    x0, y0 = max(0, int(W - bw * s)), max(0, int(H - top * s))
    crop = img[y0:max(y0 + 1, int(H - bot * s)), x0:W]
    if crop.shape[0] < 10 or crop.shape[1] < 10:
        return None, ""
    other = None                # (name, written in non-Latin letters)
    script = False              # some reader saw a name in non-Latin letters
    # Rivals in Russian, Japanese...: this PC's reader for that language too
    engines = [None] + [e for _tag, e in ocr_engines_more()]
    for eng, pic in ((e, p) for e in engines for p in _held_pictures(crop)):
        big = cv2.resize(pic, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        lines = {}
        for t, x, y, w, h, ln in ocr_words(big, eng):
            lines.setdefault(ln, []).append((x / 2, t, (x + w) / 2, h / 2))
        for ws in lines.values():
            ws.sort()
            if (x0 + max(q[2] for q in ws) < W - HELD_EDGE * s
                    or max(q[3] for q in ws) < HELD_MIN_H * s):
                continue
            parts = [q[1] for q in ws]
            if _rtl(_glyphs("".join(parts))):
                parts.reverse()                  # Arabic reads right to left
            name = " ".join(parts)
            what = held_name_is(name)
            if what == "launcher":
                return "launcher", name
            glyph = _is_script(name)
            script = script or glyph
            if what == "other" and (other is None or (glyph and not other[1])):
                other = (name, glyph)
    if other and script and not other[1]:
        # the name is in Russian, say: what the English reader made of it is
        # junk, and the Russian reader couldn't call it - read again, never
        # "wrong weapon" (that presses 1 and re-picks)
        other = None
    return ("other", other[0]) if other else (None, "")


JOIN_READ_EVERY = 1.0      # reading the words takes a moment: not every look
JOIN_SAME_SPOT = 60        # the words belong to a button this close
_join_read = {"at": 0.0, "spot": None}


def _join_words_at(cx, cy, img):
    """Does the AI read "Join this game!" right above this green button?"""
    now = time.time()
    if not 0 <= now - _join_read["at"] < JOIN_READ_EVERY:
        try:
            after = read_after_ffa(np.ascontiguousarray(img))
        except Exception:
            after = None
        _join_read["spot"] = after[1] if after and after[0] == "join" else None
        _join_read["at"] = now
    spot = _join_read["spot"]
    return (spot is not None and abs(spot[0] - cx) <= JOIN_SAME_SPOT
            and abs(spot[1] - cy) <= JOIN_SAME_SPOT)


def find_join_button():
    """Centre of the green "Join this game!" button while spectating, or None.

    A pink or red wall behind it melts into the red leave button next to it,
    and that neighbour is what proves it's Join (a real run sat 20 s in front
    of a pink wall like that). Then the AI reads the words above it instead.

    Joining through the menu often lands in SPECTATE rather than in the match -
    a "Join this game!" prompt with a green play button, and no weapon picker.
    Clicking the menu again from there does nothing, because the menu is gone.

    Found by colour, so it needs no teaching. Rivals maps are full of green, but
    grass is not a small saturated rectangle low and centre of the screen -
    tested against both spectate screens, the picker, the melee tab, in-game,
    both connection dialogs and six real gameplay screenshots.

    The death screen's green RESPAWN button sits in the same spot and used to
    match too - once per death, which was 3,321 of 4,755 lines in one 10h log.
    WIDTH is what separates them: Join measured 110-112px, Respawn 192px (both
    on 1920x1080), so the cap is 0.08 of the screen, 153px. Respawn needs no
    handling of its own - tapping space, which the macro does anyway, is it.
    """
    try:
        img = grab_bgr()
    except Exception:
        return None
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    # Lime only. Join measured hue 39-48; up to 85 also took in TEAL, and a
    # killer's pixel-art sniper skin (hue 85, 124x89) passed every other test
    # below - 41 false "Join prompt" lines in half an hour, and a real click.
    mask = cv2.inRange(hsv, (35, 120, 120), (62, 255, 255))
    red = (cv2.inRange(hsv, (0, 140, 90), (10, 255, 255))
           | cv2.inRange(hsv, (170, 140, 90), (180, 255, 255)))
    rn, _, rstats, rcent = cv2.connectedComponentsWithStats(red, 8)
    nlab, _, stats, cent = cv2.connectedComponentsWithStats(mask, 8)
    best = maybe = None
    for i in range(1, nlab):
        x, y, bw, bh, area = stats[i]
        cx, cy = cent[i]
        # 0.08, not wider: Respawn is 0.10 of the screen and must not count
        if not (0.03 * w <= bw <= 0.08 * w and 0.025 * h <= bh <= 0.09 * h):
            continue
        if area < bw * bh * 0.55:               # solid, not a scatter of leaves
            continue
        if not (0.55 * h < cy < 0.85 * h and 0.30 * w < cx < 0.75 * w):
            continue
        # A button's shape: Join is 2.07 wide for every 1 tall. Weapon art
        # that happens to be green is blockier (the sniper skin was 1.39).
        if not 1.6 <= bw / bh <= 2.6:
            continue
        # The white play arrow in the middle - 45% of the centre on both Join
        # shots, 0% on the sniper skin.
        core = img[y + bh // 4: y + 3 * bh // 4, x + bw // 3: x + 2 * bw // 3]
        if core.size == 0 or float((core.min(axis=2) > 200).mean()) < 0.15:
            continue
        # And its neighbour: spectate always puts the red leave button just
        # to the LEFT, level with it (49-56px gap on both shots).
        if not any(0 <= x - (rstats[j][0] + rstats[j][2]) <= 90
                   and abs(rcent[j][1] - cy) < bh * 0.5
                   and rstats[j][3] >= bh * 0.6 and rstats[j][2] >= bw * 0.5
                   for j in range(1, rn)):
            if maybe is None or area > maybe[2]:
                maybe = (float(cx), float(cy), area)
            continue
        if best is None or area > best[2]:
            best = (float(cx), float(cy), area)
    if best is None and maybe and _join_words_at(maybe[0], maybe[1], img):
        best = maybe
    return (best[0], best[1]) if best else None


JOIN_AIM_WAIT = 0.10       # on the button: look once more before pressing
JOIN_SLID = 15             # it's this far from where the click went: a miss


def press_join(spot, settle=1.5):
    """Click the green Play under "Join this game!". Where it really clicked,
    or None if the mouse never got there.

    The whole row slides 32px up or down when the "watching" counter shows up,
    which is right after you land in spectate. On a real recording it slid
    away under the mouse and the click hit nothing. So: go there, look again,
    follow it if it moved, then press.
    """
    for _ in range(3):
        move_to(int(round(spot[0])), int(round(spot[1])))
        time.sleep(JOIN_AIM_WAIT)
        now = find_join_button()
        if now is None or max(abs(now[0] - spot[0]), abs(now[1] - spot[1])) <= 6:
            break
        spot = now
    if not click(int(round(spot[0])), int(round(spot[1])), settle=settle,
                 move_settle=0.03):
        return None
    return spot


def find_reconnect():
    """Centre of the Reconnect / Retry button, or None. Reads the screen only.

    Roblox draws this dialog itself, so it never moves: on every real one
    measured - Disconnected with two different error texts, and Connection
    Failed - the button is 175x36 centred on (1052, 626) of 1920x1080, under a
    neutral grey panel. The first version accepted any light button on a dark
    screen, and fired on the weapon picker over a dark map (a 200x47 tab at
    650, 340). Clicking that, then still seeing it 6s later, restarts Roblox
    and throws away the session - so this pins the size, place and panel.

    On another screen the dialog is looked for at more than one size: Roblox
    may draw it in real pixels (it then looks smaller in the 1080-tall
    picture on a bigger screen) or grown with Windows scaling, not with the
    game picture. Sizes and places are measured from the screen's centre in
    1080p pixels times k, so k = 1 on 1920x1080 is exactly the old test.
    """
    try:
        raw = np.array(ImageGrab.grab())
    except Exception:
        return None
    s = raw.shape[0] / VIRT_H if raw.shape[0] else 1.0
    img = _virt(raw)[:, :, ::-1]
    if float(img.mean()) > DIALOG_DARK:
        return None                                       # the game is running

    ks = [1.0]
    for k in (1.0 / s, display_scaling() / 100.0 / s):
        if k > 0 and all(abs(k - o) > 0.04 for o in ks):
            ks.append(k)
    h, w = img.shape[:2]
    white = cv2.inRange(img, (DIALOG_LIGHT,) * 3, (255, 255, 255))
    nlab, _, stats, cent = cv2.connectedComponentsWithStats(white, 8)
    best = None
    for i, k in ((i, k) for i in range(1, nlab) for k in ks):
        x, y, bw, bh, area = stats[i]
        # 175x36 on 1920x1080
        if not (144 * k <= bw <= 211.2 * k and 28.08 * k <= bh <= 45.36 * k):
            continue
        if area < bw * bh * 0.55:           # a filled button, not an outline
            continue
        cx, cy = cent[i]
        # (1052, 626) on 1920x1080 is 92 right of and 86 below the centre -
        # with room for the left-hand button
        if not (-115.2 * k < cx - w / 2 < 230.4 * k
                and 21.6 * k < cy - h / 2 < 172.8 * k):
            continue
        # the dialog's grey panel just above the button: neutral, not tinted.
        # Real ones measured B/G/R within 4 of each other; the picker's
        # "panel" was 25/49/81.
        panel = img[max(0, y - int(round(80 * k))):max(0, y - int(round(40 * k))),
                    x:x + bw].reshape(-1, 3)
        if panel.size == 0:
            continue
        b, g, r = panel.mean(axis=0)
        if max(b, g, r) - min(b, g, r) > 15 or not 35 <= (b + g + r) / 3 <= 110:
            continue
        # Leave/Reconnect and Cancel/Retry both put the one we want on the
        # RIGHT, so take the rightmost if more than one qualifies
        if best is None or cx > best[0]:
            best = (float(cx), float(cy))
    return best


# ---- 1.3.2 what Roblox's message SAYS. The box above looks the same for a
# lost connection and for a kick or a ban, and the macro used to press
# Reconnect on all of them. Now it reads the message first, and only rejoins
# when Roblox's own error code (Enum.ConnectionError) says the connection or
# the server went away. Everything else - a kick, a ban, "idle", a code not
# listed here, a message it can't read - ends the run.
LOST_CODES = frozenset((
    260, 261, 262, 266, 272, 277, 279, 290,     # packets lost, timed out
    284, 285, 296, 297, 298, 303,               # client / network failure
    274, 275, 288, 289, 301, 302,               # the server shut down
    276,                                        # you joined on another device
    280,                                        # Roblox updated: a restart helps
    516, 517, 518, 522, 526, 529,               # couldn't join: ended, full...
    769, 771, 772, 775,                         # a teleport that didn't work
    1025, 1026, 1027, 1028, 1029, 1030))        # network transport
# "(Error Code: 277)" - in any language it's words, a colon and the number,
# in brackets (a reader may miss one of them). Three digits at least, in the
# ranges Roblox uses, so a score on a dark map is never taken for one
NOTICE_CODE = re.compile(r"\([^()\d]{2,40}[:\uff1a]\s*(\d{3,4})\b|"
                         r"[^\W\d_][^()\d]{1,40}[:\uff1a]\s*(\d{3,4})\s*\)")
NOTICE_RANGES = ((256, 399), (512, 699), (768, 799), (1024, 1099))
NOTICE_TITLES = ("disconnected", "connectionfailed", "connectionerror",
                 "joinerror", "teleportfailed", "kicked", "banned")
# these words end the run whatever the code says
KICK_WORDS = re.compile(
    r"\b(?:kick(?:ed)?|ban(?:s|ned)?|suspended|suspension|moderat\w*|"
    r"cheat\w*|anti-?cheat|exploit\w*|unexpected client|idle)\b", re.I)
KICK_CODES = frozenset((263, 267, 268, 273, 278, 281, 282, 286, 287, 291,
                        299, 300, 304, 305, 306, 309, 600))
NOTICE_EVERY = 5.0            # look for a kick message this often in a run


def judge_notice(lines):
    """What the text lines of Roblox's message mean: (kind, code, text), or
    None if they aren't one. kind: "lost" (rejoining is fine), "kick" (kicked
    or banned) or "unsure" (stop as well: it can't be told from a kick)."""
    lines = [" ".join(str(ln).split()) for ln in lines]
    lines = [ln for ln in lines if ln]
    text = " ".join(lines)
    codes = [int(m.group(1) or m.group(2)) for m in NOTICE_CODE.finditer(text)]
    codes = [c for c in codes if any(a <= c <= b for a, b in NOTICE_RANGES)]
    code = codes[-1] if codes else None         # the code is the last line
    titled = any(_letters(ln) in NOTICE_TITLES for ln in lines[:3])
    if code is None and not titled:
        return None
    if KICK_WORDS.search(text) or code in KICK_CODES:
        kind = "kick"
    elif code in LOST_CODES:
        kind = "lost"
    else:
        kind = "unsure"
    return kind, code, text


def read_notice(bgr=None):
    """judge_notice of Roblox's own message box in the middle of the screen,
    or None: no box, the game is running, or no text recognition. About 50 ms.
    Read from the real pixels: on a big screen Roblox may draw it small."""
    if ocr_engine() is None:
        return None
    if bgr is None:
        try:
            bgr = np.array(ImageGrab.grab())[:, :, ::-1]
        except Exception:
            return None
    h, w = bgr.shape[:2]
    if h < 200 or w < 200 or float(bgr[::4, ::4].mean()) > DIALOG_DARK:
        return None                             # not dimmed: the game is on
    s = h / VIRT_H
    # the box is 600x350 around the middle, more with Windows scaling
    k = max(1.0, s, display_scaling() / 100.0)
    x0, x1 = int(w / 2 - 310 * k), int(w / 2 + 310 * k)
    y0, y1 = int(h / 2 - 200 * k), int(h / 2 + 170 * k)
    crop = np.ascontiguousarray(bgr[max(0, y0):y1, max(0, x0):x1])
    for up in ((2, 3) if s >= 1.0 else (3, 4)):
        big = cv2.cvtColor(cv2.resize(crop, None, fx=up, fy=up,
                                      interpolation=cv2.INTER_CUBIC),
                           cv2.COLOR_BGR2GRAY)
        rows = {}
        for t, _x, _y, _w, _h, line in ocr_words(big):
            rows.setdefault(line, []).append(t)
        got = judge_notice([" ".join(r) for r in rows.values()])
        if got and got[1] is not None:
            return got
    return got


def save_event_shot(tag, pos=None):
    """Save the screen with `pos` circled, as events/<time>_<tag>.png.

    Returns the file name, or None. Never raises - a picture is not worth
    stopping the macro for.
    """
    try:
        os.makedirs(EVENT_DIR, exist_ok=True)
        img = grab_bgr().copy()
        if pos:
            p = (int(pos[0]), int(pos[1]))
            cv2.circle(img, p, 34, (0, 0, 255), 3)
            cv2.drawMarker(img, p, (0, 0, 255), cv2.MARKER_CROSS, 22, 2)
        name = time.strftime("%m%d_%H%M%S") + f"_{tag}.png"
        write_png(os.path.join(EVENT_DIR, name), img)
        trim_folder(EVENT_DIR, KEEP_EVENTS)
        return name
    except Exception:
        return None


def find_random(cal, tile, threshold, shot=None):
    """(score, (x, y) or None) for the Random tile's calibration point."""
    if shot is None:
        shot = grab_gray()
    res = cv2.matchTemplate(shot, tile, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    if score < threshold:
        return score, None
    ax, ay = cal["anchor_offset"]
    return score, (loc[0] + ax, loc[1] + ay)


def menu_look(pos):
    """A small grey picture of the picker's weapon grid, to tell if a click
    changed it. pos is the Random tile, the grid's top left. None if the
    screen can't be read."""
    try:
        shot = grab_gray()
        h, w = shot.shape
        x0, x1 = max(0, int(pos[0]) - 75), min(w, int(pos[0]) + 710)
        y0, y1 = max(0, int(pos[1]) - 75), min(h, int(pos[1]) + 390)
        if x1 - x0 < 40 or y1 - y0 < 40:
            return None
        return cv2.resize(shot[y0:y1, x0:x1], None, fx=0.25, fy=0.25,
                          interpolation=cv2.INTER_AREA)
    except Exception:
        return None


def menu_changed(a, b):
    """How much of the grid is different between two menu_look pictures, 0-1."""
    if a is None or b is None or a.shape != b.shape:
        return 0.0
    return float((cv2.absdiff(a, b) > 20).mean())


# 1.3.3: was it really the Grenade Launcher? The moment a weapon is clicked, its
# picture shows up in the loadout slot above the grid - in the same frame the
# next tab does, at 0.8 of its size on the tile (2 recorded picks, 2026-12-28 and
# -29). So the slot is compared with the tiles that were on screen before the
# click. Only the weapon's own pixels count: the tile behind it is yellow, purple
# or grey, the slot is dark. No words, so any skin and any language works.
# Share of pixels with the same colour, on real pictures: the weapon that was
# picked 0.76-0.97, any other one 0.31 at most.
PICK_SAME = 0.60          # from here on it's the same weapon
PICK_OTHER = 0.40         # below this it isn't
PICK_SLOT = 36            # half the part of the slot that is compared
PICK_TILE = (85, 78, 45)  # the part of a tile: left/right, up, down (no name)
PICK_SCALES = (0.78, 0.80, 0.82, 0.76, 0.84, 0.74, 0.86, 0.72, 0.88)


def _cut(img, x, y, left, up, right, down):
    """A piece of img around (x, y), or None when it isn't all on the screen."""
    x0, y0, x1, y1 = (int(round(v)) for v in
                      (x - left, y - up, x + right, y + down))
    if x0 < 0 or y0 < 0 or x1 > img.shape[1] or y1 > img.shape[0]:
        return None
    return img[y0:y1, x0:x1]


def _same_weapon(slot, mask, img, x, y, g):
    """How much of the weapon in the slot is on the tile at (x, y), 0-1."""
    side, up, down = PICK_TILE
    tile = _cut(img, x, y, side * g, up * g, side * g, down * g)
    if tile is None:
        return 0.0
    want, m3 = slot.astype(np.float32), cv2.merge([mask] * 3).astype(np.float32)
    best = 0.0
    for k in PICK_SCALES:
        t = cv2.resize(tile, None, fx=k / g, fy=k / g,
                       interpolation=cv2.INTER_AREA)
        if t.shape[0] < slot.shape[0] or t.shape[1] < slot.shape[1]:
            continue
        at = cv2.minMaxLoc(cv2.matchTemplate(
            t.astype(np.float32), want, cv2.TM_SQDIFF, mask=m3))[2]
        piece = t[at[1]:at[1] + slot.shape[0], at[0]:at[0] + slot.shape[1]]
        off = cv2.absdiff(piece, slot).max(axis=2)
        best = max(best, float((off[mask > 0] < 40).mean()))
    return best


def picked_weapon(before, after, pos, spot, tab_offset, g=None):
    """What a click on the launcher's tile at `spot` picked: ("launcher" |
    "other" | None, how much alike). before/after: the picker (BGR) right
    before the click and once the next tab shows. None: can't tell. "other"
    only when the slot clearly shows another weapon of that grid, never just
    because the launcher wasn't recognised."""
    if before is None or after is None or before.shape != after.shape:
        return None, 0.0
    g = max(1.0, ui_growth()) if g is None else g
    # still the picker? Random looks the same on every tab
    a, b = (_cut(im, pos[0], pos[1], *[50 * g] * 4) for im in (before, after))
    if a is None or cv2.absdiff(a, b).mean() > 25:
        return None, 0.0
    guess = (pos[0] + tab_offset[0], pos[1] + tab_offset[1])
    at = find_slot_box(cv2.cvtColor(before, cv2.COLOR_BGR2GRAY), guess,
                       g) or guess
    a, b = (_cut(im, at[0], at[1], *[PICK_SLOT * g] * 4)
            for im in (before, after))
    if a is None:
        return None, 0.0
    size = (2 * PICK_SLOT, 2 * PICK_SLOT)
    a, b = (cv2.resize(im, size, interpolation=cv2.INTER_AREA) for im in (a, b))
    # the weapon: whatever wasn't in the empty slot before the click
    mask = (cv2.absdiff(a, b).max(axis=2) > 40).astype(np.uint8)
    mask = cv2.erode(mask, np.ones((2, 2), np.uint8))
    if mask.mean() < 0.10 or b[mask > 0].std() < 12:
        return None, 0.0
    like = _same_weapon(b, mask, before, spot[0], spot[1], g)
    if like >= PICK_SAME:
        return "launcher", like
    if like >= PICK_OTHER:
        return None, like
    pitch = AUTO_PITCH * g
    for n in range(1, 20):
        x, y = pos[0] + (n % 5) * pitch, pos[1] + (n // 5) * pitch
        if max(abs(x - spot[0]), abs(y - spot[1])) < pitch / 2:
            continue
        if _same_weapon(b, mask, before, x, y, g) >= PICK_SAME:
            return "other", like
    return None, like


# ------------------------------------------------------------------ app ---
# ------------------------------------------------------------ 1.0.3 look ---
# Quiet Premium: one type family, a strict size scale, and depth from layered
# panels plus 1px hairlines - Tk has no blur or shadow, so that is all there is.
INSET, HAIRLINE, SHEEN = "#0a1019", "#172538", "#28405c"
ACCENT_DIM, GREEN_DIM = "#0f2a3d", "#0f2a1d"
AMBER_DIM, RED_DIM = "#2b230f", "#2a1418"
KEYCAP_LINE = "#2c4058"
# 1.1 sidebar: the selected page's row, and a row under the mouse
NAV_ACTIVE, NAV_HOVER = "#142432", "#101b28"


def blend(c1, c2, t):
    """Mix two #rrggbb colours: t=0 is c1, t=1 is c2. Tk has no alpha."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def span(secs):
    """'2h 14m' for a duration, '14m' under an hour, '40s' under a minute."""
    s = int(max(0, secs))
    if s >= 3600:
        return f"{s // 3600}h {s % 3600 // 60:02d}m"
    if s >= 60:
        return f"{s // 60}m"
    return f"{s}s"


def _amount(x):
    """1.4 under ten, then whole numbers with commas."""
    return f"{x:.1f}" if x < 10 else f"{round(x):,}"


def fun_facts(total, loadouts, rejoins, runs):
    """The Misc page's silly numbers, from the lifetime stats."""
    if total < 60:
        return ["Nothing AFK'd yet. Press Start, then go touch grass."]
    facts = [
        f"{span(total)} of AFK so far. That's {_amount(total / 5400)} "
        f"Shrek movies back to back.",
        f"That's {_amount(total / 28800)} full nights of sleep, spent "
        f"jumping in Rivals.",
        f"About {round(total / 0.4):,} jumps. Your space bar didn't feel "
        f"a thing.",
    ]
    if loadouts:
        facts.append(f"{loadouts:,} Grenade Launchers picked. The launcher "
                     f"is tired.")
    if rejoins:
        facts.append(f"{rejoins:,} trips back into Free For All. The lobby "
                     f"knows you by now.")
    if runs:
        facts.append(f"{runs:,} runs started. Glass so hard.")
    return facts


def draw_gem(canvas, x, y, size, dim=False):
    """The faceted gem from the icon, in four polygons (a 20x20 design)."""
    k = size / 20.0
    faces = (((4, 3, 16, 3, 20, 8, 10, 19, 0, 8), "#1f7fbf"),
             ((4, 3, 16, 3, 13, 8, 7, 8), "#a5e4ff"),
             ((0, 8, 7, 8, 10, 19), "#5ecbff"),
             ((13, 8, 20, 8, 10, 19), "#2b93d1"))
    for pts, colour in faces:
        colour = tint(colour)
        if dim:
            colour = blend(colour, PANEL, 0.55)
        canvas.create_polygon([x + p * k if i % 2 == 0 else y + p * k
                               for i, p in enumerate(pts)],
                              fill=colour, outline="")


# 1.1 Stats chart: soft round capsules, lighter at the top. Tk's canvas has no
# anti-aliasing, so the bars are drawn by PIL at 4x and scaled down.
DAY_TRACK, DAY_ZERO = "#172333", "#2b3d55"
DAY_BAR = ("#74cdf7", "#2a7fbd")             # top, bottom
DAY_TODAY = ("#c9f1ff", ACCENT)
# the header's running shimmer: a soft band sliding along the hairline
SHIMMER_RUN = ("#203a51", ACCENT)
SHIMMER_AMBER = ("#3a3016", AMBER)
SHIMMER_RECTS = 17


# ---- 1.3 themes (Misc page). Every colour above is a shade of the ice blue,
# so a theme turns them all to another hue at once. Lightness is kept, so the
# contrast is too. GREEN, RED and AMBER never change: they mean something.
# A theme is applied once at start-up, before any widget exists - widgets
# keep the colours they were made with, so a change waits for a restart.
THEMED = ("ACCENT", "ACCENT_SOFT", "ACCENT_DEEP", "INK", "BG", "PANEL",
          "CARD", "CARD_HI", "LINE", "TEXT", "SUBTLE", "MUTED", "VIOLET",
          "VIOLET_SOFT", "INSET", "HAIRLINE", "SHEEN", "ACCENT_DIM",
          "KEYCAP_LINE", "NAV_ACTIVE", "NAV_HOVER", "DAY_TRACK", "DAY_ZERO",
          "DAY_BAR", "DAY_TODAY", "SHIMMER_RUN")
_BASE_COLOURS = {_n: globals()[_n] for _n in THEMED}
BASE_HUE = 199              # ACCENT's hue: themes are measured from it
# name: (hue in degrees - None keeps the blue -, saturation multiplier)
THEMES = {
    "Glass": (None, 1.0),
    "Ruby": (350, 1.0),
    "Toxic": (95, 1.0),
    "Gold": (45, 1.0),
    "Bubblegum": (322, 1.0),
    "Amethyst": (268, 1.0),
    "Ghost": (None, 0.0),
}
DEFAULT_THEME = "Glass"
_theme = THEMES[DEFAULT_THEME]


def tint(colour, theme=None):
    """#rrggbb `colour` (a Glass colour) in `theme`, or the current one."""
    hue, sat = _theme if theme is None else theme
    if hue is None and sat == 1.0:
        return colour
    r, g, b = (int(colour[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    if hue is not None:
        h = (h + (hue - BASE_HUE) / 360.0) % 1.0
    r, g, b = colorsys.hls_to_rgb(h, lum, min(1.0, s * sat))
    return "#%02x%02x%02x" % tuple(round(x * 255) for x in (r, g, b))


def apply_theme(name):
    """Recolour every THEMED colour for theme `name` (unknown: Glass), always
    from the Glass originals, so it can be called any number of times.
    Returns the name it used."""
    global _theme
    if name not in THEMES:
        name = DEFAULT_THEME
    _theme = THEMES[name]
    g = globals()
    for n, base in _BASE_COLOURS.items():
        g[n] = (tuple(tint(c) for c in base) if isinstance(base, tuple)
                else tint(base))
    return name


# Fonts the Misc page offers (only the ones this PC has are shown). "" is
# the normal Segoe UI.
FONT_CHOICES = ("Comic Sans MS", "Bahnschrift", "Consolas", "Trebuchet MS",
                "Georgia", "Segoe Print", "Courier New", "Arial")


def render_day_bars(w, h, bars, bg=None, ss=4, glow_px=6):
    """The 14 day bars as one smooth picture, w x h real pixels.

    Each bar is a dict: x0, x1 (its column), top and base (the full-height
    track), y (the bar's top), cols (top, bottom gradient colours, or None for
    a day with no play: a small dot) and glow (a colour, or None).
    """
    bg = bg or CARD
    W, H = max(1, w * ss), max(1, h * ss)
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    for b in bars:                         # faint full-height tracks
        x0, x1 = b["x0"] * ss, b["x1"] * ss
        d.rounded_rectangle((x0, b["top"] * ss, x1, b["base"] * ss),
                            radius=(x1 - x0) / 2, fill=DAY_TRACK)
    for b in bars:                         # a soft glow behind one bar
        if not b.get("glow") or b.get("cols") is None:
            continue
        g = glow_px * ss
        x0, x1, y0, y1 = (b["x0"] * ss, b["x1"] * ss, b["y"] * ss,
                          b["base"] * ss)
        box = (int(max(0, x0 - 3 * g)), int(max(0, y0 - 3 * g)),
               int(min(W, x1 + 3 * g)), int(min(H, y1 + 3 * g)))
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        m = Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
        ImageDraw.Draw(m).rounded_rectangle(
            (x0 - box[0], y0 - box[1], x1 - box[0], y1 - box[1]),
            radius=(x1 - x0) / 2, fill=110)
        img.paste(b["glow"], box, m.filter(ImageFilter.GaussianBlur(g)))
    for b in bars:
        x0, x1 = round(b["x0"] * ss), round(b["x1"] * ss)
        bw = max(2, x1 - x0)
        if b.get("cols") is None:          # no play that day: a small dot
            r = bw * 0.24
            cx, cy = (x0 + x1) / 2, b["base"] * ss - bw / 2
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=DAY_ZERO)
            continue
        y0, y1 = round(b["y"] * ss), round(b["base"] * ss)
        bh = max(bw, y1 - y0)
        y0 = y1 - bh
        top, bottom = b["cols"]
        grad = Image.linear_gradient("L").resize((bw, bh))
        fill = Image.composite(Image.new("RGB", (bw, bh), bottom),
                               Image.new("RGB", (bw, bh), top), grad)
        mask = Image.new("L", (bw, bh), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, bw - 1, bh - 1),
                                               radius=bw / 2, fill=255)
        img.paste(fill, (x0, y0), mask)
    return img.resize((max(1, w), max(1, h)), Image.LANCZOS)


def round_box(w, h, fill, border, bg=None, radius=8, ss=4):
    """A small anti-aliased rounded box (the chart's tooltip). bg=None: the
    corners are see-through."""
    img = (Image.new("RGB", (w * ss, h * ss), bg) if bg else
           Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0)))
    ImageDraw.Draw(img).rounded_rectangle(
        (0, 0, w * ss - 1, h * ss - 1), radius=radius * ss, fill=fill,
        outline=border, width=ss)
    return img.resize((w, h), Image.LANCZOS)


# ------------------------------------------------------------- updates ---
# One read-only request to GitHub's public API: "what is the newest release?".
# It sends nothing about the user beyond what any web request carries, and it
# can be switched off in Settings. Everything else in the app stays offline.
REPO = "Ariliux/GlassMacro"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
ISSUES_NEW_URL = f"https://github.com/{REPO}/issues/new"
DISCORD_URL = "https://discord.gg/BPVF43sKrW"   # 1.3.2: the GlassMacro server
# By the repo's permanent number, not its name: if the account were ever
# renamed or deleted, someone could register "Ariliux" again and publish a
# fake GlassMacro - the number can never be re-registered.
REPO_ID = 1398827524
LATEST_API = f"https://api.github.com/repositories/{REPO_ID}/releases/latest"
# one release by its tag (the notes of the version just installed)
TAG_API = f"https://api.github.com/repositories/{REPO_ID}/releases/tags/v{{}}"
UPDATE_EVERY = 12 * 3600       # runs last for days, so check again now and then
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")


def version_tuple(v):
    """'v1.0.3' -> (1, 0, 3); anything without a number -> ().

    Only the first three numbers count, so a tag like 'v1.0.4-x64' can't look
    newer than 1.0.4 itself."""
    return tuple(int(n) for n in re.findall(r"\d+", str(v))[:3])


ASSET_PREFIX = f"https://github.com/{REPO}/releases/download/"
UPDATE_DIR = os.path.join(DATA_DIR, "update")


def _http(req, timeout):
    """The one place a request leaves the app. urlopen is looked up on every
    call, so a test that fakes urllib.request.urlopen still catches it."""
    import urllib.request
    return urllib.request.urlopen(req, timeout=timeout)


def release_info(timeout=6.0, tag=None):
    """The newest published release (or the one tagged v<tag>), or None.
    A dict with: version, page (release page), zip (download url or None),
    sha256, exe (url of the release's GlassMacro.exe or None), exe_sha256,
    notes (the release notes as written on GitHub, Markdown, or "").

    From 1.3.3 a release has only the zip (a small exe and its folder), which
    every version since 1.1 can install. 1.2.2 to 1.3.2 took a lone exe
    first when there was one.

    Never raises - no network, a GitHub outage or a rate limit all just mean
    "no news", and the app carries on exactly as before.
    """
    import urllib.request
    api = TAG_API.format(tag) if tag else LATEST_API
    req = urllib.request.Request(api, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{APP_NAME}/{APP_VER}"})
    try:
        with _http(req, timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "")
        if data.get("draft") or data.get("prerelease") or not version_tuple(tag):
            return None
        url = str(data.get("html_url") or "")
        if not url.startswith(f"https://github.com/{REPO}/"):
            url = RELEASES_URL           # only ever open our own release page
        info = {"version": tag.lstrip("vV"), "page": url, "zip": None,
                "sha256": None, "exe": None, "exe_sha256": None,
                "notes": str(data.get("body") or "")[:NOTES_READ_MAX]}
        # the app (exe or zip), but only from THIS repo's releases and only
        # with the fingerprint GitHub publishes for it - no fingerprint, no
        # auto-update
        for asset in data.get("assets") or []:
            name = str(asset.get("name") or "")
            link = str(asset.get("browser_download_url") or "")
            digest = str(asset.get("digest") or "")
            if not (link.startswith(ASSET_PREFIX)
                    and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest)):
                continue
            if (info["zip"] is None
                    and re.fullmatch(r"GlassMacro-v[\d.]+\.zip", name)):
                info["zip"], info["sha256"] = link, digest[7:].lower()
            elif info["exe"] is None and name == "GlassMacro.exe":
                info["exe"], info["exe_sha256"] = link, digest[7:].lower()
        return info
    except Exception:
        return None


NOTES_READ_MAX = 8000      # characters of a release's notes kept at all
WHATS_NEW_WAIT = 60.0      # what's new waits this long for another pop-up
NOTES_IN_POPUP_FROM = (1, 3, 1)   # the first version whose update pop-up
#                                   shows the notes
NOTES_MAX_LINES = 18       # ...and shown in a pop-up, so it fits a screen
NOTES_MAX_CHARS = 1400


def notes_text(body, max_lines=NOTES_MAX_LINES, max_chars=NOTES_MAX_CHARS):
    """A release's GitHub notes (Markdown) as plain text for a Windows
    pop-up: "### Fixes" becomes "FIXES", "- " bullets "•", and bold, code
    and links lose their marks. It stops at "Which file to download" and the
    "Found a bug?" line, and skips the "Download ... below" line - the pop-up
    is the download. Cut to max_lines / max_chars at a whole line, ending in
    "…". "" when there is nothing to show."""
    if not body:
        return ""
    out, heads = [], set()                       # heads: lines that were "### X"
    for raw in str(body).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        low = line.lower()
        if (low.startswith("#") and "which file" in low) or \
                low.startswith("found a bug"):
            break
        if low.startswith("download "):
            continue
        head = re.match(r"#{1,6}\s+(.*)", line)
        if head:
            line = head.group(1).replace("**", "").upper()   # no bold here
            if out and out[-1]:
                out.append("")
            heads.add(len(out))
        bullet = re.match(r"[-*+]\s+(.*)", line)
        if bullet:
            line = "\u2022 " + bullet.group(1)
        line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)       # pictures
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)   # links
        line = re.sub(r"<[^>]*>", "", line)                     # html
        line = line.replace("**", "").replace("__", "").replace("`", "")
        # Windows draws <a ...> in a pop-up as a link: none from outside
        line = line.replace("<", "\u2039").strip()
        if not line:
            if out and out[-1]:
                out.append("")
            continue
        out.append(line)
    shown, total, cut = [], 0, False
    for line in out:
        if len(shown) >= max_lines or total + len(line) > max_chars:
            cut = True
            break
        shown.append(line)
        total += len(line) + 1
    # never end on a blank line, nor on a heading whose lines were cut off
    while shown and (not shown[-1] or (cut and len(shown) - 1 in heads)):
        shown.pop()
    if cut and shown:
        shown.append("\u2026")
    return "\n".join(shown)


def update_sources(info):
    """What an update can install from: [(kind, url, sha256)]. The release's
    GlassMacro.exe - from 1.3.3 a release has nothing else. Empty when it has
    no exe with its fingerprint: then the release page does it by hand."""
    if (info or {}).get("exe") and info.get("exe_sha256"):
        return [("exe", info["exe"], info["exe_sha256"])]
    return []


def latest_release(timeout=6.0):
    """(version, page url) of the newest published release, or None."""
    info = release_info(timeout)
    return (info["version"], info["page"]) if info else None


def download_update(url, sha256, dest, progress=None, timeout=30):
    """Download url to dest, fingerprinting it on the way. True only if the
    SHA-256 matches - anything else leaves no file behind."""
    import hashlib
    import urllib.request
    tmp = dest + ".part"
    h = hashlib.sha256()
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": f"{APP_NAME}/{APP_VER}"})
        with _http(req, timeout) as r, \
                open(tmp, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if h.hexdigest() != str(sha256).lower():
            raise ValueError("fingerprint mismatch")
        os.replace(tmp, dest)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def stage_update(zip_path, stage_dir):
    """Unpack the new version into stage_dir. Path of its GlassMacro.exe, or
    None if the zip is not a GlassMacro folder build."""
    import zipfile
    shutil.rmtree(stage_dir, ignore_errors=True)
    os.makedirs(stage_dir, exist_ok=True)
    root = os.path.realpath(stage_dir)
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():           # nothing may land outside
            dest = os.path.realpath(os.path.join(root, name))
            if not dest.startswith(root + os.sep):
                return None
        z.extractall(root)
    for folder in (os.path.join(root, "GlassMacro"), root):
        exe = os.path.join(folder, "GlassMacro.exe")
        if os.path.isfile(exe) and any(
                os.path.isdir(os.path.join(folder, d))
                for d in (FILES_DIR, "_internal")):
            # every file and its size, so the swap can refuse to install a
            # staging copy that lost files after unpacking
            sizes = {}
            for base, _dirs, files in os.walk(folder):
                for f in files:
                    full = os.path.join(base, f)
                    sizes[os.path.relpath(full, folder)] = os.path.getsize(full)
            with open(os.path.join(root, "manifest.json"), "w",
                      encoding="utf-8") as fh:
                json.dump(sizes, fh)
            return exe
    return None


def stage_exe_update(exe_path, stage_dir):
    """Lay a downloaded GlassMacro.exe out exactly the way an unpacked
    one-file update zip looks - GlassMacro\\GlassMacro.exe, the ONEFILE_MARK
    in _internal and manifest.json next to it - so the hand-over and the swap
    are the very same, well-tested path. Path of the staged exe, or None if
    the file is not a Windows program at all.

    COPIES rather than moves: a download antivirus is still holding then
    fails with OSError, which stage_update_patiently waits out."""
    with open(exe_path, "rb") as fh:
        if fh.read(2) != b"MZ":
            return None
    shutil.rmtree(stage_dir, ignore_errors=True)
    folder = os.path.join(stage_dir, "GlassMacro")
    os.makedirs(os.path.join(folder, "_internal"), exist_ok=True)
    exe = os.path.join(folder, "GlassMacro.exe")
    shutil.copy2(exe_path, exe)
    with open(os.path.join(folder, "_internal", ONEFILE_MARK), "w",
              encoding="utf-8") as fh:
        fh.write("GlassMacro is one exe from 1.2.0 on.\n")
    with open(os.path.join(stage_dir, "manifest.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"GlassMacro.exe": os.path.getsize(exe)}, fh)
    return exe


def stage_update_patiently(zip_path, stage_dir, tries=6, wait=3.0,
                           on_wait=None, sleep=time.sleep, stage=None):
    """stage_update (or `stage`: stage_exe_update for an exe download), with
    patience for antivirus. A fresh download can be
    locked for a few seconds while Windows Defender checks it: on 2026-11-06
    an update failed with "[Errno 22] Invalid argument" on the zip 3 s after
    it arrived, and the very same update worked minutes later. So a locked
    zip gets more tries; a zip that is GONE (quarantined) is not waited for."""
    stage = stage or stage_update
    for attempt in range(1, tries + 1):
        try:
            return stage(zip_path, stage_dir)
        except OSError:
            if attempt == tries or not os.path.exists(zip_path):
                raise
            if on_wait:
                on_wait(attempt)
            sleep(wait)


def _wait_for_exit(pid, seconds=30):
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x00100000, False, int(pid))   # SYNCHRONIZE
    if handle:
        k32.WaitForSingleObject(handle, int(seconds * 1000))
        k32.CloseHandle(handle)


def restart_command(pid):
    """What opens GlassMacro again once process `pid` has closed."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--after", str(pid)]
    exe = sys.executable
    quiet = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(quiet):                   # no console window
        exe = quiet
    return [exe, os.path.abspath(__file__), "--after", str(pid)]


# GlassMacro.exe opens the app again when it closes with this (GlassMacro.iss)
REOPEN_CODE = 77
_reopen = False


def restart_self(pid, popen=None):
    """Start the new copy (it waits for this one to close). The Misc page's
    Restart now - a theme or font only takes at start-up."""
    if unpacked_copy():
        # GlassMacro.exe is waiting for this copy to close, and only one can be
        # open at a time: ask it to open the app again
        globals()["_reopen"] = True
        return
    cmd = restart_command(pid)
    env = dict(os.environ)
    # a one-file build that starts itself again would otherwise share THIS
    # copy's unpacked files - which are deleted the moment this copy closes
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    here = os.path.dirname(os.path.abspath(
        cmd[0] if getattr(sys, "frozen", False) else cmd[1]))
    (popen or subprocess.Popen)(cmd, cwd=here, env=env, close_fds=True,
                                creationflags=0x00000008 | 0x00000200)


# From 1.3.3 the app is built as a small exe with its parts in this folder next
# to it, all as plain files. (Python packed inside one exe, as 1.2.0 to 1.3.2
# were, is what antivirus apps like least.) People never see it: GlassMacro.exe
# unpacks it the first time and runs it - see own_exe().
FILES_DIR = "GlassMacro files"
# 1.2.0 to 1.3.2 were ONE exe. Their update zip had an _internal holding just
# this note: the swap puts in only the exe and retires an old _internal.
ONEFILE_MARK = "onefile.txt"
# Every folder build of GlassMacro has its icon in that folder. An exe kept in
# Downloads can sit next to ANOTHER app's _internal, so only one with this in
# it is retired.
OWN_MARK = "glassmacro.ico"


def is_onefile_build(src_dir):
    """Is the unpacked update in src_dir a one-file GlassMacro (the exe
    alone; its _internal only holds ONEFILE_MARK for older versions)?"""
    return os.path.isfile(os.path.join(src_dir, "_internal", ONEFILE_MARK))


def parts_folder(src_dir):
    """The folder the build in src_dir keeps its parts in: FILES_DIR from
    1.3.3, "_internal" before 1.2.0, None when it is one exe."""
    if os.path.isdir(os.path.join(src_dir, FILES_DIR)):
        return FILES_DIR
    return None if is_onefile_build(src_dir) else "_internal"


def swap_in_update(src_dir, dst_dir, manifest=None, tries=60):
    """Put the new GlassMacro.exe and its folder of parts from src_dir into
    dst_dir. The folder of the version before is retired with it: FILES_DIR,
    or an _internal that is GlassMacro's own (OWN_MARK). Another app's
    _internal is left alone.

    The slow part - copying 140 MB - goes into "<folder>.new" and
    GlassMacro.exe.new NEXT TO the install, which stays complete and
    runnable the whole time. Only once the old exe is free do a few quick
    renames switch over, and if any of them fails they are undone. A first
    version moved the old files aside before copying, and anything that
    went wrong mid-copy (someone reopening GlassMacro, antivirus holding a
    file) could leave an install that no longer started.

    True when switched; False when nothing changed. Nothing else in dst_dir
    is ever touched.
    """
    parts = parts_folder(src_dir)
    exe = os.path.join(dst_dir, "GlassMacro.exe")
    new_exe = exe + ".new"
    new_dir = os.path.join(dst_dir, parts + ".new") if parts else None
    retire = []                            # the old version's folders
    for name in (FILES_DIR, "_internal"):
        folder = os.path.join(dst_dir, name)
        own = os.path.isfile(os.path.join(folder, OWN_MARK))
        if name == FILES_DIR and parts == name and os.path.isdir(folder) \
                and not own and os.listdir(folder):
            raise RuntimeError(f'another folder called "{name}" is in the way')
        if own or name == parts:
            for leftover in (folder + ".new", folder + ".old"):
                shutil.rmtree(leftover, ignore_errors=True)
            if os.path.isdir(folder):
                retire.append(folder)

    def drop_new():
        if new_dir:
            shutil.rmtree(new_dir, ignore_errors=True)
        try:
            os.remove(new_exe)
        except OSError:
            pass

    # 1. copy, and check the copy against the list made at unpacking
    try:
        if parts:
            shutil.copytree(os.path.join(src_dir, parts), new_dir)
        shutil.copy2(os.path.join(src_dir, "GlassMacro.exe"), new_exe)
        for rel, size in (manifest or {}).items():
            # only the app is installed; extras that ride along in the
            # download (README.txt, LICENSE.txt) aren't part of the check
            if rel == "GlassMacro.exe":
                here = new_exe
            elif parts and rel.startswith(parts + os.sep):
                here = os.path.join(new_dir, rel[len(parts) + 1:])
            else:
                continue
            if not os.path.isfile(here) or os.path.getsize(here) != size:
                raise RuntimeError(f"the new files are incomplete ({rel})")
    except Exception:
        drop_new()
        raise
    # 2. wait until the old exe is free (a onefile launcher lingers a moment)
    for _ in range(tries):
        try:
            if os.path.exists(exe):
                with open(exe, "r+b"):
                    pass
            break
        except OSError:
            time.sleep(0.5)
    else:
        drop_new()
        return False
    # 3. switch with renames; undo them if any fails
    moved = []

    def move(old, new):
        os.rename(old, new)
        moved.append((old, new))

    def put_back():
        for old, new in reversed(moved):
            os.rename(new, old)

    try:
        for folder in retire:
            move(folder, folder + ".old")    # fails if anything runs from it
    except OSError:
        put_back()
        drop_new()
        return False
    try:
        if parts:
            move(new_dir, os.path.join(dst_dir, parts))
        os.replace(new_exe, exe)
    except Exception:
        put_back()
        drop_new()
        raise
    for folder in retire:
        shutil.rmtree(folder + ".old", ignore_errors=True)
    return True


def finish_update(dst_dir, old_pid, old_version):
    """Runs in the NEW version, started from the staging folder with
    --finish-update: wait for the old app to close, swap the files, start
    the updated app. No window of its own."""
    def note(line):
        try:
            with io.open(LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  " + line
                         + chr(10))
        except Exception:
            pass
    _wait_for_exit(old_pid)
    src_dir = os.path.dirname(os.path.abspath(sys.executable))
    manifest = None
    for folder in (os.path.dirname(src_dir), src_dir):
        try:
            with open(os.path.join(folder, "manifest.json"),
                      encoding="utf-8") as fh:
                manifest = json.load(fh)
            break
        except (OSError, ValueError):
            pass
    if manifest is None:
        note("update failed: the list of new files is missing")
        ok = False
    else:
        try:
            ok = swap_in_update(src_dir, dst_dir, manifest)
            if not ok:
                note("update skipped: GlassMacro was still open - nothing "
                     "changed")
        except Exception as exc:
            note(f"update failed while copying: {exc} - nothing changed")
            ok = False
    if ok:
        try:
            os.makedirs(UPDATE_DIR, exist_ok=True)
            with open(os.path.join(UPDATE_DIR, "updated.txt"), "w",
                      encoding="utf-8") as fh:
                fh.write(old_version)
        except Exception:
            pass
        note(f"update installed: {old_version} -> {APP_VER}")
    exe = os.path.join(dst_dir, "GlassMacro.exe")
    # this process stands in the staging folder, and the app started below
    # would inherit that as ITS working folder - which Windows then won't
    # let anyone delete, so update\new\GlassMacro was left behind empty
    try:
        os.chdir(dst_dir)
    except OSError:
        pass
    if not ok:
        # if the old copy is open again (someone double-clicked it), leave it
        # be rather than starting a second one
        try:
            with open(exe, "r+b"):
                pass
        except OSError:
            return
    try:
        os.startfile(exe)
    except Exception as exc:
        note(f"could not reopen GlassMacro: {exc}")


# ---- hotkeys. F1-F24 only: letters, numbers and Space are pressed in Rivals
# all the time (and typed in chat), and two F keys are Roblox's own.
DEFAULT_KEYS = {"start": "F1", "stop": "F2", "setup": "F8"}
KEY_TITLES = {"start": "Start", "stop": "Stop", "setup": "Save a spot"}
BLOCKED_KEYS = {"F9": "F9 opens Roblox's developer console",
                "F11": "F11 is Roblox's fullscreen key - the macro presses it"}


def clean_key(name):
    """'f5' or 'F5' -> 'F5'. None for anything that isn't F1-F24."""
    m = re.fullmatch(r"[fF](\d{1,2})", str(name or "").strip())
    if not m or not 1 <= int(m.group(1)) <= 24:
        return None
    return f"F{int(m.group(1))}"


def load_keys(saved):
    """The three hotkeys from settings.json. Anything missing, not allowed or
    clashing falls back to F1 / F2 / F8, so a hand-edited file can't leave the
    macro without a working Stop key."""
    keys = dict(DEFAULT_KEYS)
    if isinstance(saved, dict):
        for k in keys:
            v = clean_key(saved.get(k))
            if v and v not in BLOCKED_KEYS:
                keys[k] = v
    if len(set(keys.values())) < len(keys):
        keys = dict(DEFAULT_KEYS)
    return keys


def load_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data):
    """Write settings.json in one piece: a half-written file can't happen."""
    try:
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    except Exception:
        pass


# ------------------------------------------------------ Discord alerts ---
# Opt-in only: nothing is sent until the user turns alerts on AND pastes their
# own webhook link. A webhook link works like a password for one channel, so
# it is never logged and is masked anywhere it is shown. Only a real Start can
# send anything (see GlassMacro._hook), and GLASSMACRO_NO_SEND blocks every
# post outright - the tests and the screenshot tool always set it.
HOOK_RE = (r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/"
           r"(?:v\d{1,2}/)?webhooks/(\d{17,20})/([A-Za-z0-9_-]{60,100})/?")
HOOK_UA = f"{APP_NAME}/{APP_VER} (+https://github.com/{REPO})"
HOOK_TIMEOUT = 10
HOOK_BATCH_WAIT = 2.0          # gather events this long into one message
HOOK_MAX_EMBEDS = 10           # Discord's limits for one message
HOOK_MAX_CHARS = 6000
HOOK_GAP = 2.5                 # at most one post this often
HOOK_BACKOFF = (2, 5, 15, 30, 60)
HOOK_429_WAITS = 3
HOOK_ACCENT, HOOK_GREEN, HOOK_AMBER, HOOK_RED, HOOK_MUTED = (
    0x5ECBFF, 0x4ADE80, 0xFBBF24, 0xF87171, 0x56687E)
HOOK_COLOURS = {"start": HOOK_ACCENT, "hourly": HOOK_GREEN,
                "updated": HOOK_GREEN, "reopen": HOOK_AMBER,
                "restart": HOOK_AMBER, "reconnect": HOOK_AMBER,
                "frozen": HOOK_AMBER, "froze_gave_up": HOOK_RED,
                "paused10": HOOK_AMBER, "error": HOOK_RED,
                "gave_up": HOOK_RED, "no_join": HOOK_RED}
# when the queue is full the least important go first
PRI_PERIODIC, PRI_MILESTONE, PRI_NORMAL = 0, 1, 2


def webhook_defaults():
    return {"enabled": False, "url": "", "user_id": "",
            "events": {"start_stop": True, "hourly": True, "error": True,
                       "stuck": True, "paused": True, "recover": False,
                       "updated": False},
            "mention": {"error": True, "stuck": True, "paused": True}}


def _hook_parts(url):
    m = re.fullmatch(HOOK_RE, str(url or "").strip())
    return m.groups() if m else None


def normalize_hook(url):
    """The canonical https://discord.com/api/webhooks/<id>/<token>, or None
    for anything that is not a Discord webhook link."""
    parts = _hook_parts(url)
    if not parts:
        return None
    return f"https://discord.com/api/webhooks/{parts[0]}/{parts[1]}"


def mask_hook(url):
    """'discord.com/…/webhooks/1234…5678/••••' - safe to show; '' if invalid."""
    parts = _hook_parts(url)
    if not parts:
        return ""
    wid = parts[0]
    return f"discord.com/…/webhooks/{wid[:4]}…{wid[-4:]}/••••"


def scrub(text, url=None):
    """Text that is safe to send: no webhook token, no paths, no PC or user
    name, at most 300 characters."""
    s = str(text or "")
    parts = _hook_parts(url)
    if parts:
        s = s.replace(parts[1], "••••")
    s = re.sub(r"https?://\S*webhooks/\S+", "[webhook link]", s)
    s = re.sub(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s'\"<>|]*", "[path]", s)
    s = re.sub(r"\\\\[^\s'\"<>|]+", "[path]", s)
    for name in {os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME")}:
        if name and len(name) >= 3:
            s = re.sub(re.escape(name), "[name]", s, flags=re.I)
    return s if len(s) <= 300 else s[:297] + "..."


def build_embed(kind, title, desc, colour_int=None, fields=(), footer=""):
    """One Discord embed. The footer is only ever 'GlassMacro <ver> · run #N'
    - never the PC name, the user name or a path."""
    embed = {"title": str(title)[:256],
             "description": str(desc or "")[:4096],
             "color": int(colour_int if colour_int is not None
                          else HOOK_COLOURS.get(kind, HOOK_MUTED)),
             "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if fields:
        embed["fields"] = [{"name": str(n)[:256], "value": str(v)[:1024] or "-",
                            "inline": True} for n, v in list(fields)[:25]]
    if footer:
        embed["footer"] = {"text": str(footer)[:2048]}
    return embed


def build_payload(embeds, mention_ids=()):
    """The message. Mentions are opt-in per user id; parse is always empty,
    so text in an embed can never ping @everyone or a role."""
    ids = [i for i in dict.fromkeys(str(m) for m in mention_ids if m)
           if re.fullmatch(r"\d{17,20}", i)]
    allowed = {"parse": []}
    if ids:
        allowed["users"] = ids
    return {"username": APP_NAME,
            "content": " ".join(f"<@{i}>" for i in ids),
            "allowed_mentions": allowed,
            "embeds": list(embeds)}


def embed_chars(embed):
    """What Discord counts toward its 6000-character limit."""
    n = len(embed.get("title", "")) + len(embed.get("description", ""))
    n += len((embed.get("footer") or {}).get("text", ""))
    for f in embed.get("fields") or []:
        n += len(f.get("name", "")) + len(f.get("value", ""))
    return n


class WebhookSender:
    """Posts alerts on its own daemon thread, started on the first enqueue.

    enqueue() never blocks. Events are batched (up to 2 s, 10 embeds, 6000
    characters a post), posts are paced, rate limits and outages are waited
    out, and a link Discord rejects stops everything for the session. Only
    state changes are logged, as fixed 'webhook:' lines that never contain
    the link or any word the log readers react to.
    """

    def __init__(self, url, *, transport=None, sleep=time.sleep, log=None):
        self.url = normalize_hook(url) or ""
        self._transport = transport      # None = _http, looked up per post
        self._sleep = sleep
        self._log = log
        self._q = queue.Queue(30)
        self._lock = threading.Lock()
        self._thread = None
        self._pending = 0
        self._hurry = False
        self._last_post = None
        self._failing = False
        self._retry = 1.0
        self.dead = False
        self.dropped = 0
        self.sent = 0

    def _say(self, line):
        if self._log:
            try:
                self._log(line)
            except Exception:
                pass

    def _done(self, n):
        with self._lock:
            self._pending = max(0, self._pending - n)

    # ---- queue ----
    def enqueue(self, event, priority=PRI_NORMAL):
        """Queue {"embed": ..., "mention": user id or None}. Never blocks;
        False if it was dropped."""
        if self.dead or not self.url:
            return False
        item = (int(priority), event)
        try:
            with self._lock:
                self._q.put_nowait(item)
                self._pending += 1
        except queue.Full:
            q = self._q
            with self._lock, q.mutex:
                dq = q.queue
                if len(dq) < q.maxsize:          # the sender took one meanwhile
                    dq.append(item)
                    q.unfinished_tasks += 1
                    q.not_empty.notify()
                    self._pending += 1
                else:
                    low = min(range(len(dq)), key=lambda i: dq[i][0])
                    self.dropped += 1
                    if dq[low][0] > item[0]:
                        return False             # the new one matters least
                    del dq[low]
                    dq.append(item)
        self._start()
        return True

    def _start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            t = threading.Thread(target=self._loop, daemon=True,
                                 name="GlassMacro webhook")
            self._thread = t
        t.start()

    def _loop(self):
        while not self.dead:
            try:
                first = self._q.get(timeout=60)
            except queue.Empty:
                continue
            try:
                self._run_batch(self._gather(first, HOOK_BATCH_WAIT))
            except Exception:
                pass
        self._discard()

    def _gather(self, first, wait):
        batch = [first[1]]
        end = time.monotonic() + wait
        while len(batch) < HOOK_MAX_EMBEDS:
            left = 0 if self._hurry else end - time.monotonic()
            try:
                item = (self._q.get(timeout=min(left, 0.1)) if left > 0
                        else self._q.get_nowait())
            except queue.Empty:
                if left > 0:
                    continue
                break
            batch.append(item[1])
        return batch

    def _discard(self):
        n = 0
        while True:
            try:
                self._q.get_nowait()
                n += 1
            except queue.Empty:
                break
        self._done(n)

    def pump(self):
        """Send everything queued right now on the calling thread, without
        the batching wait. Returns the statuses (tests use it)."""
        out = []
        while True:
            try:
                first = self._q.get_nowait()
            except queue.Empty:
                return out
            out += self._run_batch(self._gather(first, 0))

    @staticmethod
    def _groups(events):
        group, chars = [], 0
        for ev in events:
            c = embed_chars(ev["embed"])
            if group and (len(group) >= HOOK_MAX_EMBEDS
                          or chars + c > HOOK_MAX_CHARS):
                yield group
                group, chars = [], 0
            group.append(ev)
            chars += c
        if group:
            yield group

    def _run_batch(self, events):
        out = []
        try:
            for group in self._groups(events):
                if self.dead:
                    out.append("dead")
                    break
                out.append(self._send(build_payload(
                    [e["embed"] for e in group],
                    [e.get("mention") for e in group])))
        finally:
            self._done(len(events))
        return out

    # ---- posting ----
    def _pace(self):
        if self._last_post is None or self._hurry:
            return
        gap = HOOK_GAP - (time.monotonic() - self._last_post)
        if gap > 0:
            self._sleep(gap)

    def _send(self, payload):
        """'ok', 'blocked', 'dropped' or 'dead'."""
        waits = backoffs = 0
        while not self.dead:
            self._pace()
            code = self._post(payload)
            if code == "blocked":
                return "blocked"
            self._last_post = time.monotonic()
            if code in (200, 204):
                self.sent += 1
                if self._failing:
                    self._failing = False
                    self._say("webhook: reaching Discord again")
                return "ok"
            if code == 429:
                waits += 1
                if self._hurry or waits > HOOK_429_WAITS:
                    return "dropped"          # Send test / close: never wait
                self._sleep(self._retry + 0.25)
                continue
            if code in (401, 403, 404):
                self.dead = True
                self._say(f"webhook: Discord says the link no longer works "
                          f"({code}) - check the Discord page")
                return "dead"
            if 400 <= code < 500:
                return "dropped"              # a bad message: never resent
            # 5xx, no network, a timeout
            if not self._failing:
                self._failing = True
                self._say("webhook: couldn't reach Discord - will retry")
            if backoffs >= len(HOOK_BACKOFF) or self._hurry:
                return "dropped"
            self._sleep(HOOK_BACKOFF[backoffs])
            backoffs += 1
        return "dead"

    def _post(self, payload):
        if os.environ.get("GLASSMACRO_NO_SEND"):
            return "blocked"
        import urllib.error
        import urllib.request
        req = urllib.request.Request(
            self.url, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"User-Agent": HOOK_UA,
                     "Content-Type": "application/json"})
        send = self._transport or _http
        try:
            r = send(req, HOOK_TIMEOUT)
            try:
                code = getattr(r, "status", None) or r.getcode()
            finally:
                try:
                    r.close()
                except Exception:
                    pass
            return int(code)
        except urllib.error.HTTPError as e:
            self._retry = 1.0
            if e.code == 429:
                self._retry = self._retry_after(e)
            try:
                e.close()
            except Exception:
                pass
            return int(e.code)
        except Exception:
            return 0

    @staticmethod
    def _retry_after(e):
        secs = None
        try:
            secs = float(json.loads(e.read().decode("utf-8"))["retry_after"])
        except Exception:
            try:
                secs = float(e.headers.get("Retry-After"))
            except Exception:
                pass
        return min(60.0, max(0.0, secs)) if secs is not None else 1.0

    def post_now(self, payload):
        """One message right now on the calling thread - the Discord page's
        Send test. Still blocked by GLASSMACRO_NO_SEND."""
        status = self._send(payload)
        if status == "ok":
            self._say("webhook: test message sent")
        return status

    def flush(self, timeout=2.0):
        """Give queued alerts up to `timeout` seconds to go out (on close)."""
        self._hurry = True
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                left = self._pending
            if left <= 0 or self.dead:
                return True
            if self._thread is None or not self._thread.is_alive():
                break
            time.sleep(0.05)
        with self._lock:
            return self._pending <= 0


# ------------------------------------------------------- lifetime stats ---
# stats.json: totals across every run. Written whole (tmp, fsync, swap), with
# the previous copy kept as stats.json.bak; a damaged file is set aside, never
# deleted. Time is added a clamped second at a time, so a clock that jumps
# can't add hours.
STATS_PATH = os.path.join(DATA_DIR, "stats.json")
STATS_KEEP_DAYS = 60
STATS_COUNTERS = ("runs", "loadouts", "rejoins", "reconnects",
                  "roblox_reopens", "roblox_restarts", "reopen_giveups",
                  "errors", "join_failures", "quiet_stretches",
                  "skipped_picks", "unclean_ends")


def new_stats():
    st = {"v": 1, "total_secs": 0, "runs": 0, "longest_secs": 0,
          "longest_on": ""}
    for k in STATS_COUNTERS:
        st.setdefault(k, 0)
    st.update({"first_run": "", "last_run": "", "days": {}, "current": None})
    return st


def _num(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and v == v and 0 <= v < 1e12)


def _clean_stats(data):
    """A loaded file in the v1 shape; anything missing or the wrong type is
    the default."""
    st = new_stats()
    for k in ("total_secs", "longest_secs") + STATS_COUNTERS:
        if _num(data.get(k)):
            st[k] = int(data[k]) if k in STATS_COUNTERS else data[k]
    for k in ("longest_on", "first_run", "last_run"):
        if isinstance(data.get(k), str):
            st[k] = data[k]
    days = data.get("days")
    if isinstance(days, dict):
        st["days"] = {d: v for d, v in days.items()
                      if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d)) and _num(v)}
    cur = data.get("current")
    if cur is not None:
        cur = cur if isinstance(cur, dict) else {}
        st["current"] = {"start": str(cur.get("start") or ""),
                         "secs": cur["secs"] if _num(cur.get("secs")) else 0,
                         "flushed_at": cur["flushed_at"]
                         if _num(cur.get("flushed_at")) else 0}
    return st


def save_stats(data, path=None):
    path = path or STATS_PATH
    try:
        days = data.get("days")
        if isinstance(days, dict) and len(days) > STATS_KEEP_DAYS:
            for k in sorted(days)[:-STATS_KEEP_DAYS]:
                del days[k]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        if os.path.exists(path):
            try:
                shutil.copyfile(path, path + ".bak")
            except OSError:
                pass
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def load_stats(path=None):
    """stats.json, else stats.json.bak, else a fresh start. A damaged
    stats.json is renamed to stats.json.corrupt-<time> so it can't overwrite
    the good .bak. A run that never ended cleanly (crash, power cut) still
    counts toward the longest run."""
    path = path or STATS_PATH
    data, corrupt = None, False
    for p in (path, path + ".bak"):
        try:
            with open(p, encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, dict):
                raise ValueError("not a stats file")
            data = raw
            break
        except FileNotFoundError:
            continue
        except Exception:
            if p == path:
                corrupt = True
    if corrupt:
        try:
            os.replace(path, f"{path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
        except OSError:
            pass
    st = _clean_stats(data) if data is not None else new_stats()
    cur = st["current"]
    if cur is not None:
        if cur["secs"] > st["longest_secs"]:
            st["longest_secs"] = cur["secs"]
            st["longest_on"] = cur["start"][:10]
        st["unclean_ends"] += 1
        st["current"] = None
        save_stats(st, path)
    return st


def stats_add_time(st, start, end):
    """Add [start, end) to the total and to each local day it covers, split
    at midnight."""
    if not end > start:
        return
    st["total_secs"] = st.get("total_secs", 0) + (end - start)
    days = st.setdefault("days", {})
    t = start
    while t < end:
        lt = time.localtime(t)
        nxt = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1,
                           0, 0, 0, 0, 0, -1))
        stop = min(end, nxt) if nxt > t else end
        key = time.strftime("%Y-%m-%d", lt)
        days[key] = days.get(key, 0) + (stop - t)
        t = stop



# ------------------------------------------------------ warning pop-up ---
# Windows' own warning pop-up - the task dialog: yellow triangle, a bold
# headline, the details, and real buttons - with the Windows 11 "Foreground"
# sound. A corner notification was tried first and was too easy to ignore.
#
# The sound is played here, once. The dialog gets the warning icon as a plain
# icon handle rather than "the warning icon", so Windows has no event to play
# its own sound for - on Windows 11 that would be the softer "Background" one,
# and the two would play on top of each other.
class _TDBUTTON(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("nButtonID", ctypes.c_int), ("pszButtonText", wintypes.LPCWSTR)]


class _TASKDIALOGCONFIG(ctypes.Structure):
    _pack_ = 1                     # commctrl.h declares it inside pshpack1
    _fields_ = [("cbSize", wintypes.UINT), ("hwndParent", wintypes.HWND),
                ("hInstance", wintypes.HINSTANCE), ("dwFlags", ctypes.c_int),
                ("dwCommonButtons", ctypes.c_int),
                ("pszWindowTitle", wintypes.LPCWSTR),
                ("hMainIcon", wintypes.HICON),
                ("pszMainInstruction", wintypes.LPCWSTR),
                ("pszContent", wintypes.LPCWSTR), ("cButtons", wintypes.UINT),
                ("pButtons", ctypes.POINTER(_TDBUTTON)),
                ("nDefaultButton", ctypes.c_int),
                ("cRadioButtons", wintypes.UINT),
                ("pRadioButtons", ctypes.POINTER(_TDBUTTON)),
                ("nDefaultRadioButton", ctypes.c_int),
                ("pszVerificationText", wintypes.LPCWSTR),
                ("pszExpandedInformation", wintypes.LPCWSTR),
                ("pszExpandedControlText", wintypes.LPCWSTR),
                ("pszCollapsedControlText", wintypes.LPCWSTR),
                ("hFooterIcon", wintypes.HICON),
                ("pszFooter", wintypes.LPCWSTR),
                ("pfCallback", ctypes.c_void_p),
                ("lpCallbackData", ctypes.c_void_p),
                ("cxWidth", wintypes.UINT)]


class _ACTCTXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.ULONG), ("dwFlags", wintypes.DWORD),
                ("lpSource", wintypes.LPCWSTR),
                ("wProcessorArchitecture", wintypes.USHORT),
                ("wLangId", wintypes.USHORT),
                ("lpAssemblyDirectory", wintypes.LPCWSTR),
                ("lpResourceName", wintypes.LPCWSTR),
                ("lpApplicationName", wintypes.LPCWSTR),
                ("hModule", wintypes.HMODULE)]


_TDF_USE_HICON_MAIN, _TDF_ALLOW_CANCEL = 0x0002, 0x0008
_TDCBF_OK = 0x0001
_ID_SETTINGS = 100
NOTIFY_GAP = 60.0            # never more than one warning a minute
FOREGROUND_WAV = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "Media", "Windows Foreground.wav")


def _task_dialog_function():
    """TaskDialogIndirect from Common Controls 6, or None.

    Version 6 only loads inside an "activation context". The built exe's
    manifest asks for it; plain python.exe does not, so borrow the one
    Windows ships inside shell32.dll (resource 124) for the call.
    """
    k32 = ctypes.WinDLL("kernel32")
    k32.CreateActCtxW.restype = wintypes.HANDLE
    k32.CreateActCtxW.argtypes = [ctypes.POINTER(_ACTCTXW)]
    k32.ActivateActCtx.argtypes = [wintypes.HANDLE,
                                   ctypes.POINTER(ctypes.c_size_t)]
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "System32")
    ctx = _ACTCTXW()
    ctx.cbSize = ctypes.sizeof(_ACTCTXW)
    ctx.dwFlags = 0x004 | 0x008     # ASSEMBLY_DIRECTORY_VALID | RESOURCE_NAME
    ctx.lpSource = os.path.join(system, "shell32.dll")
    ctx.lpAssemblyDirectory = system
    ctx.lpResourceName = ctypes.cast(ctypes.c_void_p(124), wintypes.LPCWSTR)
    handle = k32.CreateActCtxW(ctypes.byref(ctx))
    if handle and handle != wintypes.HANDLE(-1).value:
        cookie = ctypes.c_size_t()
        k32.ActivateActCtx(handle, ctypes.byref(cookie))
    try:
        fn = ctypes.WinDLL("comctl32").TaskDialogIndirect
    except (OSError, AttributeError):
        return None
    fn.restype = ctypes.c_long
    fn.argtypes = [ctypes.POINTER(_TASKDIALOGCONFIG),
                   ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                   ctypes.POINTER(ctypes.c_int)]
    return fn


def play_foreground_sound():
    """The Windows 11 "Foreground" sound, once, without waiting for it."""
    try:
        import winsound
        if os.path.exists(FOREGROUND_WAV):
            winsound.PlaySound(FOREGROUND_WAV, winsound.SND_FILENAME
                               | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            return
    except Exception:
        pass
    try:
        ctypes.windll.user32.MessageBeep(0x10)  # Critical Stop = Foreground
    except Exception:
        pass


_TDCALLBACK = ctypes.WINFUNCTYPE(ctypes.c_long, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM,
                                 ctypes.c_ssize_t)


def _gem_icon(size):
    """GlassMacro's own gem, as a Windows icon handle of the given size."""
    try:
        u = ctypes.WinDLL("user32")
        u.LoadImageW.restype = wintypes.HANDLE
        u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR,
                                 wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                 wintypes.UINT]
        # IMAGE_ICON, LR_LOADFROMFILE
        return u.LoadImageW(None, resource("glassmacro.ico"), 1, size, size,
                            0x10)
    except Exception:
        return None


def _own_page(page):
    """page, if it is one of this repo's own GitHub pages, else None."""
    page = str(page or "")
    return page if page.startswith(f"https://github.com/{REPO}/") else None


def _gem_box(text, notes="", page=None, yes_no=True, on_shown=None):
    """A plain Windows box with GlassMacro's gem: text, then the release
    notes under "What's new" (open from the start, can be folded away), and
    a "Full notes on GitHub" link when page is this repo's. Yes / No when
    yes_no, else OK. Blocks until closed: run it on its own thread.
    'yes', 'no', 'ok', or None if nothing could be shown. on_shown(hwnd) is
    called once the box is up (the tests take its picture there)."""
    fn = _task_dialog_function()
    page = _own_page(page)
    if fn is None:                               # very old Windows: MessageBox
        full = text + (f"\n\nWhat's new:\n{notes}" if notes else "")
        got = ctypes.windll.user32.MessageBoxW(
            None, full, "GlassMacro",
            (0x40 | 0x4 if yes_no else 0x40) | 0x40000 | 0x10000)
        return ("yes" if got == 6 else "no") if yes_no else "ok"
    big, small = _gem_icon(32), _gem_icon(16)
    u = ctypes.WinDLL("user32")
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                               wintypes.LPARAM]

    def on_event(hwnd, msg, wparam, lparam, data):
        if msg == 0:                             # TDN_CREATED
            if big:                              # the gem in the title bar
                u.SendMessageW(hwnd, 0x80, 1, big)    # WM_SETICON, ICON_BIG
                u.SendMessageW(hwnd, 0x80, 0, small or big)
            if on_shown:
                try:
                    on_shown(hwnd)
                except Exception:
                    pass
        elif msg == 3 and page:                  # TDN_HYPERLINK_CLICKED
            try:
                if ctypes.wstring_at(lparam) == page:
                    os.startfile(page)
            except Exception:
                pass
        return 0
    callback = _TDCALLBACK(on_event)
    cfg = _TASKDIALOGCONFIG()
    cfg.cbSize = ctypes.sizeof(_TASKDIALOGCONFIG)
    cfg.dwFlags = 0x0002 | 0x0008                # USE_HICON_MAIN | ALLOW_CANCEL
    cfg.dwCommonButtons = 0x2 | 0x4 if yes_no else _TDCBF_OK
    cfg.pszWindowTitle = "GlassMacro"
    cfg.hMainIcon = big or ctypes.windll.user32.LoadIconW(
        None, ctypes.cast(ctypes.c_void_p(32516), wintypes.LPCWSTR))
    cfg.pszContent = text                        # no headline: a plain box
    if notes:
        cfg.dwFlags |= 0x0080                    # EXPANDED_BY_DEFAULT
        cfg.pszExpandedInformation = notes
        cfg.pszExpandedControlText = "Hide what's new"
        cfg.pszCollapsedControlText = "What's new"
    if page:
        cfg.dwFlags |= 0x0001                    # ENABLE_HYPERLINKS
        cfg.pszFooter = f'<a href="{page}">Full notes on GitHub</a>'
    cfg.nDefaultButton = 6 if yes_no else 1      # Yes / OK
    cfg.pfCallback = ctypes.cast(callback, ctypes.c_void_p).value
    pressed = ctypes.c_int(0)
    if fn(ctypes.byref(cfg), ctypes.byref(pressed), None, None) != 0:
        return None
    if not yes_no:
        return "ok"
    return "yes" if pressed.value == 6 else "no"


def ask_to_update(new_version=None, notes=None, page=None, on_shown=None):
    """The update pop-up: "v1.3.1 is available. Do you want to update?"
    - Yes / No, with that version's release notes from GitHub under it
    (notes: plain text from notes_text). Blocks until answered, so call it
    on its own thread. 'yes', 'no', or None."""
    play_foreground_sound()
    text = (f"v{new_version} is available.\nDo you want to update?"
            if new_version else
            "An update is available.\nDo you want to update?")
    return _gem_box(text, notes or "", page, yes_no=True, on_shown=on_shown)


def show_whats_new(version, notes, page=None, on_shown=None):
    """Once, on the first start after an update: "GlassMacro is now
    v1.3.1." and that version's release notes. OK only, no sound. Blocks
    until closed: call it on its own thread. 'ok' or None."""
    return _gem_box(f"GlassMacro is now v{version}.", notes or "", page,
                    yes_no=False, on_shown=on_shown)


class UpdateWindow:
    """The box after Yes in the update pop-up: "Updating..." with Windows'
    green bar while it downloads (Cancel stops it), then the same box says
    "Your update is ready to install." with Install / Later.

    open() returns False when Windows can't show it: the update then goes on
    without it, as it did up to 1.3.2. The box runs on its own thread; the
    update's worker thread drives it. on_shown(hwnd, page) is called when a
    page is up (the tests take its picture there)."""
    INSTALL, LATER, CANCEL = 101, 102, 2

    def __init__(self, version, on_shown=None):
        self.version, self.on_shown = version, on_shown
        self.page, self.choice, self.hwnd = None, None, None
        self._up, self._gone = threading.Event(), threading.Event()
        self._keep = []              # what Windows still points at
        self._u = None

    @property
    def cancelled(self):
        return self.choice == "cancel"

    def _config(self, page):
        cfg = _TASKDIALOGCONFIG()
        cfg.cbSize = ctypes.sizeof(_TASKDIALOGCONFIG)
        cfg.dwFlags = 0x0002 | 0x0008            # USE_HICON_MAIN | ALLOW_CANCEL
        cfg.pszWindowTitle = "GlassMacro"
        cfg.hMainIcon = self._big or ctypes.windll.user32.LoadIconW(
            None, ctypes.cast(ctypes.c_void_p(32516), wintypes.LPCWSTR))
        cfg.cxWidth = 200                        # as wide on both pages
        cfg.pfCallback = ctypes.cast(self._callback, ctypes.c_void_p).value
        if page == "ready":
            buttons = (_TDBUTTON * 2)(_TDBUTTON(self.INSTALL, "Install"),
                                      _TDBUTTON(self.LATER, "Later"))
            cfg.pszContent = (f"Your update is ready to install.\n"
                              f"GlassMacro will close and open again as "
                              f"v{self.version}.")
            cfg.cButtons, cfg.pButtons = 2, buttons
            cfg.nDefaultButton = self.INSTALL
            self._keep.append(buttons)
        else:
            cfg.dwFlags |= 0x0200                # SHOW_PROGRESS_BAR
            cfg.dwCommonButtons = 0x8            # Cancel
            cfg.pszContent = "Updating...\nStarting the download"
        self._keep.append(cfg)
        return cfg

    def _event(self, hwnd, msg, wparam, lparam, data):
        if msg in (0, 1):                        # TDN_CREATED, TDN_NAVIGATED
            self.hwnd = hwnd
            for which, icon in ((1, self._big), (0, self._small or self._big)):
                if icon:                         # the gem in the title bar
                    self._u.SendMessageW(hwnd, 0x80, which, icon)
            self._up.set()
            if self.on_shown:
                try:
                    self.on_shown(hwnd, self.page)
                except Exception:
                    pass
        elif msg == 2 and self.choice is None:   # TDN_BUTTON_CLICKED
            if self.page == "ready":
                self.choice = ("install" if wparam == self.INSTALL
                               else "later")
            else:
                self.choice = "cancel"
        elif msg == 5:                           # TDN_DESTROYED
            self.hwnd = None
        return 0

    def open(self, page="download"):
        """Show it. True once it is on the screen."""
        def run():
            try:
                fn = _task_dialog_function()
                if fn is None:
                    return
                self._u = ctypes.WinDLL("user32")
                self._u.SendMessageW.argtypes = [
                    wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                    ctypes.c_void_p]
                self._u.SendMessageW.restype = ctypes.c_ssize_t
                self._big, self._small = _gem_icon(32), _gem_icon(16)
                self._callback = _TDCALLBACK(self._event)
                self.page = page
                fn(ctypes.byref(self._config(page)), None, None, None)
            except Exception:
                pass
            finally:
                self.hwnd = None
                self._gone.set()
                self._up.set()
        try:
            threading.Thread(target=run, daemon=True).start()
        except Exception:
            return False
        self._up.wait(5)
        return bool(self.hwnd)

    def _send(self, msg, wparam, lparam=None):
        hwnd = self.hwnd
        if hwnd:
            self._u.SendMessageW(hwnd, msg, wparam, lparam)

    def progress(self, percent, text):
        """Move the green bar and say what is going on under "Updating..."."""
        if self.page != "download":
            return
        self._send(0x400 + 106, max(0, min(100, int(percent))))
        line = ctypes.create_unicode_buffer(f"Updating...\n{text}")
        self._send(0x400 + 108, 0, ctypes.addressof(line))    # the text

    def ask_install(self):
        """Turn it into "Your update is ready to install." and wait.
        'install', 'later', or 'cancel' (pressed just before)."""
        if self.choice is None and self.page == "download":
            self.page = "ready"
            cfg = self._config("ready")
            self._send(0x400 + 101, 0, ctypes.addressof(cfg))  # NAVIGATE_PAGE
        self._gone.wait()
        return self.choice or "later"

    def close(self):
        if self.choice is None:
            self.choice = "closed"
        self._send(0x400 + 102, self.LATER if self.page == "ready"
                   else self.CANCEL)                           # CLICK_BUTTON


class WarningPopup:
    """Shows Windows' warning pop-up. show() blocks until it is closed, so
    run it on its own thread - never on the Tk thread."""

    def __init__(self):
        self.last = 0.0
        self.open = False

    def show(self, title, headline, details, settings_button=True,
             yes_no=False):
        """'settings', 'ok', 'yes', 'no', or None if nothing could be shown.
        yes_no: an information pop-up with Yes / No instead of a warning."""
        self.open, self.last = True, time.time()
        try:
            fn = _task_dialog_function()
            icon = ctypes.windll.user32.LoadIconW(
                None, ctypes.cast(ctypes.c_void_p(32516 if yes_no else 32515),
                                  wintypes.LPCWSTR))
            play_foreground_sound()
            if fn is None:                       # very old Windows: MessageBox
                flags = (0x40 | 0x4 if yes_no else 0x30) | 0x40000 | 0x10000
                got = ctypes.windll.user32.MessageBoxW(
                    None, f"{headline}\n\n{details}", title, flags)
                return ("yes" if got == 6 else "no") if yes_no else "ok"
            buttons = (_TDBUTTON * 1)(_TDBUTTON(_ID_SETTINGS,
                                                "Open display settings"))
            cfg = _TASKDIALOGCONFIG()
            cfg.cbSize = ctypes.sizeof(_TASKDIALOGCONFIG)
            cfg.dwFlags = _TDF_USE_HICON_MAIN | _TDF_ALLOW_CANCEL
            cfg.dwCommonButtons = 0x2 | 0x4 if yes_no else _TDCBF_OK
            cfg.pszWindowTitle = title
            cfg.hMainIcon = icon
            cfg.pszMainInstruction = headline
            cfg.pszContent = details
            if settings_button and not yes_no:
                cfg.cButtons = 1
                cfg.pButtons = buttons
            cfg.nDefaultButton = (6 if yes_no else
                                  _ID_SETTINGS if settings_button else 1)
            pressed = ctypes.c_int(0)
            if fn(ctypes.byref(cfg), ctypes.byref(pressed), None, None) != 0:
                return None
            if yes_no:
                return "yes" if pressed.value == 6 else "no"
            return "settings" if pressed.value == _ID_SETTINGS else "ok"
        finally:
            self.open = False


class GlassButton(ctk.CTkFrame):
    """The big Start / Stop button: a glyph, a word and a keycap - the key
    that does the same thing (F1 to start, F2 to stop unless changed).

    A CTkButton holds one string, and 'Start    F1' spaced out by hand read
    like a placeholder. This is a frame that behaves like a button. Its
    configure() takes the options the app sets and passes anything else (the
    bg_color a parent frame pushes down) straight through.
    """

    def __init__(self, master, command, font, glyph_font, key_font,
                 height=46, corner_radius=12, width=None):
        size = {"width": width} if width else {}
        super().__init__(master, height=height, corner_radius=corner_radius,
                         border_width=1, fg_color=ACCENT, border_color=ACCENT,
                         **size)
        self._command = command
        self._fill, self._hover = ACCENT, ACCENT_SOFT
        self._hovering = False
        self._row = ctk.CTkFrame(self, fg_color="transparent")
        self._row.place(relx=0.5, rely=0.5, anchor="center")
        self._glyph = ctk.CTkLabel(self._row, text="▶", font=glyph_font,
                                   text_color=INK, height=20)
        self._glyph.pack(side="left", padx=(0, 8))
        self._text = ctk.CTkLabel(self._row, text="Start", font=font,
                                  text_color=INK, height=20)
        self._text.pack(side="left")
        self._key = ctk.CTkFrame(self._row, corner_radius=6, border_width=1,
                                 fg_color=PANEL, border_color=KEYCAP_LINE)
        self._key.pack(side="left", padx=(12, 0))
        self._keytext = ctk.CTkLabel(self._key, text="F1", font=key_font,
                                     text_color=SUBTLE, height=16)
        self._keytext.pack(padx=7, pady=2)
        for w in (self, self._row, self._glyph, self._text, self._key,
                  self._keytext):
            w.bind("<Enter>", self._enter, add="+")
            w.bind("<Leave>", self._leave, add="+")
            w.bind("<ButtonRelease-1>", self._click, add="+")
            try:
                w.configure(cursor="hand2")
            except Exception:
                pass

    def _paint_fill(self, colour):
        super().configure(fg_color=colour)
        for w in (self._row, self._glyph, self._text, self._key):
            try:
                w.configure(bg_color=colour)
            except Exception:
                pass

    def _inside(self):
        x, y = self.winfo_pointerxy()
        return (self.winfo_rootx() <= x < self.winfo_rootx() + self.winfo_width()
                and self.winfo_rooty() <= y < self.winfo_rooty()
                + self.winfo_height())

    def _enter(self, _e=None):
        if not self._hovering:
            self._hovering = True
            self._paint_fill(self._hover)

    def _leave(self, _e=None):
        # moving from the frame onto its own label fires Leave too
        if self._hovering and not self._inside():
            self._hovering = False
            self._paint_fill(self._fill)

    def _click(self, _e=None):
        if self._inside() and self._command:
            self._command()

    def configure(self, **kw):
        mine = {}
        for k in ("text", "glyph", "fg_color", "hover_color", "text_color",
                  "glyph_color", "border_color", "key_fg", "key_border",
                  "key_text", "key"):
            if k in kw:
                mine[k] = kw.pop(k)
        if kw:
            super().configure(**kw)
        if "text" in mine:
            self._text.configure(text=mine["text"])
        if "key" in mine:
            self._keytext.configure(text=mine["key"])
        if "glyph" in mine:
            self._glyph.configure(text=mine["glyph"])
        if "text_color" in mine:
            self._text.configure(text_color=mine["text_color"])
        if "glyph_color" in mine:
            self._glyph.configure(text_color=mine["glyph_color"])
        if "border_color" in mine:
            super().configure(border_color=mine["border_color"])
        if "key_fg" in mine:
            self._key.configure(fg_color=mine["key_fg"])
            self._keytext.configure(bg_color=mine["key_fg"])
        if "key_border" in mine:
            self._key.configure(border_color=mine["key_border"])
        if "key_text" in mine:
            self._keytext.configure(text_color=mine["key_text"])
        if "hover_color" in mine:
            self._hover = mine["hover_color"]
        if "fg_color" in mine:
            self._fill = mine["fg_color"]
        if "fg_color" in mine or "hover_color" in mine:
            self._paint_fill(self._hover if self._hovering else self._fill)

    config = configure


class GlassMacro(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title(APP_NAME)
        # a plain file read - before the window is sized, so a saved window
        # size (later) can be used
        self.settings = load_settings()
        self.keys = load_keys(self.settings.get("keys"))
        self._keyed_widgets = []        # (label, text with {start} etc.)
        self._key_picking = None        # which hotkey Settings is waiting for
        self._key_handles = ()
        self._settings_defaults()
        # before the first widget: widgets keep the colours they're made with
        self._theme_name = apply_theme(self.settings.get("theme"))
        self._fit_to_screen()
        self.configure(fg_color=BG)
        self._set_icon()
        self.after(50, self._style_titlebar)

        # session stats shown on the status card
        self.session_start = None
        self.n_picks = 0
        self.n_joins = 0
        self.n_recov = 0                    # reopens, restarts, reconnects
        self._fs = self._fresh_fs()

        self.cal, self.tile = load_cal()
        self.running = False
        self.watching = False
        self.calibrating = False
        self._chat_after_join = False       # say the "back in FFA" message
        self._ai_learn = False              # the run reads the picker itself
        self._ai_learned_at = 0.0
        self._held_wrong = 0                # "wrong weapon in hand" in a row
        self._recheck_pick = False          # the AI checks the next picker
        self._run_clicked_at = float("-inf")
        self._q = queue.Queue()

        self._build()
        self._drain()
        threading.Thread(target=self._update_worker, daemon=True).start()
        self.log(f"--- {APP_NAME} v{APP_VER} opened ---")
        self._arm_keys()
        self.bind("<KeyPress>", self._key_pressed, add="+")
        self._after_update()
        self._warn_display()
        self.after(1200, self._detect_at_open)
        self.protocol("WM_DELETE_WINDOW", self._close)

    # -- cross-thread UI. tkinter's after() is not thread safe, so workers
    # -- post callables here and the main thread runs them.
    def _ui(self, fn):
        try:
            self._q.put_nowait(fn)
        except Exception:
            pass

    def _drain(self):
        for _ in range(40):
            try:
                self._q.get_nowait()()
            except queue.Empty:
                break
            except Exception:
                pass
        self.after(50, self._drain)

    def _settings_defaults(self):
        """Fill in missing settings with their defaults. Only missing keys:
        nothing the user chose is changed, and nothing is saved here."""
        def fill(dst, src):
            for k, v in src.items():
                if isinstance(v, dict):
                    if not isinstance(dst.get(k), dict):
                        dst[k] = {}
                    fill(dst[k], v)
                elif k not in dst:
                    dst[k] = v
        if not isinstance(self.settings, dict):
            self.settings = {}
        old_chat = self.settings.get("chat")
        old_chat = old_chat if (isinstance(old_chat, dict)
                                and "opt_in" not in old_chat) else None
        fill(self.settings, {"webhook": webhook_defaults(),
                             "chat": chat_defaults()})
        ch, new = self.settings["chat"], chat_defaults()
        for k, old in OLD_CHAT_DEFAULTS.items():
            if ch.get(k) == old:
                ch[k] = new[k]
        # 1.3.2: chat was ON for everyone before. Nobody who left the messages
        # alone ever chose that, so for them it goes off, once. Someone who
        # typed their own message wanted it: theirs stays as it was.
        if old_chat is not None and all(ch.get(k) == new[k]
                                        for k in ("start", "rejoin")):
            ch["on"] = False

    # ---------------------------------------------------------------- ui --
    def _set_icon(self):
        ico = resource("glassmacro.ico")
        if not os.path.exists(ico):
            return
        try:
            self.iconbitmap(ico)
            # CustomTkinter puts its own icon back shortly after start-up
            self.after(250, lambda: self.iconbitmap(ico))
        except Exception:
            pass

    def _style_titlebar(self):
        """Colour the Windows title bar to match, so it reads as one piece.

        Windows 11 only; older versions ignore the attributes and keep the
        normal dark bar.
        """
        def ref(hex_colour):                      # COLORREF is 0x00BBGGRR
            r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
            return ctypes.c_int(b << 16 | g << 8 | r)
        try:
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
            for attr, val in ((20, ctypes.c_int(1)),     # dark mode
                              (35, ref(PANEL)),          # caption
                              (36, ref(SUBTLE)),         # caption text
                              (34, ref(LINE))):          # border
                dwm(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
            if unpacked_copy():
                pin_to_own_exe(hwnd)
        except Exception:
            pass

    def _fit_to_screen(self, want_w=985, want_h=550):
        """985x550 where it fits; smaller where it doesn't.

        A 1080p laptop at the usual 150% scaling has only about 688 logical
        pixels above the taskbar, so the size is capped by the work area.
        CustomTkinter scales the size but not the position, so the position
        is worked out in real pixels.
        """
        try:
            s = ctk.ScalingTracker.get_window_scaling(self)
        except Exception:
            s = 1.0
        try:
            r = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x30, 0,
                                                       ctypes.byref(r), 0)
            left, top, w, h = r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            left, top, (w, h) = 0, 0, screen_size()
        # never below the minimum size: Tk enforces it anyway, and centring
        # a smaller size would push the bottom under the taskbar
        width = max(640, min(want_w, int(w / s) - 16))
        height = max(500, min(want_h, int(h / s) - 48))  # title bar, air
        # under 830 across the sidebar folds to a 56px rail, so 640 still fits
        self.minsize(640, 500)
        x = left + max(0, (w - round(width * s)) // 2)
        y = top + max(0, (h - round((height + 32) * s)) // 2)
        saved = self._saved_window(s)
        if saved:
            width, height, x, y = saved
        self._win_w, self._win_h = width, height
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _saved_window(self, s):
        """Last time's size and place, when Remember is on and at least 120px
        of it both ways is still inside the work area of a screen (a monitor
        that was unplugged since must not leave the window out of reach)."""
        if self.settings.get("remember", True) is False:
            return None
        win = self.settings.get("window")
        try:
            ww, hh, x, y = (int(win[k]) for k in ("w", "h", "x", "y"))
        except Exception:
            return None
        ww, hh = max(640, ww), max(500, hh)
        pw, ph = round(ww * s), round((hh + 32) * s)    # real px, title bar
        try:
            class _MI(ctypes.Structure):
                _fields_ = [("size", wintypes.DWORD), ("mon", wintypes.RECT),
                            ("work", wintypes.RECT), ("flags", wintypes.DWORD)]
            rc = wintypes.RECT(x, y, x + pw, y + ph)
            mon = ctypes.windll.user32.MonitorFromRect(ctypes.byref(rc), 2)
            mi = _MI()
            mi.size = ctypes.sizeof(_MI)
            if not ctypes.windll.user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                return None
            wa = mi.work
            ox = min(x + pw, wa.right) - max(x, wa.left)
            oy = min(y + ph, wa.bottom) - max(y, wa.top)
            if ox < 120 * s or oy < 120 * s:
                return None
            # never bigger than that screen
            ww = max(640, min(ww, int((wa.right - wa.left) / s)))
            hh = max(500, min(hh, int((wa.bottom - wa.top) / s) - 32))
        except Exception:
            return None
        return ww, hh, x, y

    # ------------------------------------------------------ fonts & sizes --
    def _init_fonts(self):
        """Segoe UI Variable on Windows 11, plain Segoe UI on Windows 10.

        Tk only knows normal and bold, so semibold has to be its own family.
        """
        try:
            fams = set(tkfont.families(self))
        except Exception:
            fams = set()
        if "Segoe UI Variable Text" in fams:
            self._fam = "Segoe UI Variable Text"
        else:
            self._fam = "Segoe UI"
        if "Segoe UI Variable Text Semibold" in fams:
            self._fam_semi = "Segoe UI Variable Text Semibold"
        elif "Segoe UI Semibold" in fams:
            self._fam_semi = "Segoe UI Semibold"
        else:
            self._fam_semi = self._fam
        self._fam_sym = "Segoe UI Symbol" if "Segoe UI Symbol" in fams \
            else self._fam
        # sidebar icons: Windows 11's icon font, Windows 10's, or plain
        # Segoe UI Symbol glyphs when neither is there
        if "Segoe Fluent Icons" in fams:
            self._fam_icon = "Segoe Fluent Icons"
        elif "Segoe MDL2 Assets" in fams:
            self._fam_icon = "Segoe MDL2 Assets"
        else:
            self._fam_icon = None
        # 1.3: the font picked on the Misc page, if this PC has it. One
        # family for both weights - "bold" is Tk's own bolding of it.
        pick = self.settings.get("font") or ""
        self._font_name = pick if pick in fams else ""
        self._font_families = fams
        self._fam_base = self._fam                  # Segoe UI, for "Normal"
        if self._font_name:
            self._fam = self._fam_semi = self._font_name
        self._fonts = {}

    def F(self, size, semi=False, bold=False, family=None):
        key = (size, semi, bold, family)
        if key not in self._fonts:
            fam = family or (self._fam_semi if semi else self._fam)
            # a Misc-page font has no semibold family: headings go bold
            bold = bold or (semi and not family and bool(self._font_name))
            self._fonts[key] = ctk.CTkFont(family=fam, size=size,
                                           weight="bold" if bold else "normal")
        return self._fonts[key]

    def _px(self, n):
        """Scale a raw Tk (canvas / text tag) size for Windows display
        scaling. CustomTkinter scales its own widgets; plain Tk ones it
        does not."""
        try:
            return max(1, round(n * ctk.ScalingTracker.get_widget_scaling(self)))
        except Exception:
            return n

    def _tkfont(self, size, semi=False, family=None):
        fam = family or (self._fam_semi if semi else self._fam)
        return (fam, -self._px(size))

    # ------------------------------------------------------------- build --
    def _build(self):
        self._init_fonts()
        self._setup_active = False          # the weapon guide is mid-flow
        self._guide = {"step": 0, "done": set(), "t0": 0.0, "msg": "",
                       "msg_colour": SUBTLE, "bad": 0}
        self._guide_visible = None
        self._run_t0 = None                 # start of the current / last run
        self._was_running = False
        self._last_run = None
        self._dot_colour = MUTED
        self._run_mode = "IDLE"
        self._state_title = ""
        self._state_since = 0.0
        self._pulse_t = 0.0
        self._feed_top = None
        self._feed_rows = 0
        self._feed_items = []               # newest first, merged like the feed
        self._feed_filter = "All"           # never saved: always starts at All
        self._log_follow = True
        self._log_query, self._log_mode = "", "All"
        self._log_shown = 0
        self._way = {"step": 0, "done": set()}
        self._tab = "activity"
        self._full_log = False
        self._slider_guard = False
        # lifetime stats and Discord alerts - only a real Start sets _live_run
        self._live_run = False
        self._worker = None
        self._hour_sent = None
        self._paused_since = None
        self._paused_sent = False
        self._stats = load_stats()
        self._sender = None
        self._flushed_at = 0
        self._flushed_picks = 0
        self._flushed_joins = 0
        self._stats_saved_at = 0
        self._run_seq = 0
        self._end_reason, self._end_detail = "stopped", ""
        self._updated_note = None
        # 1.1 polish: fades, the shimmer, toasts, the rail, badges
        self._tweens = {}                   # key -> (after id, colour now)
        self._state_detail = ""
        self._pill_pulse = False
        self._pill_colours = (MUTED, PANEL)
        self._anim_delay_now = 300
        self._anim_rest = set()             # what the clock already put away
        self._shim_mode = None
        self._rail = False
        self._foot_shown = True
        self._unread = 0                    # Activity rows not seen yet
        self._log_alert = False             # an error line not seen yet
        self._page_pref = None              # the last page picked by hand
        self._win_save = None
        self._toast_job = None
        self._tip_job = None
        self._days_job = None
        self._days_geo = None
        self._tip_i = None

        sw, sh = screen_size()
        self._screen_ok = screen_supported(sw, sh)
        self._scaling = display_scaling()

        # ---- the window: sidebar | 1px line | header / hairline / pages ----
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build_sidebar(sw, sh)
        ctk.CTkFrame(self, width=1, height=1, fg_color=LINE, corner_radius=0
                     ).grid(row=0, column=1, rowspan=3, sticky="ns")
        self._build_header()
        # the hairline under the header; a shimmer slides along it while a
        # run is going (items made once here, the clock only moves them)
        self.hair = tk.Canvas(self, width=1, height=self._px(2), bg=HAIRLINE,
                              highlightthickness=0, bd=0)
        self.hair.grid(row=1, column=2, sticky="ew")
        self._shim = [self.hair.create_rectangle(-99, 0, -98, self._px(2),
                                                 fill=HAIRLINE, outline="")
                      for _ in range(SHIMMER_RECTS)]
        self._shim_bar = self.hair.create_rectangle(-99, 0, -98, self._px(2),
                                                    fill=ACCENT, outline="")
        # every page is built once and stays alive; switching only raises
        # one over the others (workers read switches and the threshold entry
        # from these widgets, so none may ever be destroyed)
        self.stack = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.stack.grid(row=2, column=2, sticky="nsew")
        self.stack.grid_rowconfigure(0, weight=1)
        self.stack.grid_columnconfigure(0, weight=1)
        self._pages = {}
        for key in self.PAGE_INFO:
            page = ctk.CTkFrame(self.stack, fg_color=BG, corner_radius=0)
            page.grid(row=0, column=0, sticky="nsew")
            self._pages[key] = page
        self._page = None

        self._build_home(self._pages["home"])
        self._build_weapons_page(self._pages["weapons"])
        self._build_activity(self._pages["activity"])
        self._build_log(self._pages["log"])
        self._build_wayback(self._pages["wayback"])
        self._build_settings(self._pages["settings"])
        self._build_stats(self._pages["stats"])
        self._build_discord(self._pages["discord"])
        self._build_about(self._pages["about"])
        self._build_misc(self._pages["misc"])
        self._build_toast()
        self._build_rail_tip()
        self._bind_keys()
        self.bind("<Configure>", self._root_configured, add="+")
        self._layout_for(self._win_w, self._win_h)

        self._show_page(self._start_page(), remember=False)
        self._show_cal()
        self._show_ffa()
        self._show_playtime(None)
        self._tick()
        self._animate()
        if (self.settings.get("remember", True) is not False
                and self.settings.get("zoomed") is True):
            self.after(60, lambda: self.state("zoomed"))

    # ---- the window shell: sidebar, header, pages ----
    # key: (title, header subtitle, sidebar group, icon-font glyph, fallback)
    PAGE_INFO = {
        "home": ("Home", "What it's doing right now",
                 "RUN", "\ue80f", "⌂"),
        "activity": ("Activity", "What happened, newest first",
                     "RUN", "\ue81c", "◷"),
        "stats": ("Stats", "Lifetime playtime and runs",
                  "RUN", "\ue9d2", "▤"),
        "log": ("Log", "Every line it writes, for bug reports",
                "RUN", "\ue9f9", "≡"),
        "weapons": ("Weapons", "Where it clicks in the weapon picker",
                    "SETUP", "\uf272", "◎"),
        "wayback": ("Way back", "How it gets back into Free For All",
                    "SETUP", "\ue7a7", "↺"),
        "discord": ("Discord", "Alerts in your own Discord channel",
                    "ALERTS", "\uea8f", "✉"),
        "settings": ("Settings", "How it behaves while it runs",
                     "APP", "\ue713", "⚙"),
        "about": ("About", f"{APP_NAME} {APP_VER}",
                  "APP", "\ue946", "ⓘ"),
        "misc": ("Misc", "Themes, fonts and chat messages",
                 "APP", "\ue790", "✦"),
    }

    def _build_sidebar(self, sw, sh):
        side = ctk.CTkFrame(self, width=220, fg_color=PANEL, corner_radius=0)
        side.grid(row=0, column=0, rowspan=3, sticky="ns")
        side.grid_propagate(False)
        side.pack_propagate(False)
        self.sidebar = side

        # brand: gem, wordmark, version
        brand = ctk.CTkFrame(side, fg_color="transparent", height=52)
        brand.pack(fill="x", padx=20)
        brand.pack_propagate(False)
        gem = tk.Canvas(brand, width=self._px(20), height=self._px(20),
                        bg=PANEL, highlightthickness=0, bd=0)
        draw_gem(gem, 0, 0, self._px(20))
        gem.pack(side="left")
        self._brand = brand
        self._brand_words = []
        for text, colour, font, pad in (
                ("Glass", ACCENT, self.F(15, semi=True), {"padx": (8, 0)}),
                ("Macro", TEXT, self.F(15, semi=True), {}),
                (APP_VER, MUTED, self.F(11), {"padx": (6, 0),
                                              "pady": (3, 0)})):
            w = ctk.CTkLabel(brand, text=text, text_color=colour, font=font)
            w.pack(side="left", **pad)
            self._brand_words.append((w, pad))

        # footer, packed before the nav so a short window squeezes the nav
        # and never pushes the screen line or the update link off the end
        foot = ctk.CTkFrame(side, fg_color="transparent", height=44)
        foot.pack(side="bottom", fill="x")
        foot.pack_propagate(False)
        ctk.CTkFrame(foot, width=1, height=1, fg_color=HAIRLINE,
                     corner_radius=0).pack(side="top", fill="x", padx=14)
        self._side_foot = foot
        self.lbl_res = ctk.CTkLabel(foot, font=self.F(11), text="",
                                    anchor="w", justify="left",
                                    wraplength=184, height=16)
        self._paint_res(sw, sh, self._scaling)
        self.lbl_res.pack(side="left", padx=20)
        self.lnk_update = ctk.CTkLabel(foot, text="", text_color=ACCENT,
                                       font=self.F(11, semi=True),
                                       cursor="hand2")
        self._update_url = RELEASES_URL
        self.lnk_update.bind("<Button-1>", lambda _e: self._open_update())

        nav = ctk.CTkFrame(side, fg_color="transparent")
        nav.pack(fill="both", expand=True)
        self._nav_frame = nav
        self._nav = {}
        self._nav_heads = []                # (label, rail line, first row)
        group = None
        icon_font = self.F(14, family=self._fam_icon or self._fam_sym)
        for key, (title, _sub, grp, glyph, alt) in self.PAGE_INFO.items():
            head = None
            if grp != group:
                head = ctk.CTkLabel(nav, text=grp, text_color=MUTED,
                                    anchor="w", font=self.F(10, semi=True),
                                    height=14)
                head.pack(fill="x", padx=22,
                          pady=(0 if group is None else 8, 4))
                # in the rail a short line stands in for the group's name
                line = None if group is None else ctk.CTkFrame(
                    nav, width=1, height=1, fg_color=HAIRLINE,
                    corner_radius=0)
                group = grp
            row = ctk.CTkFrame(nav, height=32, corner_radius=8,
                               fg_color=PANEL)
            row.pack(fill="x", padx=10, pady=1)
            row.pack_propagate(False)
            if head is not None:
                self._nav_heads.append((head, line, row))
            icon = ctk.CTkLabel(row, text=glyph if self._fam_icon else alt,
                                width=20, height=20, text_color=SUBTLE,
                                font=icon_font)
            icon.pack(side="left", padx=(12, 0))
            lbl = ctk.CTkLabel(row, text=title, text_color=SUBTLE,
                               font=self.F(13), anchor="w", height=20)
            lbl.pack(side="left", padx=(10, 0))
            # badges: a count / "On" pill, or a dot (made once, placed when
            # there is something to show)
            pill = ctk.CTkLabel(row, text="", width=22, height=18,
                                corner_radius=9, fg_color=ACCENT_DIM,
                                text_color=ACCENT, font=self.F(10, semi=True))
            dot = ctk.CTkFrame(row, width=8, height=8, corner_radius=4,
                               fg_color=AMBER)
            for w in (row, icon, lbl, pill, dot):
                w.bind("<Enter>", lambda _e, k=key: self._nav_hover(k, True),
                       add="+")
                w.bind("<Leave>", lambda _e, k=key: self._nav_hover(k, False),
                       add="+")
                w.bind("<ButtonRelease-1>",
                       lambda _e, k=key: self._nav_click(k), add="+")
                try:
                    w.configure(cursor="hand2")
                except Exception:
                    pass
            self._nav[key] = {"row": row, "icon": icon, "label": lbl,
                              "pill": pill, "dot": dot, "badge": None,
                              "hover": False, "painted": None, "fill": PANEL}
        # the 3x16 bar beside the selected row. Plain Tk: place() will not
        # size a CustomTkinter widget
        self._nav_ind = tk.Frame(nav, bg=ACCENT, bd=0, highlightthickness=0)
        self._ind_job = None

    def _nav_inside(self, key):
        row = self._nav[key]["row"]
        x, y = self.winfo_pointerxy()
        rx, ry = row.winfo_rootx(), row.winfo_rooty()
        return (rx <= x < rx + row.winfo_width()
                and ry <= y < ry + row.winfo_height())

    def _nav_hover(self, key, on):
        # moving from the row onto its own label fires Leave too
        if not on and self._nav_inside(key):
            return
        if self._nav[key]["hover"] == on:
            return
        self._nav[key]["hover"] = on
        self._paint_nav()
        self._rail_tip(key if on else None)

    def _nav_click(self, key):
        if self._nav_inside(key):
            self._rail_tip(None)
            self._show_page(key)

    def _paint_nav(self, slide=True):
        for key, n in self._nav.items():
            on = key == self._page
            fill = (NAV_ACTIVE if on else
                    NAV_HOVER if n["hover"] else PANEL)
            if n["painted"] == (on, fill):
                continue
            # hover fades; becoming (or no longer being) the page is instant,
            # so a page switch doesn't queue redraws behind the new page
            hover_only = n["painted"] is not None and n["painted"][0] == on
            n["painted"] = (on, fill)
            row = n["row"]
            self._tween("nav:" + key, lambda c, r=row: r.configure(fg_color=c),
                        n["fill"], fill, steps=6 if hover_only else 1)
            n["fill"] = fill
            n["icon"].configure(text_color=ACCENT if on else SUBTLE)
            n["label"].configure(text_color=TEXT if on else SUBTLE,
                                 font=self.F(13, semi=on))
        self._slide_indicator(slide)

    def _slide_indicator(self, slide=True):
        """The 3x16 bar glides to the selected row: 6 frames of 16 ms,
        easing out. It ends pinned to the row itself, so a resize or the
        rail can't leave it behind."""
        if self._page not in self._nav:
            return
        row = self._nav[self._page]["row"]
        ind = self._nav_ind
        size = {"width": self._px(3), "height": self._px(16)}
        if self._ind_job:
            try:
                self.after_cancel(self._ind_job)
            except Exception:
                pass
            self._ind_job = None
        try:
            to = row.winfo_y() + row.winfo_height() / 2
            frm = ind.winfo_y() + self._px(16) / 2
            ok = (slide and self._motion() and ind.winfo_ismapped()
                  and row.winfo_height() > 1 and abs(frm - to) >= 2)
        except Exception:
            ok = False

        def pin():
            ind.place(in_=row, x=0, y=0, rely=0.5, anchor="w", **size)
            ind.lift()
        if not ok:
            pin()
            return

        t0 = []

        def step(i):
            # 6 frames of 16 ms, but placed by the clock, so a frame that
            # comes late lands where it should be by then
            self._ind_job = None
            now = time.perf_counter()
            if not t0:
                t0.append(now - 0.016)
            t = (now - t0[0]) / 0.096
            if t >= 1 or i > 12:
                pin()
                return
            e = 1 - (1 - t) ** 3
            try:
                ind.place(in_=self._nav_frame, x=row.winfo_x(), rely=0,
                          y=frm + (to - frm) * e, anchor="w", **size)
                ind.lift()
            except Exception:
                pin()
                return
            self._ind_job = self.after(16, step, i + 1)
        # once the new page has drawn - raising a page is a big redraw, and
        # frames queued behind it would all land at once
        self._ind_job = self.after_idle(step, 1)

    def _build_header(self):
        head = ctk.CTkFrame(self, height=56, fg_color=PANEL, corner_radius=0)
        head.grid(row=0, column=2, sticky="ew")
        head.grid_propagate(False)
        head.pack_propagate(False)
        self.header = head
        titles = ctk.CTkFrame(head, fg_color="transparent")
        titles.pack(side="left", padx=(24, 0))
        self.lbl_title = ctk.CTkLabel(titles, text="", text_color=TEXT,
                                      font=self.F(16, semi=True), anchor="w",
                                      height=22)
        self.lbl_title.pack(fill="x")
        self.lbl_sub = ctk.CTkLabel(titles, text="", text_color=MUTED,
                                    font=self.F(11), anchor="w", height=16)
        self.lbl_sub.pack(fill="x")

        # right to left: Start/Stop, the pin, the state pill
        self.btn_run = GlassButton(head, self._run_clicked,
                                   font=self.F(13, semi=True),
                                   glyph_font=self.F(10, family=self._fam_sym),
                                   key_font=self.F(10, semi=True,
                                                   family="Consolas"),
                                   height=36, corner_radius=10, width=156)
        self.btn_run.pack(side="right", padx=(0, 20))   # = the cards' edge
        self.btn_pin = ctk.CTkButton(
            head, text="", width=36, height=36, corner_radius=10,
            fg_color="transparent", hover_color=CARD_HI, border_width=1,
            border_color=LINE, text_color=SUBTLE,
            font=self.F(13, family=self._fam_icon or self._fam_sym),
            command=self._toggle_pin)
        self.btn_pin.pack(side="right", padx=(0, 10))
        self.pill = ctk.CTkFrame(head, height=26, corner_radius=13,
                                 border_width=1, fg_color=PANEL,
                                 border_color=LINE)
        self.pill.pack(side="right", padx=(0, 10))
        d, r = self._px(10), self._px(4)
        self.pill_dot = tk.Canvas(self.pill, width=d, height=d, bg=PANEL,
                                  highlightthickness=0, bd=0)
        self.pill_dot.pack(side="left", padx=(10, 5))
        self._pill_core = self.pill_dot.create_oval(d / 2 - r, d / 2 - r,
                                                    d / 2 + r, d / 2 + r,
                                                    fill=MUTED, outline="")
        self.lbl_pill = ctk.CTkLabel(self.pill, text="Idle",
                                     text_color=SUBTLE, height=18,
                                     font=self.F(11, semi=True))
        self.lbl_pill.pack(side="left", padx=(0, 12), pady=4)
        self._pill_painted = None
        self._paint_pin()
        if self.settings.get("on_top"):
            self._apply_topmost()

    def _show_page(self, key, remember=True):
        page = self._pages.get(key)
        if page is None:
            return
        self._page = key
        self._full_log = key == "log"      # log() follows the end only here
        if key in ("activity", "settings"):
            self._tab = key
        page.lift()
        title, sub = self.PAGE_INFO[key][:2]
        self.lbl_title.configure(text=title)
        self.lbl_sub.configure(text=sub)
        self._paint_nav()
        if key == "activity":
            self._unread = 0
        elif key == "log":
            self._log_alert = False
        self._paint_badges()
        # remembered for next time - but not a page a setup, teach or Live
        # test switched to by itself
        if remember and not (self.calibrating or self.watching
                             or self._setup_active):
            self._page_pref = key
            self._queue_window_save()
        if key == "log" and self._log_follow:
            try:
                self.txt.see("end")
            except Exception:
                pass
        elif key == "stats":
            self._paint_stats()
            self._draw_days(True)
        elif key == "misc":
            self._paint_fun()

    def _start_page(self):
        """Weapons until set up; otherwise the page it was on last time (when
        Remember is on), or Home."""
        if not self._can_start():
            return "weapons"
        page = self.settings.get("page")
        if (self.settings.get("remember", True) is not False
                and page in self.PAGE_INFO):
            return page
        return "home"

    def _show_tab(self, key):
        """The 1.0 tab names, still used by render_states.py."""
        self._show_page("settings" if key == "settings" else "activity")
        self._tab = key

    def _paint_pill(self):
        """Idle / Running / Paused... worked out fresh from the state the
        card already shows, so the two can never disagree."""
        try:
            if getattr(self, "_updating", False):
                text, colour = "Updating", ACCENT
            elif self.calibrating:
                text, colour = f"Setting up · {self.keys['setup']}", ACCENT
            elif self.watching:
                text, colour = "Live test", ACCENT
            elif self._run_mode == "RUNNING" and self._state_title == "Paused":
                text, colour = "Paused", AMBER
            elif self._run_mode == "RUNNING" and self._dot_colour in (AMBER,
                                                                      RED):
                text, colour = "Recovering", AMBER
            elif self._run_mode == "RUNNING":
                text = ("Running · " + span(time.time()
                                                 - self.session_start)
                        if self.session_start else "Running")
                colour = GREEN
            elif not self._can_start():
                text, colour = "Setup needed", AMBER
            else:
                text, colour = "Idle", None
            if colour is None:
                fill, border, dot, fg = PANEL, LINE, MUTED, SUBTLE
            else:
                fill, border = blend(PANEL, colour, 0.10), blend(PANEL, colour,
                                                                0.40)
                dot, fg = colour, colour
            # the dot breathes while something is happening (not for Idle
            # or Setup needed - those are waiting on you)
            self._pill_pulse = colour is not None and text != "Setup needed"
            self._pill_colours = (dot, fill)
            if self._pill_painted == (text, colour):
                return
            self._pill_painted = (text, colour)
            self.pill.configure(fg_color=fill, border_color=border)
            self.pill_dot.configure(bg=fill)
            self.pill_dot.itemconfigure(self._pill_core, fill=dot)
            self.lbl_pill.configure(text=text, text_color=fg)
        except Exception:
            pass

    def _toggle_pin(self):
        self.settings["on_top"] = not self.settings.get("on_top", False)
        save_settings(self.settings)
        self._apply_topmost()
        self._paint_pin()
        on = self.settings["on_top"]
        self._toast("Kept on top while idle · it steps back during a run"
                    if on else "No longer kept on top", "info")

    def _apply_topmost(self):
        """Keep on top only while idle: over fullscreen Rivals the macro's
        clicks would land on this window and pause the run, and setup /
        Live test read the screen, which would see this window instead."""
        try:
            self.attributes("-topmost", bool(
                self.settings.get("on_top")
                and not (self.running or self.calibrating or self.watching)))
        except Exception:
            pass

    def _drop_pin(self):
        """Get out of Rivals' way for a run, setup or Live test. -topmost 0
        alone leaves the window above every normal window (Tk uses
        HWND_NOTOPMOST), so a pinned window is also pushed to the bottom -
        lower() uses HWND_BOTTOM and never activates it."""
        self._apply_topmost()
        if self.settings.get("on_top"):
            try:
                self.lower()
            except Exception:
                pass

    def _paint_pin(self):
        on = bool(self.settings.get("on_top"))
        if self._fam_icon:
            glyph = "\ue840" if on else "\ue718"
        else:
            glyph = "▲" if on else "△"
        self.btn_pin.configure(text=glyph,
                               text_color=ACCENT if on else SUBTLE,
                               border_color=ACCENT if on else LINE,
                               fg_color=ACCENT_DIM if on else "transparent")
        sw = getattr(self, "sw_ontop", None)     # Settings mirrors the pin
        if sw is not None and bool(sw.get()) != on:
            sw.select() if on else sw.deselect()

    def _run_clicked(self):
        """The header button. The Start and Stop keys skip this."""
        if self.calibrating and not self.running:
            return              # the Start key is ignored during setup too
        now = time.monotonic()
        if now - self._run_clicked_at < RUN_CLICK_GAP:
            # A double-click (or an auto-clicker) used to start and stop the
            # run at once - 40 times in 4 seconds in one real log.
            return
        self._run_clicked_at = now
        self.toggle_run()
        if not self._can_start():
            self._show_page("weapons")
            self._toast("Set up your weapons first · three hovers in the "
                        "weapon picker", "warn")

    # ---- fades ----
    def _tween(self, key, apply, a, b, ms=120, steps=6, fresh=False):
        """Fade a colour from a to b in a few steps, calling apply(colour)
        each time. A new fade on the same key replaces the old one and starts
        from wherever that had got to (fresh=True starts over at a)."""
        job = self._tweens.pop(key, None)
        if job:
            try:
                self.after_cancel(job[0])
            except Exception:
                pass
            if not fresh:
                a = job[1]
        if a == b or steps < 2 or not self._motion():
            try:
                apply(b)
            except Exception:
                pass
            return
        gap = max(10, ms // steps)

        def step(i):
            c = blend(a, b, i / steps)
            try:
                apply(c)
            except Exception:
                self._tweens.pop(key, None)
                return
            if i >= steps:
                self._tweens.pop(key, None)
                return
            self._tweens[key] = (self.after(gap, step, i + 1), c)
        step(1)

    def _bump(self, lbl):
        """A counter that just went up flashes light blue, then settles."""
        end = TEXT if self.running else SUBTLE
        self._tween("bump:%d" % id(lbl),
                    lambda c: lbl.configure(text_color=c), ACCENT_SOFT, end,
                    ms=600, steps=12, fresh=True)

    # ---- toasts: one small note at a time, bottom-right, inside the window
    # (never a Windows pop-up: those stay for _notify and the update ask) ----
    # colour NAMES: looked up when shown, so a theme reaches them
    TOAST_KINDS = {"ok": ("✓", "GREEN"), "info": ("●", "ACCENT"),
                   "warn": ("!", "AMBER"), "err": ("×", "RED")}

    def _build_toast(self):
        t = ctk.CTkFrame(self, fg_color=CARD_HI, corner_radius=12,
                         border_width=1, border_color=LINE)
        row = ctk.CTkFrame(t, fg_color="transparent")
        row.pack(padx=(14, 16), pady=10)
        self._toast_glyph = ctk.CTkLabel(row, text="", width=16, height=18,
                                         font=self.F(12, family=self._fam_sym))
        self._toast_glyph.pack(side="left")
        self._toast_text = ctk.CTkLabel(row, text="", text_color=TEXT,
                                        font=self.F(12), height=18,
                                        anchor="w", justify="left",
                                        wraplength=380)
        self._toast_text.pack(side="left", padx=(8, 0))
        self._toast_act = ctk.CTkLabel(row, text="", text_color=ACCENT,
                                       font=self.F(12, semi=True), height=18,
                                       cursor="hand2")
        self._toast_act.bind("<Button-1>", lambda _e: self._toast_action())
        for w in (t, row, self._toast_glyph, self._toast_text):
            w.bind("<Button-1>", lambda _e: self._toast_hide(), add="+")
        self._toast_w = t
        self._toast_fn = None
        self._toast_anim = None

    TOAST_MS = 3200
    SCREEN_TOAST_MS = 6200      # the screen notes at open stay 3 s longer

    def _toast(self, text, kind="info", action=None, pic=None, ms=None):
        """Show a note for 3.2 s (or ms). A new one replaces the one showing.
        action = (label, function) adds a link to it; pic = a CTkImage shown
        in place of the glyph."""
        try:
            glyph, colour = self.TOAST_KINDS.get(kind,
                                                 self.TOAST_KINDS["info"])
            colour = globals()[colour]
            if pic is not None:
                self._toast_glyph.configure(text="", image=pic)
            else:
                self._toast_glyph.configure(text=glyph, text_color=colour,
                                            image=None)
                self._toast_glyph._label.configure(image="")
            self._toast_text.configure(text=text)
            if action:
                label, self._toast_fn = action
                self._toast_act.configure(text=label + "  ›")
                if not self._toast_act.winfo_manager():
                    self._toast_act.pack(side="left", padx=(14, 0))
            else:
                self._toast_fn = None
                self._toast_act.pack_forget()
            for job in (self._toast_job, self._toast_anim):
                if job:
                    self.after_cancel(job)
            self._toast_anim = None
            showing = bool(self._toast_w.winfo_manager())
            self._toast_slide(0 if showing or not self._motion() else 1)
            self._toast_job = self.after(ms or self.TOAST_MS,
                                         self._toast_hide)
        except Exception:
            pass

    def _toast_slide(self, i, steps=5):
        """Rises 12px into place over a few frames (i=0: straight there)."""
        self._toast_anim = None
        e = 1.0 if not i else 1 - (1 - min(i, steps) / steps) ** 3
        try:
            self._toast_w.place(relx=1.0, rely=1.0, anchor="se", x=-20,
                                y=-16 + 12 * (1 - e))
            self._toast_w.lift()
        except Exception:
            return
        if i and i < steps:
            self._toast_anim = self.after(16, self._toast_slide, i + 1)

    def _toast_hide(self):
        for job in (self._toast_job, self._toast_anim):
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self._toast_job = self._toast_anim = None
        try:
            self._toast_w.place_forget()
        except Exception:
            pass

    def _toast_action(self):
        fn = self._toast_fn
        self._toast_hide()
        if fn:
            fn()

    def _toast_from_log(self, msg):
        """The few log lines that deserve a toast. A run's own lines never
        do - the card and the feed already say those."""
        text = str(msg)
        if text == "calibration saved":
            self._toast("Weapons set up · press Start with Rivals open", "ok")
        elif text.startswith("saved the way back"):
            self._toast("Way back saved · it's used from the next reconnect",
                        "ok")
        elif text == "stop the macro first":
            self._toast("Stop the macro first, then try that again", "warn")
        elif text.startswith("NOTE: those two points are almost the same spot"):
            # comes straight after "calibration saved" and replaces its toast
            self._toast("Same spot twice · redo setup and hover the Grenade "
                        "Launcher", "warn", ("Redo", self.calibrate))

    # ---- the narrow rail ----
    def _root_configured(self, e):
        """The window was resized or moved (children's events are ignored)."""
        if e.widget is not self or not self.winfo_ismapped():
            return
        try:
            s = ctk.ScalingTracker.get_window_scaling(self)
        except Exception:
            s = 1.0
        self._layout_for(e.width / s, e.height / s)
        self._queue_window_save()

    def _layout_for(self, w, h):
        """Under 830 across the sidebar folds to a 56px rail of icons; from
        850 it opens again (in between it stays as it is, so dragging the
        edge doesn't make it flicker). Ctrl+B can pin either. Under 520 high
        the sidebar's footer goes, so the nav keeps its room."""
        if w < 100 or h < 100:
            return
        self._win_w, self._win_h = w, h
        rail = self._auto_rail(w)
        pref = self.settings.get("sidebar", "auto")
        if pref == "rail":
            rail = True
        elif pref == "full":
            # the pinned full sidebar only where it fits; under 800 the
            # header and tiles would clip
            rail = w < 800
        self._set_rail(rail)
        self._show_foot(not rail and h >= 520)

    def _auto_rail(self, w):
        return self._rail if 830 <= w < 850 else w < 830

    def _set_rail(self, rail):
        if rail == self._rail:
            return
        self._rail = rail
        self._rail_tip(None)
        self.sidebar.configure(width=56 if rail else 220)
        for w, pad in self._brand_words:
            if rail:
                w.pack_forget()
            else:
                w.pack(side="left", **pad)
        self._brand.pack(fill="x", padx=18 if rail else 20)
        for head, line, first in self._nav_heads:
            if rail:
                head.pack_forget()
                if line is not None:
                    line.pack(fill="x", padx=16, pady=(7, 6), before=first)
            else:
                if line is not None:
                    line.pack_forget()
                head.pack(fill="x", padx=22, pady=(0 if line is None else 8,
                                                   4), before=first)
        for n in self._nav.values():
            n["row"].pack(fill="x", padx=8 if rail else 10, pady=1)
            n["icon"].pack(side="left", padx=(10 if rail else 12, 0))
            if rail:
                n["label"].pack_forget()
            else:
                n["label"].pack(side="left", padx=(10, 0))
            n["badge"] = None                  # re-placed for the new shape
        self._paint_badges()
        self._slide_indicator(False)

    def _show_foot(self, show):
        """The sidebar footer (screen line / update link). Hidden as a whole
        - lnk_update keeps its own packed-or-not state inside it."""
        if show == self._foot_shown:
            return
        self._foot_shown = show
        if show:
            self._side_foot.pack(side="bottom", fill="x",
                                 before=self._nav_frame)
        else:
            self._side_foot.pack_forget()

    def _build_rail_tip(self):
        """The rail's page names: a small frame inside the window (never a
        Toplevel, so it can't take focus), shown after 400 ms of hover."""
        tip = ctk.CTkFrame(self, fg_color=CARD_HI, corner_radius=8,
                           border_width=1, border_color=LINE)
        self._tip_lbl = ctk.CTkLabel(tip, text="", text_color=TEXT,
                                     font=self.F(12), height=18)
        self._tip_lbl.pack(padx=10, pady=4)
        self._tip = tip

    def _rail_tip(self, key):
        if self._tip_job:
            try:
                self.after_cancel(self._tip_job)
            except Exception:
                pass
            self._tip_job = None
        if key is None or not self._rail:
            self._tip.place_forget()
            return
        self._tip_job = self.after(400, lambda: self._rail_tip_show(key))

    def _rail_tip_show(self, key):
        self._tip_job = None
        n = self._nav.get(key)
        if not n or not self._rail or not n["hover"]:
            return
        try:
            s = ctk.ScalingTracker.get_widget_scaling(self)
            row = n["row"]
            x = (row.winfo_rootx() - self.winfo_rootx()
                 + row.winfo_width()) / s + 10
            y = (row.winfo_rooty() - self.winfo_rooty()
                 + row.winfo_height() / 2) / s
            text = self.PAGE_INFO[key][0]
            if key == "activity" and self._unread:
                text += f" · {self._unread} new"
            self._tip_lbl.configure(text=text)
            self._tip.place(x=x, y=y, anchor="w")
            self._tip.lift()
        except Exception:
            pass

    # ---- sidebar badges ----
    def _paint_badges(self):
        """Activity: unread count. Log: red dot after an error line. Weapons:
        amber dot until set up. Discord: On. About: dot when an update is
        out. In the rail every badge is a dot on the icon."""
        nav = getattr(self, "_nav", None)
        if not nav:
            return
        want = {}
        if self._unread:
            want["activity"] = ("9+" if self._unread > 9 else
                                str(self._unread), ACCENT_DIM, ACCENT)
        if self._log_alert:
            want["log"] = (None, None, RED)
        try:
            if not self._can_start():
                want["weapons"] = (None, None, AMBER)
        except Exception:
            pass
        wh = self.settings.get("webhook")
        if (isinstance(wh, dict) and wh.get("enabled") is True
                and normalize_hook(wh.get("url"))):
            want["discord"] = ("On", GREEN_DIM, GREEN)
        if getattr(self, "_update_info", None):
            want["about"] = (None, None, ACCENT)
        for key, n in nav.items():
            b = want.get(key)
            sig = (b, self._rail)
            if n["badge"] == sig:
                continue
            n["badge"] = sig
            pill, dot = n["pill"], n["dot"]
            try:
                if b is None:
                    pill.place_forget()
                    dot.place_forget()
                    continue
                text, fill, colour = b
                if text is None or self._rail:
                    pill.place_forget()
                    dot.configure(fg_color=colour)
                    if self._rail:
                        dot.place(relx=0, rely=0, x=27, y=6, anchor="nw")
                    else:
                        dot.place(relx=1.0, x=-14, rely=0.5, y=0, anchor="e")
                else:
                    dot.place_forget()
                    pill.configure(text=text, fg_color=fill, text_color=colour)
                    pill.place(relx=1.0, x=-8, rely=0.5, y=0, anchor="e")
            except Exception:
                pass

    # ---- keyboard: all inside the window. Start and Stop (F1/F2 unless
    # ---- changed in Settings) are the only global keys ----
    def _bind_keys(self):
        order = list(self.PAGE_INFO)
        for i, key in enumerate(order[:10], start=1):       # the 10th is Ctrl+0
            self.bind(f"<Control-Key-{i % 10}>",
                      lambda _e, k=key: self._key_page(k))
        self.bind("<Control-Tab>", lambda _e: self._key_cycle(1))
        for seq in ("<Control-Shift-Tab>", "<Control-ISO_Left_Tab>"):
            try:
                self.bind(seq, lambda _e: self._key_cycle(-1))
            except tk.TclError:
                pass
        for k in ("t", "T"):
            self.bind(f"<Control-{k}>", self._key_pin)
        for k in ("f", "F"):
            self.bind(f"<Control-{k}>", self._key_find)
        for k in ("b", "B"):
            self.bind(f"<Control-{k}>", self._key_sidebar)
        self.bind("<Escape>", self._key_escape)
        # Tk's Entry class binds Ctrl+T to "swap the last two characters"
        # and runs before the root binding, so a focused text box would
        # turn 0.82 into 0.28. A binding on the entry itself runs first
        # and its "break" stops both the class and the root binding.
        for e in (self.e_log, self.e_thresh, self.e_hook, self.e_uid,
                  self.e_chat["start"], self.e_chat["rejoin"]):
            for k in ("t", "T"):
                e._entry.bind(f"<Control-{k}>", self._key_pin)

    def _key_page(self, key):
        self._show_page(key)
        return "break"

    def _key_cycle(self, step):
        order = list(self.PAGE_INFO)
        at = order.index(self._page) if self._page in order else 0
        self._show_page(order[(at + step) % len(order)])
        return "break"

    def _key_pin(self, _e=None):
        self._toggle_pin()
        return "break"

    def _key_find(self, _e=None):
        self._show_page("log")
        try:
            self.e_log.focus_set()
            self.e_log._entry.select_range(0, "end")
        except Exception:
            pass
        return "break"

    def _key_sidebar(self, _e=None):
        """Ctrl+B: the other sidebar. Pinned in settings - unless that's what
        this width would pick anyway, then back to automatic."""
        rail = not self._rail
        auto = self._auto_rail(self._win_w)
        self.settings["sidebar"] = ("auto" if rail == auto
                                    else "rail" if rail else "full")
        save_settings(self.settings)
        self._layout_for(self._win_w, self._win_h)
        return "break"

    def _key_escape(self, _e=None):
        self._toast_hide()
        self._rail_tip(None)
        try:
            if (self._page == "log" and self.e_log.get()
                    and self.focus_get() is self.e_log._entry):
                self.e_log.delete(0, "end")
                self._log_query_changed()
        except Exception:
            pass
        if self._reset_armed:
            self._disarm_reset()

    # ---- remember the window and page ----
    def _queue_window_save(self):
        """Saved a second after the last move, resize or page change."""
        if self.settings.get("remember", True) is False:
            return
        if self._win_save:
            try:
                self.after_cancel(self._win_save)
            except Exception:
                pass
        self._win_save = self.after(1000, self._save_window)

    def _save_window(self):
        self._win_save = None
        try:
            s = self.settings
            if s.get("remember", True) is False:
                return
            st = self.state()
            if st in ("iconic", "withdrawn"):
                return
            changed = False
            zoomed = st == "zoomed"
            if bool(s.get("zoomed")) != zoomed:
                s["zoomed"] = zoomed
                changed = True
            if not zoomed:               # keep the size it un-maximises to
                m = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)",
                                 self.geometry())
                if m:
                    win = dict(zip(("w", "h", "x", "y"),
                                   (int(g) for g in m.groups())))
                    if win != s.get("window"):
                        s["window"] = win
                        changed = True
            if self._page_pref and s.get("page") != self._page_pref:
                s["page"] = self._page_pref
                changed = True
            if changed:
                save_settings(s)
        except Exception:
            pass

    # ---- pages ----
    def _scroll_page(self, page):
        """A scrolling page: a CTkScrollableFrame INSIDE the plain page
        frame (raising a scrollable frame itself does not work)."""
        sf = ctk.CTkScrollableFrame(page, fg_color="transparent",
                                    scrollbar_button_color=LINE,
                                    scrollbar_button_hover_color=MUTED)
        sf.pack(fill="both", expand=True, padx=(14, 4), pady=(0, 8))
        # CTk always shows the scrollbar. Keep its width (the cards stay in
        # line with the header) but paint it away while everything fits.
        shown = [True]

        def fit():
            try:
                need = sf._parent_canvas.yview() != (0.0, 1.0)
                if need != shown[0]:
                    shown[0] = need
                    sf.configure(
                        scrollbar_button_color=LINE if need else BG,
                        scrollbar_button_hover_color=MUTED if need else BG)
            except Exception:
                pass

        def later(_e=None):
            try:
                self.after_idle(fit)
            except Exception:
                pass
        sf.bind("<Configure>", later, add="+")
        sf._parent_canvas.bind("<Configure>", later, add="+")
        later()
        return sf

    def _build_home(self, page):
        """Fixed size, no scrolling: the status card, four tiles, then recent
        activity beside the setup summary."""
        body = ctk.CTkFrame(page, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(2, weight=1)
        self._home = body
        self._build_hero(body)
        self._build_tiles(body)
        self._build_home_low(body)
        # until setup is done Home points at the Weapons page instead
        self.cta = self._card(body)
        self._sheen(self.cta)
        inner = ctk.CTkFrame(self.cta, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=18)
        ctk.CTkLabel(inner, text="Set up your weapons", text_color=TEXT,
                     font=self.F(18, semi=True), height=24, anchor="w"
                     ).pack(fill="x")
        cta_text = ctk.CTkLabel(
            inner, text=("Three hovers in the weapon picker, about 30 "
                         "seconds. Start works once that's done."),
            text_color=SUBTLE, font=self.F(12), anchor="w", justify="left",
            wraplength=600, height=18)
        cta_text.pack(fill="x", pady=(4, 0))
        self._rewrap_on(inner, (cta_text,))
        ctk.CTkButton(inner, text="Go to Weapons  ›", width=180,
                      height=40, corner_radius=12, fg_color=ACCENT,
                      hover_color=ACCENT_SOFT, text_color=INK,
                      font=self.F(13, semi=True),
                      command=lambda: self._show_page("weapons")
                      ).pack(anchor="w", pady=(14, 0))

    def _build_weapons_page(self, page):
        """Card A: the setup guide while setting up (or not set up yet), a
        summary with Redo once it's done. Card B: DETECTION."""
        sf = self._scroll_page(page)
        self._weap_scroll = sf
        self._build_weapons_ready(sf)
        self._build_guide(sf)
        self._build_detection(sf)

    def _build_log(self, page):
        wrap = ctk.CTkFrame(page, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=20, pady=16)
        # packed first, from the bottom, so a short window squeezes the text
        foot = ctk.CTkFrame(wrap, fg_color="transparent")
        foot.pack(side="bottom", fill="x", pady=(10, 0))
        self.lbl_log_count = ctk.CTkLabel(foot, text="", text_color=MUTED,
                                          font=self.F(11), height=16)
        self.lbl_log_count.pack(side="left")
        self.btn_log_bug = self._ghost(foot, "Report a bug", self._report_bug)
        self.btn_log_bug.configure(width=104, height=28)
        self.btn_log_bug.pack(side="right")
        self.btn_log_open = self._ghost(foot, "Open log.txt", self._open_log)
        self.btn_log_open.configure(width=104, height=28)
        self.btn_log_open.pack(side="right", padx=(0, 8))
        self.btn_log_copy = self._ghost(foot, "Copy", self._copy_log)
        self.btn_log_copy.configure(width=72, height=28)
        self.btn_log_copy.pack(side="right", padx=(0, 8))
        self.sw_follow = ctk.CTkSwitch(
            foot, text="Follow", width=40, switch_width=30, switch_height=16,
            progress_color=ACCENT, fg_color=LINE, button_color=TEXT,
            button_hover_color=ACCENT_SOFT, text_color=SUBTLE,
            font=self.F(12), command=self._follow_switched)
        self.sw_follow.select()
        self.sw_follow.pack(side="right", padx=(0, 14))

        bar = ctk.CTkFrame(wrap, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 10))
        self.seg_log = self._segmented(bar, ["All", "Problems"],
                                       self._set_log_mode)
        self.seg_log.pack(side="right", padx=(10, 0))
        self.e_log = ctk.CTkEntry(bar, height=28, corner_radius=8,
                                  border_width=1, border_color=LINE,
                                  fg_color=PANEL, text_color=TEXT,
                                  placeholder_text="Filter lines…",
                                  placeholder_text_color=MUTED,
                                  font=self.F(12))
        self.e_log.pack(side="left", fill="x", expand=True)
        self.e_log.bind("<KeyRelease>", self._log_query_changed, add="+")

        box = ctk.CTkFrame(wrap, fg_color=PANEL, corner_radius=14,
                           border_width=1, border_color=LINE)
        box.pack(fill="both", expand=True)
        # the raw log - every line, timestamped, for bug reports
        self.txt = ctk.CTkTextbox(box, fg_color=PANEL, text_color=tint("#c3cfdd"),
                                  border_width=0, wrap="word",
                                  font=ctk.CTkFont(family="Consolas", size=11),
                                  scrollbar_button_color=LINE,
                                  scrollbar_button_hover_color=MUTED)
        self.txt.tag_config("ts", foreground=MUTED)
        self.txt.tag_config("top", foreground=tint("#d5e0ec"))
        self.txt.tag_config("sub", foreground=SUBTLE)
        # made after the tags above, so they win over them
        tb = self.txt._textbox
        tb.tag_configure("warn", foreground=AMBER)
        tb.tag_configure("err", foreground=RED)
        tb.tag_configure("hit", background=ACCENT_DIM, foreground=ACCENT_SOFT)
        tb.tag_configure("hide", elide=True)
        self.txt.configure(state="disabled")
        self.txt.pack(fill="both", expand=True, padx=8, pady=6)
        self._paint_log_count()

    # What the Log page colours (and its Problems view keeps): whatever the
    # feed and the card already show red or amber, plus a few plain words.
    # Read from the rule tables, never copied - a copy of a needle here would
    # let test_ui_rules find it even after the real log line was reworded.
    LOG_ERR_WORDS = ("failed", "Discord says")
    LOG_WARN_WORDS = ("couldn't", "could not", "NOTE:", "timed out",
                      "cancelled", "heads up", "not reopening")

    def _log_class(self, text):
        for rows in (self.FEED_RULES, self.STATUS_RULES):
            for row in rows:
                if row[0] in text:
                    if row[3] == "RED":
                        return "err"
                    if row[3] == "AMBER":
                        return "warn"
                    break
        if any(w in text for w in self.LOG_ERR_WORDS):
            return "err"
        if any(w in text for w in self.LOG_WARN_WORDS):
            return "warn"
        return None

    def _log_visible(self, text):
        if self._log_mode == "Problems" and not self._log_class(text):
            return False
        q = self._log_query
        return not q or q in text.lower()

    def _log_refilter(self):
        """Hide the lines the filter leaves out and mark what matched."""
        try:
            tb = self.txt._textbox
            tb.tag_remove("hide", "1.0", "end")
            tb.tag_remove("hit", "1.0", "end")
            last = int(tb.index("end-1c").split(".")[0])
            q = self._log_query
            shown = 0
            for n in range(1, last):
                line = tb.get(f"{n}.0", f"{n}.end")
                if not self._log_visible(line[10:]):
                    tb.tag_add("hide", f"{n}.0", f"{n + 1}.0")
                    continue
                shown += 1
                if q:
                    low, at = line.lower(), 10
                    while True:
                        at = low.find(q, at)
                        if at < 0:
                            break
                        tb.tag_add("hit", f"{n}.{at}", f"{n}.{at + len(q)}")
                        at += len(q)
            self._log_shown = shown
            if self._page == "log" and self._log_follow:
                tb.see("end")
        except Exception:
            pass
        self._paint_log_count()

    def _paint_log_count(self):
        try:
            total = int(self.txt._textbox.index("end-1c").split(".")[0]) - 1
            if not self._log_query and self._log_mode == "All":
                self._log_shown = total
                text = f"{total} line{'s' if total != 1 else ''}"
            else:
                text = f"{self._log_shown} of {total} lines"
            self.lbl_log_count.configure(text=text)
        except Exception:
            pass

    def _log_query_changed(self, _e=None):
        q = self.e_log.get().strip().lower()
        if q == self._log_query:
            return
        self._log_query = q
        # typing fast refilters once, after the last key
        if getattr(self, "_log_after", None):
            self.after_cancel(self._log_after)
        self._log_after = self.after(150, self._log_refilter)

    def _set_log_mode(self, value):
        if value != self._log_mode:
            self._log_mode = value
            self._log_refilter()

    def _follow_switched(self):
        self._log_follow = bool(self.sw_follow.get())
        if self._log_follow:
            self.txt.see("end")

    def _copy_log(self):
        """The lines showing now, to the clipboard."""
        try:
            tb = self.txt._textbox
            last = int(tb.index("end-1c").split(".")[0])
            lines = [tb.get(f"{n}.0", f"{n}.end") for n in range(1, last)
                     if "hide" not in tb.tag_names(f"{n}.0")]
            self.clipboard_clear()
            self.clipboard_append("\n".join(lines))
            self.btn_log_copy.configure(text="Copied")
            self.after(1500, lambda: self.btn_log_copy.configure(text="Copy"))
            self._toast(f"Copied {len(lines)} line"
                        f"{'s' if len(lines) != 1 else ''} to the clipboard",
                        "ok")
        except Exception as exc:
            self.log(f"could not copy the log: {exc}")

    def _open_log(self):
        try:
            os.startfile(LOG_PATH)
        except Exception as exc:
            self.log(f"could not open log.txt: {exc}")

    def _bug_info(self):
        """What a bug report needs first: the version, Windows, the screen
        and its scaling (the usual reason a spot is missed) and Roblox."""
        sw, sh = screen_size()
        try:
            screens = int(_user32.GetSystemMetrics(80))     # SM_CMONITORS
        except Exception:
            screens = 1
        h = roblox_hwnd()
        full = roblox_fullscreen(h) if h else None
        return [
            f"GlassMacro {APP_VER}"
            + ("" if getattr(sys, "frozen", False) else " (from source)"),
            windows_name(),
            f"Screen {sw}x{sh} at {display_scaling()}% scaling"
            + (f", {screens} screens" if screens > 1 else ""),
            "Roblox " + ("not open" if not h else "fullscreen" if full
                         else "windowed" if full is False else "open"),
            "Weapon setup " + ("saved" if os.path.exists(CAL_PATH)
                               else "not done"),
        ]

    def _report_bug(self):
        """Copy what a bug report needs (the info above and the end of the
        log, with the Windows user name taken out) and open a new issue on
        GitHub to paste it into. The app sends nothing itself: the user sees
        all of it before posting."""
        copied = False
        try:
            tail = log_tail()
            text = "\n".join(self._bug_info() + [""] + (
                [f"Last {len(tail)} lines of log.txt:", *tail] if tail
                else ["log.txt is empty"]))
            self.clipboard_clear()
            self.clipboard_append("```\n" + scrub_private(text) + "\n```")
            copied = True
        except Exception as exc:
            self.log(f"could not copy the bug report info: {exc}")
        import urllib.parse
        body = ("**What happened?**\n\n\n"
                "**What did you expect to happen?**\n\n\n"
                "**Info and log**\n"
                + ("GlassMacro copied them for you: click here and press "
                   "Ctrl+V\n\n" if copied else
                   "Copy them from GlassMacro's Log page and paste them "
                   "here\n\n"))
        url = ISSUES_NEW_URL + "?" + urllib.parse.urlencode(
            {"title": "Bug: ", "body": body})
        try:
            os.startfile(url)
        except Exception as exc:
            self.log(f"could not open GitHub: {exc}")
            self._toast("Couldn't open GitHub · " + (
                "your info and log are copied" if copied
                else "see the Log page"), "warn")
            return
        self._toast("Copied your info and log · paste them into the bug "
                    "report with Ctrl+V" if copied else
                    "Opened a bug report on GitHub", "ok" if copied
                    else "info", ms=5000)

    # ---- the status card ----
    def _card(self, parent, **kw):
        opts = dict(fg_color=CARD, corner_radius=16, border_width=1,
                    border_color=LINE)
        opts.update(kw)
        return ctk.CTkFrame(parent, **opts)

    def _sheen(self, card):
        """A 1px lighter line along the card's top edge - the glass edge."""
        # plain Tk: CustomTkinter will not size a widget from place()
        line = tk.Frame(card, height=1, bg=SHEEN, bd=0, highlightthickness=0)
        line.place(x=self._px(18), y=self._px(1), relwidth=1.0,
                   width=-self._px(36))

    def _build_hero(self, parent):
        """The status card, 148 high: what it's doing on the left, the
        playtime well on the right."""
        self.hero = self._card(parent, height=148)
        self.hero.grid_propagate(False)
        self.hero.pack_propagate(False)
        self._sheen(self.hero)
        self.hero.grid_columnconfigure(0, weight=3, uniform="h")
        self.hero.grid_columnconfigure(1, weight=2, uniform="h")
        self.hero.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(self.hero, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(18, 8), pady=(18, 14))
        top = ctk.CTkFrame(left, fg_color="transparent")
        top.pack(fill="x")
        d = self._px(16)
        self.dotc = tk.Canvas(top, width=d, height=d, bg=CARD,
                              highlightthickness=0, bd=0)
        self.dotc.pack(side="left", padx=(0, 10))
        c = d / 2
        self._halo = self.dotc.create_oval(c, c, c, c, fill=CARD, outline="")
        r = self._px(4)
        self._core = self.dotc.create_oval(c - r, c - r, c + r, c + r,
                                           fill=MUTED, outline="")
        self.lbl_state = ctk.CTkLabel(top, text="Ready", text_color=TEXT,
                                      font=self.F(20, semi=True), anchor="w",
                                      height=28)
        self.lbl_state.pack(side="left")
        self.lbl_since = ctk.CTkLabel(left, text="", text_color=MUTED,
                                      font=self.F(11), height=16, anchor="w")
        self.lbl_since.pack(side="bottom", fill="x", padx=(26, 0))
        self.lbl_detail = ctk.CTkLabel(left, text="", text_color=SUBTLE,
                                       font=self.F(12), anchor="nw",
                                       justify="left", wraplength=380,
                                       height=18)
        self.lbl_detail.pack(fill="x", padx=(26, 0), pady=(4, 0))
        self._rewrap_on(left, (self.lbl_detail,), indent=26)

        well = ctk.CTkFrame(self.hero, fg_color=INSET, corner_radius=12,
                            border_width=1, border_color=HAIRLINE)
        well.grid(row=0, column=1, sticky="nsew", padx=(8, 14), pady=14)
        play = ctk.CTkFrame(well, fg_color="transparent")
        play.pack(fill="both", expand=True, padx=16, pady=(12, 10))
        self.lbl_play_cap = ctk.CTkLabel(play, text="PLAYTIME",
                                         text_color=MUTED, height=14,
                                         font=self.F(11, semi=True),
                                         anchor="w")
        self.lbl_play_cap.pack(fill="x")
        num = ctk.CTkFrame(play, fg_color="transparent")
        num.pack(fill="x", pady=(2, 0))
        self._num = []
        for i, (size, colour) in enumerate(((36, TEXT), (18, SUBTLE),
                                            (36, TEXT), (18, SUBTLE))):
            lbl = ctk.CTkLabel(num, text="", text_color=colour, height=44,
                               font=self.F(size, bold=size > 20),
                               anchor="sw")
            lbl.pack(side="left", anchor="s",
                     padx=(6 if i == 2 else 0, 0),
                     pady=(0, 6 if size < 20 else 0))
            self._num.append(lbl)
        self.bar_hour = ctk.CTkProgressBar(play, width=10, height=2,
                                           corner_radius=1,
                                           progress_color=ACCENT,
                                           fg_color=HAIRLINE)
        self.bar_hour.pack(fill="x", pady=(6, 0))
        self.bar_hour.set(0)
        self.lbl_play_sub = ctk.CTkLabel(play, text="", text_color=MUTED,
                                         font=self.F(11), anchor="w",
                                         height=16)
        self.lbl_play_sub.pack(fill="x", pady=(4, 0))

    def _build_tiles(self, parent):
        """LOADOUTS / REJOINS / RECOVERIES for this run, TODAY's playtime."""
        row = ctk.CTkFrame(parent, fg_color="transparent", height=76)
        row.grid_propagate(False)
        row.grid_rowconfigure(0, weight=1)
        self.tiles = row
        for i in range(4):
            row.grid_columnconfigure(i, weight=1, uniform="t")
        self.val_picks = self._tile(row, 0, "LOADOUTS")
        self.val_joins = self._tile(row, 1, "REJOINS")
        self.val_recov = self._tile(row, 2, "RECOVERIES")
        self.val_today = self._tile(row, 3, "TODAY")
        self.val_today.configure(text=self._today_text())
        # each tile opens the lifetime numbers on Stats
        for v in (self.val_picks, self.val_joins, self.val_recov,
                  self.val_today):
            card = v.master
            self._hoverable(card, "tile:%d" % id(card), CARD, CARD_HI,
                            lambda: self._show_page("stats"))

    def _hoverable(self, frame, key, rest, hot, command):
        """A frame that fades to `hot` under the mouse and runs command on a
        click, wherever on it (or its labels) the click lands."""
        def inside():
            x, y = self.winfo_pointerxy()
            fx, fy = frame.winfo_rootx(), frame.winfo_rooty()
            return (fx <= x < fx + frame.winfo_width()
                    and fy <= y < fy + frame.winfo_height())

        def enter(_e=None):
            self._tween(key, lambda c: frame.configure(fg_color=c), rest, hot)

        def leave(_e=None):
            if not inside():
                self._tween(key, lambda c: frame.configure(fg_color=c), hot,
                            rest)

        def click(_e=None):
            if inside():
                command()
        for w in [frame] + list(frame.winfo_children()):
            w.bind("<Enter>", enter, add="+")
            w.bind("<Leave>", leave, add="+")
            w.bind("<ButtonRelease-1>", click, add="+")
            try:
                w.configure(cursor="hand2")
            except Exception:
                pass

    def _tile(self, parent, col, caption, value="0", size=22, span_=1,
              row=0, height=1, sub=None, bold=False):
        """A number tile in a 4-column grid. With sub, the value label gets
        a .sub label under it."""
        card = self._card(parent, corner_radius=14, height=height)
        card.grid(row=row, column=col, columnspan=span_, sticky="nsew",
                  padx=(0 if col == 0 else 6, 0 if col + span_ >= 4 else 6),
                  pady=(0 if row == 0 else 12, 0))
        card.pack_propagate(False)
        ctk.CTkLabel(card, text=caption, text_color=MUTED, height=14,
                     font=self.F(11, semi=True), anchor="w"
                     ).pack(fill="x", padx=16, pady=(13, 0))
        v = ctk.CTkLabel(card, text=value, text_color=TEXT,
                         height=max(30, size + 10), anchor="w",
                         font=self.F(size, semi=not bold, bold=bold))
        v.pack(fill="x", padx=16, pady=(4 if size < 30 else 0, 0))
        if sub is not None:
            v.sub = ctk.CTkLabel(card, text=sub, text_color=MUTED, height=14,
                                 font=self.F(11), anchor="w")
            v.sub.pack(fill="x", padx=16)
        return v

    def _today_text(self):
        """Today's playtime: what stats.json holds plus the second not yet
        added by the live tick."""
        try:
            secs = self._stats.get("days", {}).get(
                time.strftime("%Y-%m-%d"), 0)
            if self._live_run:
                secs += min(5.0, max(0.0, time.time() - self._flushed_at))
            return span(secs) if secs >= 60 else "0m"
        except Exception:
            return "0m"

    def _build_home_low(self, parent):
        """Recent activity (from the feed) beside the setup summary."""
        low = ctk.CTkFrame(parent, fg_color="transparent")
        low.grid_columnconfigure(0, weight=3, uniform="b")
        low.grid_columnconfigure(1, weight=2, uniform="b")
        low.grid_rowconfigure(0, weight=1)
        self.home_low = low

        recent = self._card(low, corner_radius=14, height=1)
        recent.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        recent.pack_propagate(False)
        head = ctk.CTkFrame(recent, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(13, 6))
        ctk.CTkLabel(head, text="RECENT ACTIVITY", text_color=MUTED,
                     height=14, font=self.F(11, semi=True)).pack(side="left")
        more = ctk.CTkLabel(head, text="See all ›", text_color=ACCENT,
                            height=14, font=self.F(11, semi=True),
                            cursor="hand2")
        more.pack(side="right")
        more.bind("<Button-1>", lambda _e: self._show_page("activity"))
        self._recent_rows = []
        for _ in range(6):
            r = ctk.CTkFrame(recent, fg_color="transparent", height=26)
            r.pack(fill="x", padx=16)
            r.pack_propagate(False)
            ts = ctk.CTkLabel(r, text="", text_color=MUTED, width=40,
                              anchor="w", font=self.F(11, family="Consolas"))
            ts.pack(side="left")
            gl = ctk.CTkLabel(r, text="", width=20, anchor="w",
                              font=self.F(11, family=self._fam_sym))
            gl.pack(side="left", padx=(4, 4))
            ti = ctk.CTkLabel(r, text="", text_color=TEXT, anchor="w",
                              font=self.F(12))
            ti.pack(side="left")
            ch = ctk.CTkLabel(r, text="", text_color=ACCENT_SOFT, anchor="w",
                              font=self.F(11, semi=True))
            ch.pack(side="left", padx=(8, 0))
            self._recent_rows.append((r, ts, gl, ti, ch))

        # setup at a glance; each row opens its page
        setup = self._card(low, corner_radius=14, height=1)
        setup.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        setup.pack_propagate(False)
        self.weap = setup
        ctk.CTkLabel(setup, text="SETUP", text_color=MUTED, height=14,
                     anchor="w", font=self.F(11, semi=True)
                     ).pack(fill="x", padx=16, pady=(13, 4))
        r1, self.weap_tile, self.lbl_weap, self.lbl_cal = self._setup_row(
            setup, "✓", GREEN_DIM, GREEN, "Weapons ready", "", "weapons")
        r2, self._ffa_tile, _t, self.lbl_ffa_home = self._setup_row(
            setup, "↺", ACCENT_DIM, ACCENT, "Way back", "Built in",
            "wayback")
        self._rewrap_on(setup, (self.lbl_cal, self.lbl_ffa_home), indent=74)
        self._paint_recent()

    def _setup_row(self, card, glyph, fill, colour, title, note, page):
        row = ctk.CTkFrame(card, fg_color="transparent", cursor="hand2")
        row.pack(fill="x", padx=16, pady=(6, 0))
        tile = ctk.CTkLabel(row, text=glyph, width=30, height=30,
                            corner_radius=9, fg_color=fill, text_color=colour,
                            font=self.F(13, family=self._fam_sym))
        tile.pack(side="left", anchor="n")
        txt = ctk.CTkFrame(row, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, padx=(12, 0))
        t = ctk.CTkLabel(txt, text=title, height=18, text_color=TEXT,
                         anchor="w", font=self.F(13, semi=True))
        t.pack(fill="x")
        n = ctk.CTkLabel(txt, text=note, text_color=SUBTLE, height=16,
                         font=self.F(11), anchor="w", justify="left",
                         wraplength=200)
        n.pack(fill="x")
        for w in (row, tile, txt, t, n):
            w.bind("<Button-1>", lambda _e, p=page: self._show_page(p),
                   add="+")
        return row, tile, t, n

    def _paint_recent(self):
        """Home's recent activity: the newest few feed rows, unfiltered."""
        try:
            items = self._feed_items[:len(self._recent_rows)]
            r, ts, gl, ti, ch = self._recent_rows[0]
            if not items and ts.winfo_manager():       # the empty line
                ts.pack_forget()
                gl.pack_forget()
            elif items and not ts.winfo_manager():
                ts.pack(side="left", before=ti)
                gl.pack(side="left", padx=(4, 4), before=ti)
            for i, (r, ts, gl, ti, ch) in enumerate(self._recent_rows):
                it = items[i] if i < len(items) else None
                if it:
                    ts.configure(text=it["ts"])
                    gl.configure(text=it["glyph"],
                                 text_color=globals()[it["colour"]])
                    ti.configure(text=it["title"], text_color=TEXT)
                    ch.configure(text=f"×{it['count']}"
                                 if it["count"] > 1 else "")
                else:
                    ts.configure(text="")
                    gl.configure(text="")
                    ch.configure(text="")
                    first = ("Nothing yet · press Start with Rivals open."
                             if self._ready() else
                             "Nothing yet · set up your weapons first.")
                    ti.configure(text=first if i == 0 and not items
                                 else "", text_color=MUTED)
        except Exception:
            pass

    # ---- the weapon setup guide (shown instead of the status card) ----
    STEPS = (
        ("The Random tile", "Top-left of the weapon grid."),
        ("The Grenade Launcher",
         "Hover the Grenade Launcher button itself."),
        ("Your first loadout slot", "The first slot along the top."),
    )

    def _build_guide(self, parent):
        self.guide = self._card(parent)
        self._sheen(self.guide)
        wrap = ctk.CTkFrame(self.guide, fg_color="transparent")
        wrap.pack(fill="x", padx=18, pady=18)
        # a big picture of the current step on the right when there's room;
        # in a narrow window each step row shows its own small one instead
        self._guide_wide = True
        self._preview = ctk.CTkFrame(wrap, fg_color=INSET, corner_radius=12,
                                     border_width=1, border_color=HAIRLINE)
        pv = ctk.CTkFrame(self._preview, fg_color="transparent")
        pv.pack(fill="both", expand=True, padx=14, pady=14)
        self.lbl_preview_cap = ctk.CTkLabel(pv, text="STEP 1 OF 3",
                                            text_color=MUTED, height=14,
                                            anchor="w",
                                            font=self.F(10, semi=True))
        self.lbl_preview_cap.pack(fill="x")
        k = self.PREVIEW_K
        self.pic_preview = tk.Canvas(pv, width=self._px(170 * k),
                                     height=self._px(92 * k), bg=INSET,
                                     highlightthickness=0, bd=0)
        self.pic_preview.pack(pady=(10, 0))
        self.lbl_preview = ctk.CTkLabel(pv, text="", text_color=TEXT,
                                        height=18, anchor="w",
                                        font=self.F(13, semi=True))
        self.lbl_preview.pack(fill="x", pady=(10, 0))
        self._keyed(ctk.CTkLabel(pv, text="", text_color=SUBTLE, height=16,
                                 anchor="w", font=self.F(11)),
                    "Hover it, press {setup}. Don't click.").pack(fill="x")
        self._preview.pack(side="right", fill="y", padx=(16, 0))
        body = ctk.CTkFrame(wrap, fg_color="transparent")
        body.pack(side="left", fill="both", expand=True)
        wrap.bind("<Configure>", self._guide_width, add="+")

        top = ctk.CTkFrame(body, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text="Set up your weapons", text_color=TEXT,
                     font=self.F(18, semi=True), height=24).pack(side="left")
        # with the AI this whole guide is optional: Start reads the picker
        self._keyed(ctk.CTkLabel(top, text="", text_color=ACCENT
                                 if ai_available() else MUTED,
                                 font=self.F(11), height=24),
                    "optional · {start} already uses the AI"
                    if ai_available() else "one time · about 30 seconds"
                    ).pack(side="right")
        self.lbl_intro = self._keyed(ctk.CTkLabel(
            body, text="", text_color=SUBTLE, font=self.F(12), anchor="w",
            justify="left", wraplength=470, height=18),
            "Open the weapon picker in Rivals, hover each thing below and "
            "press {setup}. Don't click.")
        self.lbl_intro.pack(fill="x", pady=(4, 0))
        self._guide_body = body

        # built once and shown or hidden as things change - fixing Windows
        # scaling with the app open must make the box go away
        self._warn_box = ctk.CTkFrame(body, fg_color=AMBER_DIM,
                                      corner_radius=10)
        self.lbl_warn = ctk.CTkLabel(self._warn_box, text="", text_color=AMBER,
                                     font=self.F(12), anchor="w",
                                     justify="left", wraplength=440,
                                     height=18)
        self.lbl_warn.pack(fill="x", padx=12, pady=8)
        self._rewrap_on(self._warn_box, (self.lbl_warn,), indent=24)

        prog = ctk.CTkFrame(body, fg_color="transparent")
        prog.pack(fill="x", pady=(14, 0))
        self._guide_prog = prog
        self._paint_guide_warning()
        self._segs = []
        for i in range(3):
            prog.grid_columnconfigure(i, weight=1, uniform="p")
            seg = ctk.CTkFrame(prog, width=1, height=4, corner_radius=2,
                               fg_color=LINE)
            seg.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 3,
                                                         0 if i == 2 else 3))
            self._segs.append(seg)

        self._step_rows = []
        for i, (title, note) in enumerate(self.STEPS):
            row = ctk.CTkFrame(body, corner_radius=12, border_width=1,
                               fg_color="transparent", border_color=HAIRLINE)
            row.pack(fill="x", pady=(10 if i == 0 else 8, 0))
            inner = ctk.CTkFrame(row, fg_color="transparent")
            inner.pack(fill="x", padx=12, pady=10)
            # a real circle - a CTkLabel with rounded corners came out as a
            # pill once its text padding was added
            badge = tk.Canvas(inner, width=self._px(26), height=self._px(26),
                              bg=CARD, highlightthickness=0, bd=0)
            badge.pack(side="left", anchor="n")
            txt = ctk.CTkFrame(inner, fg_color="transparent")
            txt.pack(side="left", fill="x", expand=True, padx=(10, 0),
                     anchor="n", pady=(3, 0))
            t = ctk.CTkLabel(txt, text=title, text_color=TEXT, height=18,
                             font=self.F(13, semi=True), anchor="w")
            t.pack(fill="x")
            n = ctk.CTkLabel(txt, text=note, text_color=SUBTLE, height=16,
                             font=self.F(11), anchor="w", justify="left",
                             wraplength=230)
            n.pack(fill="x")
            pic = tk.Canvas(inner, width=self._px(170), height=self._px(92),
                            bg=CARD, highlightthickness=0, bd=0)
            self._draw_picker(pic, i, CARD)
            self._step_rows.append({"row": row, "inner": inner,
                                    "badge": badge, "title": t, "note": n,
                                    "pic": pic, "txt": txt})

        self.lbl_guide = ctk.CTkLabel(body, text="", text_color=SUBTLE,
                                      font=self.F(12), anchor="w",
                                      justify="left", wraplength=440,
                                      height=18)
        self.lbl_guide.pack(fill="x", pady=(12, 0))
        # the quick way first: one press and it reads the picker itself
        pic = emoji_image("\u2728", 96)
        if pic is not None:
            tall = self._px(20)
            pic = ImageTk.PhotoImage(pic.resize(
                (max(1, round(tall * pic.width / pic.height)), tall),
                Image.LANCZOS))
        self._auto_pic = pic
        fam, size = self._tkfont(15, semi=True)
        self.btn_auto = BracketBar(
            body, self._auto_text(), self.auto_setup, self._px,
            (fam, size, "bold" if self._font_name else "normal"), image=pic)
        self.btn_auto.pack(fill="x", pady=(10, 0))
        # 1.3.1: under each button, what YOU do after pressing it
        self.lbl_auto_how = self._how_label(
            body, "Press it, then open the weapon picker in Rivals and press "
                  "{setup} \u00b7 the AI finds all 3 spots")
        self.btn_cal = ctk.CTkButton(
            body, text="I'm on the weapon picker · start setup",
            height=46, corner_radius=12, fg_color=ACCENT,
            hover_color=ACCENT_SOFT, text_color=INK,
            text_color_disabled=SUBTLE, font=self.F(14, semi=True),
            command=self.calibrate)
        self.btn_cal.pack(fill="x", pady=(10, 0))
        self.lbl_cal_how = self._how_label(
            body, "Weapon picker open first \u00b7 then do the 3 steps above, "
                  "pressing {setup} on each")
        self._rewrap_on(self._guide_body, (self.lbl_intro, self.lbl_guide,
                                           self.lbl_auto_how,
                                           self.lbl_cal_how))

    def _how_label(self, parent, template, anchor="center", pady=(5, 0)):
        """A small how-to line under a button whose job needs the player to
        do something in Rivals themselves. {setup} etc. follow the hotkeys."""
        lbl = self._keyed(ctk.CTkLabel(
            parent, text="", text_color=MUTED, font=self.F(11), height=16,
            anchor=anchor, justify="center" if anchor == "center" else "left"),
            template)
        lbl.pack(fill="x", pady=pady)
        return lbl

    PREVIEW_K = 1.35                # the guide's big picture, vs a row's

    def _guide_width(self, e):
        """Side picture at 600+ of inner width, per-row pictures under."""
        w = e.width / max(0.5, ctk.ScalingTracker.get_widget_scaling(self))
        wide = w >= 600
        if wide != self._guide_wide:
            self._guide_wide = wide
            self._paint_guide()

    def _rewrap(self, width_px, labels, indent=0):
        w = width_px / max(0.5, ctk.ScalingTracker.get_widget_scaling(self))
        for lbl in labels:
            lbl.configure(wraplength=max(120, int(w - indent - 6)))

    def _rewrap_on(self, frame, labels, indent=0):
        """Wrap text to the width it really has. A fixed wraplength wider
        than the label clips the end off instead of wrapping - at the 500px
        minimum that cut "Don't click." down to "Do". Bound on the frame's
        canvas, never on a label, whose width follows its own wrapping."""
        frame.bind("<Configure>",
                   lambda e: self._rewrap(e.width, labels, indent), add="+")

    def _draw_picker(self, cv, step, bg, k=1.0):
        """A tiny weapon picker with the thing to hover outlined, k times the
        170x92 row size.

        A drawing, not a screenshot - it only has to show WHERE, and it cannot
        go out of date the way a picture of the real menu would.
        """
        cv.delete("all")
        cv.configure(bg=bg)

        def p(n):
            return self._px(n * k)
        tile, bar, slot = tint("#22314a"), tint("#2f4260"), tint("#22314a")
        # the loadout slots along the top
        for i in range(4):
            x = p(8) + i * p(22)
            cv.create_rectangle(x, p(6), x + p(16), p(18), fill=slot,
                                outline="")
        # the weapon grid, each tile with its name bar under it
        for r in range(2):
            for c in range(5):
                x = p(8) + c * p(31)
                y = p(28) + r * p(32)
                cv.create_rectangle(x, y, x + p(25), y + p(20), fill=tile,
                                    outline="")
                cv.create_rectangle(x, y + p(23), x + p(25), y + p(27),
                                    fill=bar, outline="")
        if step == 0:                            # Random: top-left tile
            box = (p(6), p(26), p(35), p(50))
        elif step == 1:                          # the launcher's button
            x = p(8) + 2 * p(31)
            box = (x - p(2), p(26), x + p(27), p(28) + p(29))
        else:                                    # first loadout slot
            box = (p(6), p(4), p(26), p(20))
        cv.create_rectangle(*box, outline=ACCENT, width=p(2))
        if step == 2:
            # beside the first slot it would sit on the second one, so it
            # goes under the slot row instead
            bx, by = box[0] + p(2), box[3] + p(1)
        else:
            bx, by = box[2] + p(4), box[1] - p(2)
            bx = min(bx, p(170) - p(16))
            by = max(by, p(2))
        # a ring in the background colour lifts it off whatever it touches
        cv.create_oval(bx, by, bx + p(14), by + p(14), fill=ACCENT,
                       outline=bg, width=p(2))
        cv.create_text(bx + p(7), by + p(7), text=str(step + 1), fill=INK,
                       font=self._tkfont(round(9 * k), semi=True))

    # ---- the Weapons page once set up: what's saved, and Redo ----
    def _build_weapons_ready(self, parent):
        self.weap_ready = self._card(parent)
        self._sheen(self.weap_ready)
        inner = ctk.CTkFrame(self.weap_ready, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=(16, 0))
        # Home's setup card has weap_tile / lbl_weap / lbl_cal; these are
        # this page's own copies, painted by _show_cal alongside them
        self._wp_tile = ctk.CTkLabel(inner, text="✓", width=40, height=40,
                                     corner_radius=12, fg_color=GREEN_DIM,
                                     text_color=GREEN,
                                     font=self.F(16, family=self._fam_sym))
        self._wp_tile.pack(side="left")
        txt = ctk.CTkFrame(inner, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, padx=(14, 0))
        self._wp_title = ctk.CTkLabel(txt, text="Weapons ready", height=22,
                                      text_color=TEXT, anchor="w",
                                      font=self.F(15, semi=True))
        self._wp_title.pack(fill="x")
        self._wp_cal = ctk.CTkLabel(txt, text="", text_color=SUBTLE,
                                    height=16, font=self.F(12), anchor="w",
                                    justify="left", wraplength=360)
        self._wp_cal.pack(fill="x")
        # 1.3.1: the AI's own picture of the picker it read - packed by
        # _show_cal only when the AI made this setup and the picture is there
        self.lnk_ai_pic = ctk.CTkLabel(txt, text="See what the AI saw \u203a",
                                       text_color=ACCENT, height=18,
                                       font=self.F(11, semi=True),
                                       anchor="w", cursor="hand2")
        self.lnk_ai_pic.bind("<Button-1>", lambda _e: self._open_ai_picture())
        self.btn_redo = ctk.CTkButton(inner, text="Redo setup", width=104,
                                      height=34, corner_radius=10,
                                      fg_color="transparent", border_width=1,
                                      border_color=LINE,
                                      hover_color=CARD_HI, text_color=TEXT,
                                      font=self.F(12), command=self.calibrate)
        self.btn_redo.pack(side="right")
        self.btn_auto_redo = ctk.CTkButton(
            inner, text="Auto redo", width=96, height=34, corner_radius=10,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=CARD_HI, text_color=TEXT, font=self.F(12),
            command=self.auto_setup)
        self.btn_auto_redo.pack(side="right", padx=(0, 8))
        self._rewrap_on(inner, (self._wp_cal,), indent=290)
        # 1.3.1: what each button needs YOU to do once it's pressed
        how = ctk.CTkFrame(self.weap_ready, fg_color="transparent")
        how.pack(fill="x", padx=18, pady=(10, 14))
        self.lbl_wp_how = (
            self._how_label(how, "Auto redo \u00b7 press it, open the weapon "
                                 "picker in Rivals and press {setup}. The AI "
                                 "finds all 3 spots.", anchor="w", pady=0),
            self._how_label(how, "Redo setup \u00b7 by hand: press it, open "
                                 "the picker, then hover Random, the Grenade "
                                 "Launcher and loadout slot 1, pressing "
                                 "{setup} on each.",
                            anchor="w", pady=(2, 0)))
        self._rewrap_on(how, self.lbl_wp_how)

    # ---- activity: a readable feed, with the raw log one click away ----
    def _build_activity(self, page):
        self.act_page = ctk.CTkFrame(page, fg_color="transparent")
        self.act_page.pack(fill="both", expand=True, padx=20, pady=16)
        # packed first, from the bottom, so a short window squeezes the feed
        # rather than pushing this line off the end
        self.lbl_foot = ctk.CTkLabel(self.act_page,
                                     text="Newest first · every detail "
                                          "is on the Log page",
                                     text_color=MUTED, font=self.F(11),
                                     height=16)
        self.lbl_foot.pack(side="bottom", pady=(8, 0))
        bar = ctk.CTkFrame(self.act_page, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 10))
        self.seg_feed = self._segmented(bar, list(self.FEED_FILTERS),
                                        self._set_feed_filter)
        self.seg_feed.pack(side="left")
        self.lbl_feed_count = ctk.CTkLabel(bar, text="", text_color=MUTED,
                                           font=self.F(11), height=16)
        self.lbl_feed_count.pack(side="right")
        box = ctk.CTkFrame(self.act_page, fg_color=PANEL, corner_radius=14,
                           border_width=1, border_color=LINE)
        box.pack(fill="both", expand=True)
        self._act_box = box

        self.feed = ctk.CTkTextbox(box, fg_color=PANEL, text_color=TEXT,
                                   border_width=0, wrap="none",
                                   font=self.F(13), activate_scrollbars=True,
                                   scrollbar_button_color=LINE,
                                   scrollbar_button_hover_color=MUTED)
        self.feed.pack(fill="both", expand=True, padx=8, pady=6)
        tb = self.feed._textbox
        tb.configure(spacing1=self._px(7), spacing3=self._px(7),
                     tabs=(self._px(46), self._px(68)), cursor="arrow")
        tb.tag_configure("ts", foreground=MUTED,
                         font=self._tkfont(11, family="Consolas"))
        for name, colour in (("g_GREEN", GREEN), ("g_ACCENT", ACCENT),
                             ("g_AMBER", AMBER), ("g_RED", RED),
                             ("g_SUBTLE", SUBTLE)):
            tb.tag_configure(name, foreground=colour,
                             font=self._tkfont(11, family=self._fam_sym))
        tb.tag_configure("title", foreground=TEXT, font=self._tkfont(13))
        tb.tag_configure("sub", foreground=SUBTLE, font=self._tkfont(11))
        tb.tag_configure("chip", foreground=ACCENT_SOFT,
                         font=self._tkfont(11, semi=True))
        self.feed.configure(state="disabled")

        # empty state, laid over the feed until the first event
        self.empty = ctk.CTkFrame(box, fg_color=PANEL)
        self._empty_gem = tk.Canvas(self.empty, width=self._px(40),
                                    height=self._px(40), bg=PANEL,
                                    highlightthickness=0, bd=0)
        draw_gem(self._empty_gem, 0, 0, self._px(40), dim=True)
        self._empty_gem.pack(pady=(0, 10))
        self._empty_title = ctk.CTkLabel(self.empty, text="Nothing yet",
                                         text_color=TEXT, height=18,
                                         font=self.F(13, semi=True))
        self._empty_title.pack()
        self._empty_sub = ctk.CTkLabel(
            self.empty, text="Press Start with Rivals open. Events show up "
            "here.", text_color=SUBTLE, font=self.F(11), height=16)
        self._empty_sub.pack(pady=(2, 0))
        self.empty.place(relx=0.5, rely=0.46, anchor="center")
        box.bind("<Configure>", self._fit_empty, add="+")

    def _fit_empty(self, e):
        """In a short box (setup guide showing, small window) the gem would
        overlap the border - keep just the words."""
        small = e.height < self._px(150)
        shown = bool(self._empty_gem.winfo_manager())
        if small and shown:
            self._empty_gem.pack_forget()
        elif not small and not shown:
            self._empty_gem.pack(pady=(0, 10), before=self._empty_title)

    # Activity filters, by FEED_RULES key. Never saved: tests and people both
    # expect the newest row of everything on top when the app opens.
    FEED_FILTERS = {
        "All": None,
        "Loadouts": ("pick", "miss"),
        "Problems": ("err", "kicked", "reopen", "reopenstop", "frozen", "frozenstop",
                     "noin", "disc", "restart",
                     "nofs", "scaling", "screen", "needsetup", "updfail",
                     "pause"),
        "Setup": ("setup", "way", "needsetup", "screenok", "update",
                  "updated"),
    }

    def _segmented(self, parent, values, command):
        seg = ctk.CTkSegmentedButton(
            parent, values=values, command=command, height=28,
            corner_radius=8, font=self.F(12), fg_color=PANEL,
            selected_color=CARD_HI, selected_hover_color=CARD_HI,
            unselected_color=PANEL, unselected_hover_color=NAV_HOVER,
            text_color=TEXT, text_color_disabled=MUTED)
        seg.set(values[0])
        return seg

    def _set_feed_filter(self, value):
        if value not in self.FEED_FILTERS or value == self._feed_filter:
            return
        self._feed_filter = value
        self._feed_rebuild()

    def _feed_line(self, it):
        """One feed row as (text, tag) chunks - the same as _feed_add's."""
        parts = [(it["ts"] + "\t", "ts"),
                 (it["glyph"] + "\t", "g_" + it["colour"]),
                 (it["title"], "title")]
        if it["sub"]:
            parts.append(("   " + it["sub"], "sub"))
        if it["count"] > 1:
            parts.append((f"   ×{it['count']}", "chip"))
        parts.append(("\n", "title"))
        return parts

    def _feed_rebuild(self):
        """Redraw the feed from _feed_items for the current filter. The
        'All' view comes out exactly as _feed_add would have built it."""
        keys = self.FEED_FILTERS.get(self._feed_filter)
        tb = self.feed
        t = tb._textbox
        tb.configure(state="normal")
        t.delete("1.0", "end")
        for it in self._feed_items:
            if keys is None or it["key"] in keys:
                for chunk, tag in self._feed_line(it):
                    t.insert("end", chunk, tag)
        tb.configure(state="disabled")
        t.see("1.0")
        if keys is None:
            self._feed_rows = len(self._feed_items)
        self._paint_feed_empty()

    def _paint_feed_empty(self):
        """The 'Nothing yet' overlay whenever the view has no rows."""
        try:
            rows = int(self.feed._textbox.index("end-1c").split(".")[0]) - 1
            keys = self.FEED_FILTERS.get(self._feed_filter)
            n = len(self._feed_items) if keys is None else rows
            if keys is None:
                self.lbl_feed_count.configure(
                    text=f"{n} event{'s' if n != 1 else ''}" if n else "")
            else:
                self.lbl_feed_count.configure(
                    text=f"{rows} of {len(self._feed_items)}")
            if rows > 0:
                self.empty.place_forget()
                return
            if keys is None:
                self._empty_title.configure(text="Nothing yet")
                self._empty_sub.configure(text="Press Start with Rivals open. "
                                               "Events show up here.")
            else:
                self._empty_title.configure(text="Nothing here")
                self._empty_sub.configure(
                    text=f"No {self._feed_filter.lower()} events so far.")
            self.empty.place(relx=0.5, rely=0.46, anchor="center")
        except Exception:
            pass

    def _toggle_full_log(self):
        """1.0's 'Full log' link, still used by render_states.py: Log and
        Activity swap."""
        self._show_page("activity" if self._page == "log" else "log")

    # ---- settings: grouped cards ----
    def _build_settings(self, page):
        self.set_page = self._scroll_page(page)
        sp = self.set_page
        self._build_detect(sp)

        # saved since 1.1 - they used to reset to On at every launch
        self._group(sp, "WHILE IT RUNS")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        # No fullscreen switch any more: Roblox is ALWAYS kept fullscreen.
        # The built-in way into FFA was recorded fullscreen, and windowed every
        # click is off by the title bar - some buttons were simply missed.
        self.sw_reconnect = self._switch_row(
            card, "Reconnect automatically",
            "Clicks Reconnect, or restarts Roblox.", first=True,
            on=self.settings.get("auto_reconnect", True),
            command=lambda: self._switch_saved("auto_reconnect",
                                               "sw_reconnect"))
        self.sw_shots = self._switch_row(
            card, "Save screenshots",
            "Newest 40 of each, handy if a pick misses.",
            on=self.settings.get("save_shots", True),
            command=lambda: self._switch_saved("save_shots", "sw_shots"))

        self._group(sp, "WINDOW")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        self.sw_ontop = self._switch_row(
            card, "Keep on top while idle",
            "Same as the pin. Steps back while a run, setup or test is on.",
            first=True, on=bool(self.settings.get("on_top")),
            command=self._ontop_switched)
        self.sw_motion = self._switch_row(
            card, "Animations", "The shimmer and fades while it runs.",
            on=self.settings.get("motion", True),
            command=lambda: self._switch_saved("motion", "sw_motion"))
        self.sw_remember = self._switch_row(
            card, "Remember window and page",
            "Opens at the same size, place and page.",
            on=self.settings.get("remember", True),
            command=lambda: self._switch_saved("remember", "sw_remember"))

        self._group(sp, "HOTKEYS")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        self._key_btns = {}
        for i, (k, note) in enumerate((
                ("start", "Starts a run · works while Rivals is in front"),
                ("stop", "Stops it · works while Rivals is in front"),
                ("setup", "Saves the spot under the mouse during setup"))):
            if i:
                ctk.CTkFrame(card, height=1, fg_color=HAIRLINE,
                             corner_radius=0).pack(fill="x", padx=1)
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=10)
            b = self._ghost(row, self.keys[k], lambda k=k: self._pick_key(k))
            b.configure(width=110, font=self.F(12, semi=True,
                                               family="Consolas"))
            b.pack(side="right")
            self._key_btns[k] = b
            txt = ctk.CTkFrame(row, fg_color="transparent")
            txt.pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(txt, text=KEY_TITLES[k], text_color=TEXT,
                         font=self.F(13), anchor="w", height=18).pack(fill="x")
            ctk.CTkLabel(txt, text=note, text_color=SUBTLE, font=self.F(11),
                         anchor="w", height=16).pack(fill="x")
        self.lbl_keys = ctk.CTkLabel(card, text=self.KEYS_HINT,
                                     text_color=MUTED, font=self.F(11),
                                     anchor="w", height=16)
        self.lbl_keys.pack(fill="x", padx=14, pady=(0, 10))

        self._group(sp, "MORE")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        for i, (key, note) in enumerate((
                ("weapons", "Redo setup, match sensitivity, Live test"),
                ("wayback", "How it gets back into Free For All"),
                ("discord", "Alerts in your own Discord channel"),
                ("about", "Version, updates and shortcuts"),
                ("misc", "Themes, fonts and chat messages"))):
            self._link_row(card, self.PAGE_INFO[key][0], note,
                           lambda k=key: self._show_page(k), first=i == 0)

        self._build_files(sp)

    # ---- hotkeys --------------------------------------------------------
    KEYS_HINT = "Click a key above, then press the new one · F1-F24"

    def _kt(self, text):
        """`text` with {start}, {stop} and {setup} filled in."""
        return (str(text).replace("{start}", self.keys["start"])
                .replace("{stop}", self.keys["stop"])
                .replace("{setup}", self.keys["setup"]))

    def _keyed(self, label, template):
        """Show `template` on `label` with the hotkeys filled in, and again
        whenever they change. Returns the label."""
        self._keyed_widgets.append((label, template))
        label.configure(text=self._kt(template))
        return label

    def _arm_keys(self):
        """(Re)register the Start and Stop keys - the only keys that work
        outside this window. The setup key is read by the setup workers."""
        for h in self._key_handles:
            try:
                keyboard.remove_hotkey(h)
            except Exception:
                pass
        try:
            self._key_handles = (
                keyboard.add_hotkey(self.keys["start"].lower(),
                                    self._hotkey_start),
                keyboard.add_hotkey(self.keys["stop"].lower(),
                                    self._hotkey_stop))
        except Exception as exc:
            self._key_handles = ()
            self.log(f"couldn't set up the hotkeys ({exc}) - use the Start "
                     "button")

    def _hotkey_start(self):
        # Decided on the main thread when it runs, not here: a held key
        # repeats, and two queued starts must not become a start and a stop.
        self._ui(lambda: None if (self.running or self.calibrating
                                  or self._key_picking) else self.toggle_run())

    def _hotkey_stop(self):
        self._ui(lambda: self.toggle_run() if self.running else None)

    def _pick_key(self, which):
        """Wait for the next key pressed in this window and make it the
        `which` hotkey."""
        if self.running or self.calibrating or self.watching:
            self._key_note("Stop the macro first", AMBER)
            return
        self._cancel_key_pick()
        self._key_picking = which
        self._key_btns[which].configure(text="Press a key…",
                                        border_color=ACCENT)
        self._key_note("Press the new key · Esc cancels", ACCENT)
        self.focus_set()

    def _cancel_key_pick(self):
        which, self._key_picking = self._key_picking, None
        if which:
            self._key_btns[which].configure(text=self.keys[which],
                                            border_color=LINE)

    def _key_note(self, text, colour):
        lbl = getattr(self, "lbl_keys", None)
        if lbl is not None:
            lbl.configure(text=text, text_color=colour)

    def _key_pressed(self, e):
        which = self._key_picking
        if not which:
            return None
        if e.keysym == "Escape":
            self._cancel_key_pick()
            self._key_note(self.KEYS_HINT, MUTED)
            return "break"
        key = clean_key(e.keysym)
        if not key:
            self._key_note(f"{e.keysym} can't be a hotkey - pick one of "
                           "F1-F24", AMBER)
            return "break"
        if key in BLOCKED_KEYS:
            self._key_note(BLOCKED_KEYS[key] + " - pick another", AMBER)
            return "break"
        taken = [n for n, v in self.keys.items() if v == key and n != which]
        if taken:
            self._key_note(f"{key} is already {KEY_TITLES[taken[0]]} - "
                           "pick another", AMBER)
            return "break"
        self.keys[which] = key
        self.settings["keys"] = dict(self.keys)
        save_settings(self.settings)
        self._cancel_key_pick()
        self._arm_keys()
        self._refresh_keys()
        self._key_note(f"{KEY_TITLES[which]} is now {key}", GREEN)
        self.log(f"hotkey: {KEY_TITLES[which]} is now {key}")
        return "break"

    def _refresh_keys(self):
        """Put the new keys everywhere they are shown."""
        for lbl, template in self._keyed_widgets:
            try:
                lbl.configure(text=self._kt(template))
            except Exception:
                pass
        for k, b in getattr(self, "_key_btns", {}).items():
            b.configure(text=self.keys[k])
        self._paint_run()
        if not (self.running or self.calibrating) and self._can_start():
            self._say_ready()

    def _switch_saved(self, key, name):
        self.settings[key] = bool(getattr(self, name).get())
        save_settings(self.settings)

    def _ontop_switched(self):
        if bool(self.sw_ontop.get()) != bool(self.settings.get("on_top")):
            self._toggle_pin()

    def _link_row(self, card, title, note, command, first=False):
        """A row that opens something: title, note and a chevron."""
        if not first:
            ctk.CTkFrame(card, height=1, fg_color=HAIRLINE,
                         corner_radius=0).pack(fill="x", padx=1)
        row = ctk.CTkFrame(card, fg_color=CARD, corner_radius=12,
                           cursor="hand2")
        row.pack(fill="x", padx=2, pady=2)
        inner = ctk.CTkFrame(row, fg_color="transparent")
        inner.pack(fill="x", padx=12, pady=8)
        txt = ctk.CTkFrame(inner, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True)
        a = ctk.CTkLabel(txt, text=title, text_color=TEXT, font=self.F(13),
                         anchor="w", height=18)
        a.pack(fill="x")
        b = ctk.CTkLabel(txt, text=note, text_color=SUBTLE, font=self.F(11),
                         anchor="w", height=16)
        b.pack(fill="x")
        c = ctk.CTkLabel(inner, text="›", text_color=SUBTLE, font=self.F(16))
        c.pack(side="right")
        key = "link:%d" % id(row)
        for w in (row, inner, txt, a, b, c):
            w.bind("<Button-1>", lambda _e: command(), add="+")
            w.bind("<Enter>", lambda _e: self._tween(
                key, lambda col: row.configure(fg_color=col), CARD, CARD_HI),
                add="+")
            w.bind("<Leave>", lambda _e: self._link_leave(row, key), add="+")
        return row

    def _link_leave(self, row, key):
        x, y = self.winfo_pointerxy()
        rx, ry = row.winfo_rootx(), row.winfo_rooty()
        if not (rx <= x < rx + row.winfo_width()
                and ry <= y < ry + row.winfo_height()):
            self._tween(key, lambda col: row.configure(fg_color=col),
                        CARD_HI, CARD)

    def _build_detection(self, sp):
        self._det_group = self._group(sp, "DETECTION")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)
        r = ctk.CTkFrame(inner, fg_color="transparent")
        r.pack(fill="x")
        ctk.CTkLabel(r, text="Match sensitivity", text_color=TEXT,
                     font=self.F(13), height=20).pack(side="left")
        self.e_thresh = ctk.CTkEntry(r, width=56, height=24, corner_radius=6,
                                     border_width=1, border_color=KEYCAP_LINE,
                                     fg_color=PANEL, text_color=TEXT,
                                     justify="right",
                                     font=self.F(11, semi=True,
                                                 family="Consolas"))
        self.e_thresh.pack(side="right")
        self.e_thresh.insert(0, f"{self._saved_threshold():.2f}")
        self.e_thresh.bind("<Return>", self._entry_to_slider)
        self.e_thresh.bind("<FocusOut>", self._entry_to_slider)
        self.sld_thresh = ctk.CTkSlider(inner, from_=0.60, to=0.95,
                                        number_of_steps=35, height=16,
                                        progress_color=ACCENT,
                                        fg_color=LINE, button_color=TEXT,
                                        button_hover_color=ACCENT_SOFT,
                                        command=self._slider_to_entry)
        self.sld_thresh.pack(fill="x", pady=(10, 0))
        self._entry_to_slider()
        ctk.CTkLabel(inner, text="Leave it at 0.82 unless picks get skipped.",
                     text_color=SUBTLE, font=self.F(11), anchor="w",
                     height=16).pack(fill="x", pady=(4, 0))
        r = ctk.CTkFrame(inner, fg_color="transparent")
        r.pack(fill="x", pady=(10, 0))
        self.btn_watch = self._ghost(r, "Live test", self.toggle_watch)
        self.btn_watch.pack(side="left", anchor="n")
        well = ctk.CTkFrame(r, fg_color=INSET, corner_radius=8)
        well.pack(side="left", fill="x", expand=True, padx=(10, 0))
        self.lbl_score = ctk.CTkLabel(
            well, text="Open the weapon picker, then press Live test.",
            text_color=MUTED, justify="left", anchor="w", height=20,
            font=ctk.CTkFont(family="Consolas", size=11))
        self.lbl_score.pack(fill="x", padx=10, pady=5)

    def _build_wayback(self, page):
        sp = self._scroll_page(page)
        self._group(sp, "WAY BACK INTO FREE FOR ALL")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)
        ctk.CTkLabel(inner, text="↺", width=34, height=34, corner_radius=10,
                     fg_color=ACCENT_DIM, text_color=ACCENT,
                     font=self.F(15, family=self._fam_sym)).pack(side="left")
        txt = ctk.CTkFrame(inner, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, padx=(12, 0))
        self.lbl_ffa = ctk.CTkLabel(txt, text="Built in", text_color=TEXT,
                                    font=self.F(13, semi=True), anchor="w",
                                    height=18)
        self.lbl_ffa.pack(fill="x")
        ctk.CTkLabel(txt, text="Used when a reconnect or a Roblox restart "
                               "drops you in the lobby. Only re-teach if the "
                               "lobby changes.",
                     text_color=SUBTLE, font=self.F(11), anchor="w",
                     justify="left", height=16, wraplength=420
                     ).pack(fill="x")
        self.btn_ffa = self._ghost(inner, "Re-teach", self.teach_ffa)
        self.btn_ffa.pack(side="right", padx=(10, 0))
        self._rewrap_on(txt, (txt.winfo_children()[-1],))

        self._group(sp, "HOW IT'S TAUGHT")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="x", padx=14, pady=(12, 14))
        self._way_rows = []
        for i, (title, note) in enumerate(self.WAY_STEPS):
            row = ctk.CTkFrame(body, corner_radius=12, border_width=1,
                               fg_color="transparent", border_color=HAIRLINE)
            row.pack(fill="x", pady=(0 if i == 0 else 8, 0))
            inn = ctk.CTkFrame(row, fg_color="transparent")
            inn.pack(fill="x", padx=12, pady=10)
            badge = tk.Canvas(inn, width=self._px(26), height=self._px(26),
                              bg=CARD, highlightthickness=0, bd=0)
            badge.pack(side="left", anchor="n")
            tx = ctk.CTkFrame(inn, fg_color="transparent")
            tx.pack(side="left", fill="x", expand=True, padx=(10, 0),
                    pady=(3, 0))
            ctk.CTkLabel(tx, text=title, text_color=TEXT, height=18,
                         font=self.F(13, semi=True), anchor="w").pack(fill="x")
            self._keyed(ctk.CTkLabel(tx, text="", text_color=SUBTLE,
                                     height=16, font=self.F(11), anchor="w"),
                        note).pack(fill="x")
            self._way_rows.append({"row": row, "badge": badge})
        self.lbl_way = ctk.CTkLabel(body, text="Press Re-teach in the "
                                    "Rivals lobby. Esc cancels.",
                                    text_color=MUTED, font=self.F(11),
                                    anchor="w", height=16)
        self.lbl_way.pack(fill="x", pady=(10, 0))

        link = ctk.CTkLabel(sp, text="The Reconnect switch is on the "
                                     "Settings page ›",
                            text_color=ACCENT, font=self.F(11, semi=True),
                            height=16, cursor="hand2")
        link.pack(pady=(16, 8))
        link.bind("<Button-1>", lambda _e: self._show_page("settings"))
        self._paint_way()

    WAY_STEPS = (
        ("Play, in the lobby",
         "Hover it, press {setup}, then click it yourself."),
        ("Free For All", "Scroll down to it, hover it, press {setup}, click it."),
        ("Play, on the Free For All screen", "Hover it and press {setup}."),
    )

    # the card's titles for the teach flow's lines -> step (4 = saved, 0 =
    # reset). Matched through STATUS_RULES, so the needles live in one place
    WAY_TITLES = {"Teaching the way back · 1 of 3": 1,
                  "Teaching the way back · 2 of 3": 2,
                  "Teaching the way back · 3 of 3": 3,
                  "Way back saved": 4, "Nothing saved": 0}

    def _way_from_log(self, msg):
        """The Way back steps follow the teach flow's own log lines."""
        text = str(msg)
        step = 0 if text == "cancelled" else None
        if step is None:
            for row in self.STATUS_RULES:
                if row[0] in text:
                    step = self.WAY_TITLES.get(row[1])
                    break
        if step is None:
            return
        w = self._way
        if step == 0:
            if not w["step"]:
                return              # a weapon setup timing out, not this
            w.update(step=0, done=set())
        elif step == 4:
            w.update(step=0, done={1, 2, 3})
        else:
            w.update(step=step, done=set(range(1, step)))
        self._paint_way()

    def _paint_way(self):
        w = self._way
        for i, r in enumerate(self._way_rows, start=1):
            cur = i == w["step"]
            r["row"].configure(border_color=ACCENT if cur else HAIRLINE,
                               fg_color=CARD_HI if cur else "transparent")
            bg = CARD_HI if cur else CARD
            if i in w["done"]:
                self._draw_badge(r["badge"], "✓", GREEN_DIM, GREEN, bg)
            else:
                self._draw_badge(r["badge"], str(i),
                                 ACCENT if cur else CARD_HI,
                                 INK if cur else SUBTLE, bg)
        self.lbl_way.configure(
            text=(f"Hover it and press {self.keys['setup']} · Esc cancels"
                  if w["step"] else
                  "Saved · it'll use this from the next reconnect"
                  if w["done"] == {1, 2, 3} else
                  "Press Re-teach in the Rivals lobby. Esc cancels."),
            text_color=ACCENT if w["step"] else
            GREEN if w["done"] == {1, 2, 3} else MUTED)

    def _build_files(self, sp):
        self._group(sp, "FILES")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        self._link_row(card, "Open data folder",
                       "Setup, log, stats and screenshots", self.open_data,
                       first=True)
        self._link_row(card, "Open log.txt",
                       "Every line it has written, for bug reports",
                       self._open_log)
        self._link_row(card, "Report a bug",
                       "Copies your info and log, then opens a bug report "
                       "on GitHub", self._report_bug)

        self._keyed(ctk.CTkLabel(sp, text="", text_color=MUTED,
                                 font=self.F(11), height=16),
                    f"GlassMacro {APP_VER} · made for widescreens · "
                    "{start} starts, {stop} stops").pack(pady=(18, 8))

    # ---- Stats: lifetime totals from stats.json ----
    def _build_stats(self, page):
        sp = self._scroll_page(page)
        self._stats_sp = sp
        # nothing counted yet
        self._stats_empty = self._card(sp)
        self._sheen(self._stats_empty)
        inner = ctk.CTkFrame(self._stats_empty, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=28)
        gem = tk.Canvas(inner, width=self._px(40), height=self._px(40),
                        bg=CARD, highlightthickness=0, bd=0)
        draw_gem(gem, 0, 0, self._px(40), dim=True)
        gem.pack()
        ctk.CTkLabel(inner, text="No runs yet", text_color=TEXT, height=22,
                     font=self.F(15, semi=True)).pack(pady=(10, 0))
        ctk.CTkLabel(inner, text="Playtime, loadouts and rejoins add up here "
                                 "from your first run.",
                     text_color=SUBTLE, font=self.F(12), height=18
                     ).pack(pady=(2, 0))

        body = ctk.CTkFrame(sp, fg_color="transparent")
        self._stats_body = body
        grid = ctk.CTkFrame(body, fg_color="transparent")
        grid.pack(fill="x", pady=(16, 0))
        for i in range(4):
            grid.grid_columnconfigure(i, weight=1, uniform="s")
        self._st = {}
        self._st["total"] = self._tile(grid, 0, "TOTAL PLAYTIME", "0m",
                                       size=32, span_=2, height=96, sub="",
                                       bold=True)
        self._st["longest"] = self._tile(grid, 2, "LONGEST RUN", "0m",
                                         height=96, sub="")
        self._st["runs"] = self._tile(grid, 3, "RUNS", "0", height=96,
                                      sub="")
        for col, (key, cap) in enumerate((("loadouts", "LOADOUTS"),
                                          ("rejoins", "REJOINS"),
                                          ("recov", "RECOVERIES"),
                                          ("avg", "AVERAGE RUN"))):
            self._st[key] = self._tile(grid, col, cap, "0", row=1,
                                       height=76)

        self._group(body, "LAST 14 DAYS")
        chart = self._card(body, corner_radius=14)
        chart.pack(fill="x")
        # inset from the card's rounded corners, so no bar comes near them
        self.cv_days = tk.Canvas(chart, height=self._px(158), bg=CARD,
                                 highlightthickness=0, bd=0)
        self.cv_days.pack(fill="x", padx=16, pady=12)
        self.cv_days.bind("<Configure>", self._days_resized, add="+")
        self.cv_days.bind("<Motion>", self._days_hover, add="+")
        self.cv_days.bind("<Leave>", lambda _e: self._days_tip(None),
                          add="+")
        self._days_drawn = None
        self._days_img = self._tip_img = None

        foot = ctk.CTkFrame(body, fg_color="transparent")
        foot.pack(fill="x", pady=(14, 8))
        self.lbl_stats_since = ctk.CTkLabel(foot, text="", text_color=MUTED,
                                            font=self.F(11), height=16)
        self.lbl_stats_since.pack(side="left", padx=4)
        self.btn_reset_stats = self._ghost(foot, "Reset stats",
                                           self._reset_stats_click)
        self.btn_reset_stats.configure(width=104, text_color=SUBTLE)
        self.btn_reset_stats.pack(side="right")
        self._reset_armed = None
        self._stats_shown = None
        self._paint_stats()

    def _stats_now(self):
        """Stored totals plus the part of a live run not yet added."""
        st = self._stats
        live = self._live_run
        now = time.time()
        extra = min(5.0, max(0.0, now - self._flushed_at)) if live else 0
        cur = (st.get("current") or {}) if live else {}
        v = {"total": st.get("total_secs", 0) + extra,
             "runs": st.get("runs", 0),
             "longest": max(st.get("longest_secs", 0),
                            cur.get("secs", 0) + extra if cur else 0),
             "loadouts": st.get("loadouts", 0) + (
                 max(0, self.n_picks - self._flushed_picks) if live else 0),
             "rejoins": st.get("rejoins", 0) + (
                 max(0, self.n_joins - self._flushed_joins) if live else 0),
             "recov": (st.get("roblox_reopens", 0)
                       + st.get("roblox_restarts", 0)
                       + st.get("reconnects", 0))}
        v["avg"] = v["total"] / v["runs"] if v["runs"] else 0
        return v

    def _paint_stats(self):
        try:
            v = self._stats_now()
            empty = v["runs"] == 0
            if empty != self._stats_shown:
                self._stats_shown = empty
                if empty:
                    self._stats_body.pack_forget()
                    self._stats_empty.pack(fill="x", pady=(16, 0))
                else:
                    self._stats_empty.pack_forget()
                    self._stats_body.pack(fill="x")
            if empty:
                return
            st, t = self._stats, self._st
            t["total"].configure(text=span(v["total"]))
            first = str(st.get("first_run", ""))[:10]
            t["total"].sub.configure(text=f"since {self._day(first)}"
                                     if first else "")
            t["longest"].configure(text=span(v["longest"]))
            on = st.get("longest_on", "")
            t["longest"].sub.configure(text=f"on {self._day(on)}" if on
                                       else "")
            t["runs"].configure(text=str(v["runs"]))
            unclean = st.get("unclean_ends", 0)
            t["runs"].sub.configure(text=f"{unclean} cut short"
                                    if unclean else "")
            for k in ("loadouts", "rejoins", "recov"):
                t[k].configure(text=f"{int(v[k]):,}")
            t["avg"].configure(text=span(v["avg"]))
            last = str(st.get("last_run", ""))[:10]
            self.lbl_stats_since.configure(
                text=f"Last run {self._day(last)} · saved in stats.json"
                if last else "Saved in stats.json")
            self._draw_days()
        except Exception:
            pass

    @staticmethod
    def _day(iso):
        try:
            return time.strftime("%b %d", time.strptime(iso[:10], "%Y-%m-%d")
                                 ).replace(" 0", " ")
        except Exception:
            return iso

    def _draw_days(self, force=False):
        """The 14-day bars. Redrawn only when the size or a value changed."""
        import datetime
        cv = self.cv_days
        try:
            w, h = cv.winfo_width(), cv.winfo_height()
        except Exception:
            return
        if w < 50:
            return
        today = datetime.date.today()
        days = [today - datetime.timedelta(days=13 - i) for i in range(14)]
        stored = self._stats.get("days", {})
        vals = [stored.get(d.isoformat(), 0) for d in days]
        if self._live_run:
            vals[-1] += min(5.0, max(0.0, time.time() - self._flushed_at))
        sig = (w, h, tuple(int(x // 60) for x in vals))
        if sig == self._days_drawn and not force:
            return
        self._days_drawn = sig
        p = self._px
        pad = p(6)                     # equal room at both ends
        top, bottom = p(24), p(24)     # value labels above, days below
        base = h - bottom
        slot = (w - 2 * pad) / 14.0
        bar = max(p(8), min(p(22), round(slot * 0.46)))
        peak = max(max(vals), 3600)
        best = max(range(14), key=lambda i: vals[i])
        bars, tops = [], []
        for i, v in enumerate(vals):
            cx = pad + slot * i + slot / 2
            x0 = round(cx - bar / 2)
            today = i == 13
            y = base - max(bar, (base - top) * v / peak) if v >= 60 else base
            tops.append(y)
            bars.append({"x0": x0, "x1": x0 + bar, "top": top, "base": base,
                         "y": y,
                         "cols": None if v < 60 else
                         DAY_TODAY if today else DAY_BAR,
                         "glow": ACCENT if today else None})
        try:
            img = render_day_bars(w, h, bars, bg=CARD, glow_px=p(5))
            self._days_img = ImageTk.PhotoImage(img, master=cv)
        except Exception:
            self._days_img = None
        cv.delete("all")
        self._tip_i = None
        if self._days_img is not None:
            cv.create_image(0, 0, image=self._days_img, anchor="nw")
        # the words stay Tk text on top of the picture, so they stay crisp
        narrow = slot < p(40)
        for i, (d, v) in enumerate(zip(days, vals)):
            cx = pad + slot * i + slot / 2
            today = i == 13
            show = today or (i == best and not (narrow and best == 12))
            if v >= 60 and show:
                cv.create_text(cx, tops[i] - p(10), text=span(v),
                               fill=TEXT if today else SUBTLE,
                               font=self._tkfont(10, semi=True))
            cv.create_text(cx, base + p(13),
                           text="Today" if today and not narrow
                           else str(d.day),
                           fill=ACCENT if today else MUTED,
                           font=self._tkfont(10, semi=today))
        self._days_geo = {"pad": pad, "slot": slot, "days": days,
                          "vals": vals, "tops": tops, "top": top, "bar": bar}

    def _days_resized(self, _e=None):
        """Resizing fires dozens of these: draw once it settles (80 ms)."""
        if self._days_job:
            try:
                self.after_cancel(self._days_job)
            except Exception:
                pass
        self._days_job = self.after(80, self._days_settled)

    def _days_settled(self):
        self._days_job = None
        self._draw_days(True)

    def _days_hover(self, e):
        geo = self._days_geo
        if not geo:
            return
        i = int((e.x - geo["pad"]) // geo["slot"])
        self._days_tip(i if 0 <= i < 14 else None)

    def _days_tip(self, i):
        """A small rounded note over the bar under the mouse: the day and its
        exact playtime."""
        if i == self._tip_i:
            return
        self._tip_i = i
        cv = self.cv_days
        cv.delete("tip")
        geo = self._days_geo
        if i is None or not geo:
            return
        try:
            p = self._px
            d, v = geo["days"][i], geo["vals"][i]
            text = (f"{d.strftime('%a %b')} {d.day} · "
                    + (span(v) if v >= 60 else "no play"))
            font = self._tkfont(11, semi=True)
            tw = tkfont.Font(root=cv, font=font).measure(text)
            bw, bh = tw + p(20), p(24)
            cx = geo["pad"] + geo["slot"] * i + geo["slot"] / 2
            cw = cv.winfo_width()
            x = min(max(cx - bw / 2, p(2)), cw - bw - p(2))
            cy = max(geo["tops"][i] - p(18), bh / 2 + p(1))
            bg_img = round_box(int(bw), int(bh), CARD_HI, LINE, None,
                               radius=p(8))
            self._tip_img = ImageTk.PhotoImage(bg_img, master=cv)
            cv.create_image(round(x), round(cy - bh / 2), image=self._tip_img,
                            anchor="nw", tags="tip")
            cv.create_text(round(x + bw / 2), round(cy), text=text,
                           fill=TEXT, font=font, tags="tip")
        except Exception:
            pass

    def _reset_stats_click(self):
        """Two clicks. The old file is renamed, never deleted."""
        if self.running or self._live_run:
            self.btn_reset_stats.configure(text="Stop the run first")
            self.after(2500, self._disarm_reset)
            return
        if not self._reset_armed:
            self._reset_armed = self.after(4000, self._disarm_reset)
            self.btn_reset_stats.configure(text="Click again to reset",
                                           width=150, text_color=RED,
                                           border_color=RED)
            return
        self.after_cancel(self._reset_armed)
        self._reset_armed = None
        stamp = time.strftime("%Y%m%d-%H%M%S")
        kept = f"stats.json.reset-{stamp}"
        try:
            if os.path.exists(STATS_PATH):
                os.replace(STATS_PATH, os.path.join(DATA_DIR, kept))
            if os.path.exists(STATS_PATH + ".bak"):
                os.replace(STATS_PATH + ".bak",
                           os.path.join(DATA_DIR, kept + ".bak"))
        except OSError as exc:
            self.log(f"could not reset the stats: {exc}")
            self._disarm_reset()
            return
        self._stats = new_stats()
        save_stats(self._stats)
        self.log(f"stats reset - the old numbers are kept in {kept}")
        self._disarm_reset()
        self._paint_stats()
        self.val_today.configure(text=self._today_text())
        self._toast(f"Stats reset · the old numbers are kept in {kept}", "ok",
                    ("Open folder", self.open_data))

    def _disarm_reset(self):
        if self._reset_armed:
            try:
                self.after_cancel(self._reset_armed)
            except Exception:
                pass
        self._reset_armed = None
        self.btn_reset_stats.configure(text="Reset stats", width=104,
                                       text_color=SUBTLE, border_color=LINE)

    # ---- Discord: opt-in alerts to the user's own channel ----
    HOOK_EVENTS = (
        ("start_stop", "Run starts and stops", None),
        ("hourly", "Every full hour of playtime", None),
        ("error", "Stopped by an error, a kick or a ban", "error"),
        ("stuck", "Stuck: Roblox won't stay open, or can't get into a match",
         "stuck"),
        ("paused", "Paused for 10 minutes or more", "paused"),
        ("recover", "Recoveries: reopened, restarted or reconnected", None),
        ("updated", "Installed an update", None),
    )

    def _build_discord(self, page):
        sp = self._scroll_page(page)
        wh = self.settings.get("webhook")
        wh = wh if isinstance(wh, dict) else webhook_defaults()

        self._group(sp, "WEBHOOK")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        self.sw_hook = self._switch_row(
            card, "Send alerts to Discord",
            "Off until a webhook link is saved below.", first=True,
            on=False, command=self._hook_switched)
        ctk.CTkFrame(card, height=1, fg_color=HAIRLINE,
                     corner_radius=0).pack(fill="x", padx=1)
        box = ctk.CTkFrame(card, fg_color="transparent")
        box.pack(fill="x", padx=14, pady=(10, 12))
        ctk.CTkLabel(box, text="Webhook link", text_color=TEXT,
                     font=self.F(13), anchor="w", height=18).pack(fill="x")
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", pady=(6, 0))
        self.e_hook = ctk.CTkEntry(
            row, height=32, corner_radius=8, border_width=1,
            border_color=KEYCAP_LINE, fg_color=PANEL, text_color=TEXT,
            show="•", placeholder_text="https://discord.com/api/webhooks/…",
            placeholder_text_color=MUTED,
            font=self.F(11, family="Consolas"))
        self.e_hook.pack(side="left", fill="x", expand=True)
        self.e_hook.bind("<KeyRelease>", lambda _e: self._hook_validate(),
                         add="+")
        self.btn_hook_b = self._ghost(row, "Paste", self._hook_paste)
        self.btn_hook_b.configure(width=70, height=32)
        self.btn_hook_b.pack(side="right", padx=(8, 0))
        self.btn_hook_a = self._ghost(row, "Save", self._hook_save)
        self.btn_hook_a.configure(width=70, height=32)
        self.btn_hook_a.pack(side="right", padx=(8, 0))
        self.btn_eye = ctk.CTkButton(
            row, text="" if self._fam_icon else "👁", width=32,
            height=32, corner_radius=8, fg_color="transparent",
            hover_color=CARD_HI, border_width=1, border_color=LINE,
            text_color=SUBTLE,
            font=self.F(13, family=self._fam_icon or self._fam_sym),
            command=self._hook_eye)
        self.btn_eye.pack(side="right", padx=(8, 0))
        self.lbl_hook = ctk.CTkLabel(box, text="", text_color=MUTED,
                                     font=self.F(11), anchor="w",
                                     justify="left", height=16,
                                     wraplength=520)
        self.lbl_hook.pack(fill="x", pady=(6, 0))
        self._rewrap_on(box, (self.lbl_hook,))
        r = ctk.CTkFrame(box, fg_color="transparent")
        r.pack(fill="x", pady=(10, 0))
        self.btn_hook_test = self._ghost(r, "Send test", self._hook_test)
        self.btn_hook_test.pack(side="left")
        self.lbl_hook_test = ctk.CTkLabel(r, text="", text_color=MUTED,
                                          font=self.F(11), anchor="w",
                                          height=16)
        self.lbl_hook_test.pack(side="left", padx=(10, 0))
        ctk.CTkLabel(box, text="Anyone with this link can post in that "
                               "channel. Keep it to yourself.",
                     text_color=AMBER, font=self.F(11), anchor="w",
                     height=16).pack(fill="x", pady=(10, 0))

        # Discord user ID lives with the link (owner's request) - no
        # scrolling to the bottom to set who gets @mentioned.
        ctk.CTkFrame(box, height=1, fg_color=HAIRLINE,
                     corner_radius=0).pack(fill="x", pady=(12, 10))
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x")
        txt = ctk.CTkFrame(row, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(txt, text="Your Discord user ID", text_color=TEXT,
                     font=self.F(13), anchor="w", height=18).pack(fill="x")
        ctk.CTkLabel(txt, text="Only for the alerts ticked '@ me'. Discord: "
                               "Settings › Advanced › Developer Mode, then "
                               "right-click your name › Copy User ID.",
                     text_color=SUBTLE, font=self.F(11), anchor="w",
                     justify="left", height=16, wraplength=380
                     ).pack(fill="x")
        self._rewrap_on(txt, (txt.winfo_children()[-1],))
        self.e_uid = ctk.CTkEntry(row, width=190, height=30, corner_radius=8,
                                  border_width=1, border_color=KEYCAP_LINE,
                                  fg_color=PANEL, text_color=TEXT,
                                  placeholder_text="e.g. 123456789012345678",
                                  placeholder_text_color=MUTED,
                                  font=self.F(11, family="Consolas"))
        self.e_uid.pack(side="right", padx=(10, 0), anchor="n")
        if wh.get("user_id"):
            self.e_uid.insert(0, str(wh.get("user_id")))
        self.e_uid.bind("<KeyRelease>", lambda _e: self._uid_changed(),
                        add="+")
        self.e_uid.bind("<FocusOut>", lambda _e: self._uid_changed(),
                        add="+")
        self.lbl_uid = ctk.CTkLabel(box, text="", text_color=MUTED,
                                    font=self.F(11), anchor="w", height=16)
        self.lbl_uid.pack(fill="x", pady=(6, 0))

        self._group(sp, "SEND AN ALERT WHEN")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        ev = wh.get("events") if isinstance(wh.get("events"), dict) else {}
        me = wh.get("mention") if isinstance(wh.get("mention"), dict) else {}
        self.chk_hook, self.chk_mention = {}, {}
        for i, (key, text, mention) in enumerate(self.HOOK_EVENTS):
            if i:
                ctk.CTkFrame(card, height=1, fg_color=HAIRLINE,
                             corner_radius=0).pack(fill="x", padx=1)
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=7)
            chk = self._check(row, text, bool(ev.get(key)),
                              self._hook_options_changed)
            chk.pack(side="left")
            self.chk_hook[key] = chk
            if mention:
                m = self._check(row, "@ me", bool(me.get(mention)),
                                self._hook_options_changed, small=True)
                m.pack(side="right")
                self.chk_mention[mention] = m

        self._group(sp, "WHAT AN ALERT LOOKS LIKE")
        self._build_hook_preview(sp)
        ctk.CTkLabel(sp, text="Sent only during a real run, at most one "
                              "message every few seconds. No screenshots, "
                              "PC name or file paths are ever sent.",
                     text_color=MUTED, font=self.F(11), height=16
                     ).pack(pady=(14, 8))
        self._hook_reveal = False
        self._hook_test_at = 0.0
        self._hook_editing = False
        self._paint_hook()
        self._uid_changed(save=False)

    def _check(self, parent, text, on, command, small=False):
        c = ctk.CTkCheckBox(parent, text=text, onvalue=True, offvalue=False,
                            checkbox_width=16 if small else 18,
                            checkbox_height=16 if small else 18,
                            corner_radius=5, border_width=1,
                            border_color=KEYCAP_LINE, fg_color=ACCENT,
                            hover_color=ACCENT_SOFT, checkmark_color=INK,
                            text_color=SUBTLE if small else TEXT,
                            font=self.F(11 if small else 12),
                            command=command)
        if on:
            c.select()
        else:
            c.deselect()
        return c

    def _build_hook_preview(self, sp):
        """A Discord message, drawn: who it's from, the coloured edge, the
        title, the fields and the footer."""
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)
        head = ctk.CTkFrame(inner, fg_color="transparent")
        head.pack(fill="x")
        gem = tk.Canvas(head, width=self._px(28), height=self._px(28),
                        bg=CARD, highlightthickness=0, bd=0)
        draw_gem(gem, self._px(2), self._px(2), self._px(24))
        gem.pack(side="left")
        ctk.CTkLabel(head, text=APP_NAME, text_color=TEXT, height=18,
                     font=self.F(13, semi=True)).pack(side="left",
                                                     padx=(10, 0))
        ctk.CTkLabel(head, text="APP", text_color=TEXT, height=16, width=30,
                     corner_radius=4, fg_color="#5865f2",
                     font=self.F(9, semi=True)).pack(side="left", padx=(6, 0))
        self.lbl_prev_ping = ctk.CTkLabel(head, text="", text_color=ACCENT,
                                          height=18, font=self.F(12))
        self.lbl_prev_ping.pack(side="left", padx=(8, 0))
        emb = ctk.CTkFrame(inner, fg_color=PANEL, corner_radius=6)
        emb.pack(fill="x", padx=(38, 0), pady=(6, 0))
        edge = tk.Frame(emb, bg=ACCENT, width=self._px(4), bd=0,
                        highlightthickness=0)
        edge.pack(side="left", fill="y")
        body = ctk.CTkFrame(emb, fg_color="transparent")
        body.pack(side="left", fill="x", expand=True, padx=12, pady=10)
        ctk.CTkLabel(body, text="Run started", text_color=TEXT, height=18,
                     anchor="w", font=self.F(13, semi=True)).pack(fill="x")
        ctk.CTkLabel(body, text="Playing Free For All.", text_color=SUBTLE,
                     height=16, anchor="w", font=self.F(12)).pack(fill="x")
        f = ctk.CTkFrame(body, fg_color="transparent")
        f.pack(fill="x", pady=(6, 0))
        life = span(self._stats.get("total_secs", 0))
        ctk.CTkLabel(f, text="Lifetime", text_color=TEXT, height=14,
                     anchor="w", font=self.F(11, semi=True)).pack(fill="x")
        ctk.CTkLabel(f, text=life, text_color=SUBTLE, height=16,
                     anchor="w", font=self.F(11)).pack(fill="x")
        ctk.CTkLabel(body, text=f"{APP_NAME} {APP_VER} · run "
                                f"#{self._stats.get('runs', 0) + 1}",
                     text_color=MUTED, height=14, anchor="w",
                     font=self.F(10)).pack(fill="x", pady=(8, 0))

    def _hook_settings(self):
        wh = self.settings.get("webhook")
        if not isinstance(wh, dict):
            wh = webhook_defaults()
            self.settings["webhook"] = wh
        return wh

    def _paint_hook(self):
        """The link row: masked once saved, an editable box otherwise."""
        wh = self._hook_settings()
        saved = normalize_hook(wh.get("url"))
        e = self.e_hook
        e.configure(state="normal")
        self._entry_set(e, "")
        if saved and not self._hook_editing:
            e.configure(show="")
            e.insert(0, mask_hook(saved))
            e.configure(state="disabled", text_color=SUBTLE)
            self.btn_hook_a.configure(text="Change", command=self._hook_change,
                                      state="normal", fg_color="transparent",
                                      hover_color=CARD_HI, text_color=TEXT,
                                      border_width=1)
            self.btn_hook_b.configure(text="Remove", command=self._hook_remove)
            self.btn_eye.pack_forget()
            self.lbl_hook.configure(text="Saved. Send test to check it "
                                         "reaches your channel.",
                                    text_color=GREEN)
            self.sw_hook.configure(state="normal")
            if wh.get("enabled") is True:
                self.sw_hook.select()
            else:
                self.sw_hook.deselect()
        else:
            e.configure(show="" if self._hook_reveal else "•",
                        text_color=TEXT)
            self.btn_hook_a.configure(text="Save", command=self._hook_save)
            self.btn_hook_b.configure(text="Paste", command=self._hook_paste)
            if not self.btn_eye.winfo_manager():
                self.btn_eye.pack(side="right", padx=(8, 0))
            if not saved:
                self.sw_hook.deselect()
                self.sw_hook.configure(state="disabled")
            self._hook_validate()
        self.btn_hook_test.configure(state="normal" if saved else "disabled")
        self._paint_hook_note()
        self._paint_badges()

    def _hook_validate(self):
        """The line under the box, as the link is typed or pasted."""
        if self.e_hook.cget("state") == "disabled":
            return
        text = self.e_hook.get().strip()
        if not text:
            msg, colour, ok = ("In Discord: channel settings › Integrations › "
                               "Webhooks › New Webhook › Copy Webhook URL, "
                               "then Paste."), MUTED, False
        elif normalize_hook(text):
            msg, colour, ok = "Looks right · press Save.", GREEN, True
        else:
            msg, colour, ok = ("That isn't a Discord webhook link. It starts "
                               "https://discord.com/api/webhooks/"), RED, False
        self.lbl_hook.configure(text=msg, text_color=colour)
        # once the link is good, Save is the obvious next step
        self.btn_hook_a.configure(
            state="normal" if ok else "disabled",
            fg_color=ACCENT if ok else "transparent",
            hover_color=ACCENT_SOFT if ok else CARD_HI,
            text_color=INK if ok else TEXT,
            border_width=0 if ok else 1)

    @staticmethod
    def _entry_set(e, text):
        """Replace a CTkEntry's text. Deleting from an entry that shows its
        placeholder blanks the placeholder (a CustomTkinter quirk), so only
        delete real text."""
        if e.get():
            e.delete(0, "end")
        if text:
            e.insert(0, text)

    def _hook_eye(self):
        self._hook_reveal = not self._hook_reveal
        if self.e_hook.cget("state") != "disabled":
            self.e_hook.configure(show="" if self._hook_reveal else "•")

    def _hook_paste(self):
        try:
            text = self.clipboard_get()
        except Exception:
            text = ""
        self._entry_set(self.e_hook, str(text).strip()[:300])
        self._hook_validate()

    def _hook_save(self):
        url = normalize_hook(self.e_hook.get())
        if not url:
            self._hook_validate()
            return
        wh = self._hook_settings()
        if url != normalize_hook(wh.get("url")):
            self._kill_sender()          # nothing queued goes to the old link
        wh["url"] = url
        save_settings(self.settings)
        self._hook_editing = False
        self._hook_reveal = False
        self._paint_hook()
        self.log("webhook: link saved")

    def _kill_sender(self):
        """Alerts off or a different link: whatever is still queued or
        waiting to retry is thrown away, never posted to the old link."""
        s, self._sender = self._sender, None
        if s is not None:
            s.dead = True                # ends _send's retries and _loop
            try:
                s._discard()
            except Exception:
                pass

    def _hook_change(self):
        self._hook_editing = True
        self._paint_hook()
        self.e_hook.focus_set()

    def _hook_remove(self):
        wh = self._hook_settings()
        wh["url"], wh["enabled"] = "", False
        save_settings(self.settings)
        self._kill_sender()
        self._hook_editing = False
        self._paint_hook()
        self.log("webhook: link removed - alerts are off")

    def _hook_switched(self):
        wh = self._hook_settings()
        on = bool(self.sw_hook.get()) and bool(normalize_hook(wh.get("url")))
        wh["enabled"] = on
        save_settings(self.settings)
        if not on:
            self.sw_hook.deselect()
            self._kill_sender()
        self._paint_hook_note()
        self._paint_badges()

    def _paint_hook_note(self):
        """The line under 'Send alerts to Discord' says where things stand."""
        wh = self._hook_settings()
        if not normalize_hook(wh.get("url")):
            text = "Off until a webhook link is saved below."
        elif wh.get("enabled") is True:
            text = "On · alerts go to the channel below during a run."
        else:
            text = "Link saved · switch this on to send alerts."
        self.sw_hook.note.configure(text=text)

    def _hook_options_changed(self):
        wh = self._hook_settings()
        ev = wh.setdefault("events", {})
        for key, chk in self.chk_hook.items():
            ev[key] = bool(chk.get())
        me = wh.setdefault("mention", {})
        for key, chk in self.chk_mention.items():
            me[key] = bool(chk.get())
        save_settings(self.settings)
        self._paint_ping()

    def _uid_changed(self, save=True):
        uid = self.e_uid.get().strip()
        ok = bool(re.fullmatch(r"\d{17,20}", uid))
        if not uid:
            self.lbl_uid.configure(text="No ID: alerts never @mention anyone.",
                                   text_color=MUTED)
        elif ok:
            self.lbl_uid.configure(text="Ticked alerts will @mention you.",
                                   text_color=GREEN)
        else:
            self.lbl_uid.configure(text="A user ID is 17 to 20 digits.",
                                   text_color=RED)
        if save:
            wh = self._hook_settings()
            new = uid if ok else ""
            if wh.get("user_id", "") != new:
                wh["user_id"] = new
                save_settings(self.settings)
        self._paint_ping()

    def _paint_ping(self):
        wh = self._hook_settings()
        me = wh.get("mention") if isinstance(wh.get("mention"), dict) else {}
        on = re.fullmatch(r"\d{17,20}", str(wh.get("user_id") or "")) and \
            any(me.values())
        self.lbl_prev_ping.configure(text="@you · only on problems"
                                     if on else "")

    def _hook_test(self):
        """Send test: only ever on a click, at most once every 5 seconds,
        on its own thread. GLASSMACRO_NO_SEND still blocks it."""
        url = normalize_hook(self._hook_settings().get("url"))
        if not url:
            return
        now = time.time()
        if now - self._hook_test_at < 5:
            return
        self._hook_test_at = now
        self.btn_hook_test.configure(state="disabled", text="Sending…")
        self.lbl_hook_test.configure(text="", text_color=MUTED)
        wh = self._hook_settings()
        uid = str(wh.get("user_id") or "")
        me = wh.get("mention") if isinstance(wh.get("mention"), dict) else {}
        mention = [uid] if re.fullmatch(r"\d{17,20}", uid) and any(
            me.values()) else []
        embed = build_embed(
            "start", "Test from GlassMacro",
            "Alerts reach this channel. Nothing else was sent.", HOOK_ACCENT,
            [("Lifetime", span(self._stats.get("total_secs", 0)))],
            f"{APP_NAME} {APP_VER} · test")
        payload = build_payload([embed], mention)

        def run():
            try:
                sender = WebhookSender(url, log=self._hook_log)
                sender._hurry = True          # one try: no minute of retries
                status = sender.post_now(payload)
            except Exception:
                status = "dropped"
            self._ui(lambda s=status: self._hook_tested(s))
        threading.Thread(target=run, daemon=True).start()

    def _hook_tested(self, status):
        text, colour = {
            "ok": ("Sent · check the channel.", GREEN),
            "blocked": ("Not sent: sending is switched off in this copy.",
                        MUTED),
            "dead": ("Discord says this link doesn't work. Copy it again.",
                     RED),
        }.get(status, ("Couldn't reach Discord. Try again in a bit.", AMBER))
        self.lbl_hook_test.configure(text=text, text_color=colour)
        self._toast(text, {GREEN: "ok", RED: "err", AMBER: "warn"}.get(
            colour, "info"))
        self.after(max(0, int(5000 - (time.time() - self._hook_test_at)
                              * 1000)),
                   lambda: self.btn_hook_test.configure(
                       state="normal", text="Send test"))

    # ---- About ----
    SHORTCUTS = (("{start}", "Start · works while Rivals is in front"),
                 ("{stop}", "Stop · works while Rivals is in front"),
                 ("{setup}", "During setup: save the spot under the mouse"),
                 ("Esc", "Cancel a setup or a teach"),
                 ("Ctrl 1–0", "Go to a page, in sidebar order · 0 is Misc"),
                 ("Ctrl Tab", "Next page · with Shift, the one before"),
                 ("Ctrl F", "Search the log"),
                 ("Ctrl T", "Keep on top while idle, on or off"),
                 ("Ctrl B", "Wide sidebar or the narrow rail"))

    def _build_about(self, page):
        sp = self._scroll_page(page)
        card = self._card(sp)
        card.pack(fill="x", pady=(16, 0))
        self._sheen(card)
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=18)
        gem = tk.Canvas(inner, width=self._px(44), height=self._px(44),
                        bg=CARD, highlightthickness=0, bd=0)
        draw_gem(gem, 0, 0, self._px(44))
        gem.pack(side="left", anchor="n")
        txt = ctk.CTkFrame(inner, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, padx=(16, 0))
        name = ctk.CTkFrame(txt, fg_color="transparent")
        name.pack(fill="x")
        ctk.CTkLabel(name, text="Glass", text_color=ACCENT, height=28,
                     font=self.F(22, semi=True)).pack(side="left")
        ctk.CTkLabel(name, text="Macro", text_color=TEXT, height=28,
                     font=self.F(22, semi=True)).pack(side="left")
        ctk.CTkLabel(name, text=f"Version {APP_VER}", text_color=MUTED,
                     height=28, font=self.F(12)).pack(side="left",
                                                      padx=(10, 0))
        tag = ctk.CTkLabel(txt, text="Keeps you in Rivals Free For All while "
                                     "you're away: picks Grenade Launcher + "
                                     "Random, rejoins and recovers by itself.",
                           text_color=SUBTLE, font=self.F(12), anchor="w",
                           justify="left", height=18, wraplength=500)
        tag.pack(fill="x", pady=(2, 0))
        self._rewrap_on(txt, (tag,))
        res = ctk.CTkFrame(txt, fg_color="transparent")
        res.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(res, text="Screen", text_color=MUTED, height=16,
                     font=self.F(11)).pack(side="left")
        self.lbl_res_about = ctk.CTkLabel(res, text="", height=16,
                                          font=self.F(11, semi=True))
        self.lbl_res_about.pack(side="left", padx=(8, 0))
        sw, sh = screen_size()
        self._paint_res(sw, sh, self._scaling)

        self._group(sp, "UPDATES")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        self.sw_update = self._switch_row(
            card, "Check for updates",
            "Asks GitHub if there's a newer version. Nothing about you is sent.",
            first=True, on=self.settings.get("check_updates", True),
            command=self._update_switched)
        ctk.CTkFrame(card, height=1, fg_color=HAIRLINE,
                     corner_radius=0).pack(fill="x", padx=1)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=10)
        self.btn_check = self._ghost(row, "Check now", self._check_now)
        self.btn_check.configure(width=100)
        self.btn_check.pack(side="right")
        self.lbl_upd = ctk.CTkLabel(row, text="", text_color=SUBTLE,
                                    font=self.F(12), anchor="w", height=18)
        self.lbl_upd.pack(side="left", fill="x", expand=True)
        # once an update is found the line opens it (in the narrow rail the
        # sidebar's update link is folded away)
        self.lbl_upd.bind("<Button-1>", lambda _e: self._open_update()
                          if getattr(self, "_update_info", None) else None)
        self._paint_upd(None)

        self._group(sp, "SHORTCUTS")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        for i, (key, what) in enumerate(self.SHORTCUTS):
            if i:
                ctk.CTkFrame(card, height=1, fg_color=HAIRLINE,
                             corner_radius=0).pack(fill="x", padx=1)
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=8)
            cap = ctk.CTkFrame(row, fg_color=PANEL, corner_radius=6,
                               border_width=1, border_color=KEYCAP_LINE,
                               width=72, height=24)
            cap.pack(side="left")
            cap.pack_propagate(False)
            self._keyed(ctk.CTkLabel(cap, text="", text_color=SUBTLE,
                                     height=18, font=self.F(10, semi=True,
                                                            family="Consolas")),
                        key).pack(expand=True)
            ctk.CTkLabel(row, text=what, text_color=TEXT, font=self.F(12),
                         anchor="w", height=18).pack(side="left",
                                                     padx=(12, 0))

        link = ctk.CTkLabel(sp, text="Release notes on GitHub ›",
                            text_color=ACCENT, font=self.F(11, semi=True),
                            height=16, cursor="hand2")
        link.pack(pady=(16, 4))
        link.bind("<Button-1>", lambda _e: self._open_release_page())
        # 1.3.2: the GlassMacro Discord - help, bug reports, betas
        dlink = ctk.CTkLabel(sp, text="Join the Discord ›",
                             text_color=ACCENT, font=self.F(11, semi=True),
                             height=16, cursor="hand2")
        dlink.pack(pady=(0, 8))
        dlink.bind("<Button-1>", lambda _e: self._open_discord())

    # ---- 1.3 Misc page: theme, font, chat messages, fun numbers ---------
    FONT_NORMAL = "Normal"
    CHAT_ROWS = (("start", "When a run starts",
                  "Every time you press Start."),
                 ("rejoin", "Back in Free For All after a disconnect",
                  "After it reconnects or restarts Roblox, once it has "
                  "picked a loadout again."))
    CHAT_TIP = ("End a message with an emoji code like :sob and it presses "
                "Enter twice: once to pick the emoji, once to send. Up to "
                f"{CHAT_MAX} letters. Try it waits 3 seconds, then types "
                "into Roblox, so click into Roblox straight away.")

    def _build_misc(self, page):
        sp = self._scroll_page(page)

        self._group(sp, "THEME")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        box = ctk.CTkFrame(card, fg_color="transparent")
        box.pack(fill="x", padx=14, pady=(12, 10))
        grid = ctk.CTkFrame(box, fg_color="transparent")
        grid.pack(fill="x")
        self._swatches = {}
        for i, name in enumerate(THEMES):
            look = THEMES[name]
            b = ctk.CTkButton(
                grid, text=name, width=104, height=34, corner_radius=10,
                fg_color=tint("#5ecbff", look),
                hover_color=tint("#a5e4ff", look),
                text_color=tint("#06131d", look), border_width=2,
                border_color=CARD, font=self.F(12, semi=True),
                command=lambda n=name: self._theme_picked(n))
            b.grid(row=i // 4, column=i % 4, padx=(0, 8), pady=(0, 8),
                   sticky="w")
            self._swatches[name] = b
        self.lbl_theme = ctk.CTkLabel(box, text="", text_color=SUBTLE,
                                      font=self.F(11), anchor="w", height=16)
        self.lbl_theme.pack(fill="x")

        self._group(sp, "FONT")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        self._font_card = card
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(12, 6))
        fonts = [self.FONT_NORMAL] + [f for f in FONT_CHOICES
                                      if f in self._font_families]
        want = self.settings.get("font") or ""
        self.opt_font = ctk.CTkOptionMenu(
            row, values=fonts, width=180, height=30, corner_radius=8,
            fg_color=PANEL, button_color=CARD_HI, button_hover_color=LINE,
            text_color=TEXT, dropdown_fg_color=CARD,
            dropdown_hover_color=CARD_HI, dropdown_text_color=TEXT,
            font=self.F(12), dropdown_font=self.F(12),
            command=self._font_picked)
        self.opt_font.set(want if want in fonts else self.FONT_NORMAL)
        self.opt_font.pack(side="right")
        txt = ctk.CTkFrame(row, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(txt, text="Text font", text_color=TEXT, font=self.F(13),
                     anchor="w", height=18).pack(fill="x")
        ctk.CTkLabel(txt, text="Every word in GlassMacro.", text_color=SUBTLE,
                     font=self.F(11), anchor="w", height=16).pack(fill="x")
        self._font_sample = ctk.CTkFont(
            family=(want if want in fonts else "") or self._fam_base, size=14)
        ctk.CTkLabel(card, text="Glass so hard · Grenade Launcher · 0123456789",
                     text_color=TEXT, font=self._font_sample, anchor="w",
                     height=24).pack(fill="x", padx=14, pady=(0, 12))

        # shows only while a theme or font is waiting for the restart
        self.restart_bar = self._card(sp, corner_radius=14)
        row = ctk.CTkFrame(self.restart_bar, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=10)
        self.btn_restart = ctk.CTkButton(
            row, text="Restart now", width=110, height=30, corner_radius=10,
            fg_color=ACCENT, hover_color=ACCENT_SOFT, text_color=INK,
            font=self.F(12, semi=True), command=self._restart_app)
        self.btn_restart.pack(side="right")
        self.lbl_restart = ctk.CTkLabel(row, text="", text_color=TEXT,
                                        font=self.F(12), anchor="w",
                                        justify="left", height=18)
        self.lbl_restart.pack(side="left", fill="x", expand=True)

        self._group(sp, "CHAT")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        ch = self.settings.get("chat")
        ch = ch if isinstance(ch, dict) else chat_defaults()
        self.sw_chat = self._switch_row(
            card, "Chat messages",
            "Says something in Rivals chat: presses /, types it, then Enter.",
            first=True, on=ch.get("on") is True,
            command=self._chat_switched)
        self.e_chat = {}
        self._chat_jobs = {}
        for kind, title, note in self.CHAT_ROWS:
            ctk.CTkFrame(card, height=1, fg_color=HAIRLINE,
                         corner_radius=0).pack(fill="x", padx=1)
            box = ctk.CTkFrame(card, fg_color="transparent")
            box.pack(fill="x", padx=14, pady=10)
            ctk.CTkLabel(box, text=title, text_color=TEXT, font=self.F(13),
                         anchor="w", height=18).pack(fill="x")
            ctk.CTkLabel(box, text=note, text_color=SUBTLE, font=self.F(11),
                         anchor="w", height=16).pack(fill="x")
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", pady=(6, 0))
            e = ctk.CTkEntry(row, height=32, corner_radius=8, border_width=1,
                             border_color=KEYCAP_LINE, fg_color=PANEL,
                             text_color=TEXT, font=self.F(12),
                             placeholder_text="Empty: says nothing",
                             placeholder_text_color=MUTED)
            e.pack(side="left", fill="x", expand=True)
            self._entry_set(e, clean_chat(ch.get(kind, "")))
            e.bind("<KeyRelease>", lambda _e, k=kind: self._chat_edited(k),
                   add="+")
            e.bind("<FocusOut>", lambda _e, k=kind: self._chat_save(k, True),
                   add="+")
            b = self._ghost(row, "Try it", lambda k=kind: self._chat_try(k))
            b.configure(width=70, height=32)
            b.pack(side="right", padx=(8, 0))
            self.e_chat[kind] = e
        foot = ctk.CTkFrame(card, fg_color="transparent")
        foot.pack(fill="x", padx=14, pady=(0, 12))
        self.lbl_chat = ctk.CTkLabel(
            foot, text=self.CHAT_TIP, text_color=MUTED, font=self.F(11),
            anchor="w", justify="left", height=16, wraplength=520)
        self.lbl_chat.pack(fill="x")
        self._rewrap_on(foot, (self.lbl_chat,))

        self._group(sp, "JUST FOR FUN")
        card = self._card(sp, corner_radius=14)
        card.pack(fill="x")
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=12)
        b = self._ghost(row, "Another", self._fun_next)
        b.pack(side="right", padx=(10, 0))
        self.lbl_fun = ctk.CTkLabel(row, text="", text_color=TEXT,
                                    font=self.F(13), anchor="w",
                                    justify="left", wraplength=420)
        self.lbl_fun.pack(side="left", fill="x", expand=True)
        self._rewrap_on(row, (self.lbl_fun,), indent=100)
        self._fun_i = 0
        self._chat_try_job = None
        self._paint_misc()
        self._paint_fun()

    def _wanted_look(self):
        theme = self.settings.get("theme")
        theme = theme if theme in THEMES else DEFAULT_THEME
        font = self.settings.get("font") or ""
        font = font if font in self._font_families else ""
        return theme, font

    def _paint_misc(self):
        theme, font = self._wanted_look()
        for name, b in self._swatches.items():
            b.configure(border_color=TEXT if name == theme else CARD)
        self.lbl_theme.configure(
            text=f"{self._theme_name} is on now."
            + (f" {theme} shows after a restart."
               if theme != self._theme_name else ""))
        waiting = []
        if theme != self._theme_name:
            waiting.append(f"the {theme} theme")
        if font != self._font_name:
            waiting.append(f"the {font or 'normal'} font")
        if waiting:
            say = " and ".join(waiting)
            self.lbl_restart.configure(
                text=say[0].upper() + say[1:]       # not capitalize(): Toxic
                + " show" + ("" if len(waiting) > 1 else "s")
                + " after a restart.")
            if not self.restart_bar.winfo_manager():
                self.restart_bar.pack(fill="x", pady=(10, 0),
                                      after=self._font_card)
        elif self.restart_bar.winfo_manager():
            self.restart_bar.pack_forget()

    def _theme_picked(self, name):
        self.settings["theme"] = name
        save_settings(self.settings)
        self._paint_misc()

    def _font_picked(self, choice):
        self.settings["font"] = "" if choice == self.FONT_NORMAL else choice
        save_settings(self.settings)
        try:
            self._font_sample.configure(
                family=self.settings["font"] or self._fam_base)
        except Exception:
            pass
        self._paint_misc()

    def _restart_app(self):
        if (self.running or self.watching or self.calibrating
                or self._setup_active or getattr(self, "_updating", False)):
            self._toast("Stop GlassMacro first, then restart", "warn")
            return
        try:
            restart_self(os.getpid())
        except Exception as exc:
            self.log(f"couldn't restart GlassMacro: {exc}")
            self._toast("Couldn't restart - close and open it yourself",
                        "err")
            return
        self.log("restarting GlassMacro for the new look")
        self._close()

    # -- chat settings
    def _chat_settings(self):
        ch = self.settings.get("chat")
        if not isinstance(ch, dict):
            ch = self.settings["chat"] = chat_defaults()
        return ch

    def _chat_switched(self):
        self._chat_settings()["on"] = bool(self.sw_chat.get())
        save_settings(self.settings)

    def _chat_edited(self, kind):
        """Saved a moment after typing stops (and again on leaving the box)."""
        job = self._chat_jobs.pop(kind, None)
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._chat_jobs[kind] = self.after(
            500, lambda: self._chat_save(kind, False))

    def _chat_save(self, kind, tidy):
        self._chat_jobs.pop(kind, None)
        e = self.e_chat[kind]
        text = clean_chat(e.get())
        ch = self._chat_settings()
        if ch.get(kind) != text:
            ch[kind] = text
            save_settings(self.settings)
        if tidy and e.get() != text:        # leaving the box: show what's kept
            self._entry_set(e, text)

    def _chat_try(self, kind):
        """Type the message in Roblox 3 seconds from now - time to switch."""
        self._chat_save(kind, True)
        text = clean_chat(self._chat_settings().get(kind, ""))
        if not text:
            self.lbl_chat.configure(text="That message is empty - nothing to "
                                         "type.", text_color=AMBER)
            return
        if self.running or self.calibrating or self.watching:
            self.lbl_chat.configure(text="Stop GlassMacro first - a run is "
                                         "using the keyboard.",
                                    text_color=AMBER)
            return
        if self._chat_try_job:
            try:
                self.after_cancel(self._chat_try_job)
            except Exception:
                pass

        def count(n):
            if n:
                self.lbl_chat.configure(
                    text=f"Switch to Roblox… typing it in {n}",
                    text_color=ACCENT)
                self._chat_try_job = self.after(1000, lambda: count(n - 1))
                return
            self._chat_try_job = None
            # Start (F1) during the countdown: the run has the keyboard now,
            # and typing into it would mix the two
            if self.running or self.calibrating or self.watching:
                self.lbl_chat.configure(text="A run started - nothing was "
                                             "typed.", text_color=AMBER)
                return
            if not focused():
                self.lbl_chat.configure(text="Roblox wasn't in front - "
                                             "nothing was typed.",
                                        text_color=AMBER)
                return
            self.lbl_chat.configure(text="Typing it in Roblox…",
                                    text_color=ACCENT)

            def still_ok():
                return focused() and not self.running

            def run():
                said = send_chat(text, still_ok)
                self._ui(lambda: self.lbl_chat.configure(
                    text="Typed it in Roblox." if said else
                    "Stopped halfway: Roblox stopped being in front.",
                    text_color=GREEN if said else AMBER))
            threading.Thread(target=run, daemon=True).start()
        count(3)

    def _chat(self, kind, log, ok=None):
        """Say the `kind` message ("start" or "rejoin") in Rivals chat, if
        chat is on and the message isn't empty. Worker thread only."""
        ch = self.settings.get("chat")
        if not isinstance(ch, dict) or ch.get("on") is not True:
            return False
        text = clean_chat(ch.get(kind, ""))
        if not text:
            return False
        ok = ok or (lambda: self.running and focused())
        if not ok():
            return False
        what = "start" if kind == "start" else "back in Free For All"
        said = send_chat(text, ok)
        log(f"chat: typed the {what} message" if said else
            f"chat: gave up on the {what} message - Roblox wasn't in front")
        return said

    # -- fun numbers
    def _paint_fun(self):
        try:
            v = self._stats_now()
            facts = fun_facts(v["total"], v["loadouts"], v["rejoins"],
                              v["runs"])
            self.lbl_fun.configure(text=facts[self._fun_i % len(facts)])
        except Exception:
            pass

    def _fun_next(self):
        self._fun_i += 1
        self._paint_fun()

    def _paint_upd(self, note, colour=None):
        """About's update line: what the last check found."""
        lbl = getattr(self, "lbl_upd", None)
        if lbl is None:
            return
        if note is None:
            on = self.settings.get("check_updates", True)
            note = ("Checks at start-up and every 12 hours." if on
                    else "Update checks are off.")
        elif note.startswith("update check: up to date"):
            note = f"Up to date · checked {time.strftime('%H:%M')}"
            colour = GREEN
        elif note.startswith("update check:"):
            note, colour = "Couldn't reach GitHub · it'll try again later.", \
                AMBER
        lbl.configure(text=note, text_color=colour or SUBTLE)

    def _check_now(self):
        """'Check now' on About: one check, on its own thread, only ever
        from this click."""
        if getattr(self, "_checking", False):
            return
        info = getattr(self, "_update_info", None)
        if info:                  # already found: don't announce it twice
            self._paint_upd(f"Update {info.get('version', '')} is out · "
                            f"click here to get it", ACCENT)
            return
        if not self.settings.get("check_updates", True):
            self._paint_upd("Turn on Check for updates first.", AMBER)
            return
        self._checking = True
        self.btn_check.configure(state="disabled", text="Checking…")

        def run():
            try:
                self._check_updates_once()
            except Exception:
                pass
            finally:
                self._ui(self._check_done)
        threading.Thread(target=run, daemon=True).start()

    def _check_done(self):
        self._checking = False
        self.btn_check.configure(state="normal", text="Check now")
        # the line _check_updates_once just painted (it posts before this)
        info = getattr(self, "_update_info", None)
        if info:
            self._toast(f"Update {info.get('version', '')} is out", "info",
                        ("Get it", self._open_update))
            return
        colour = self.lbl_upd.cget("text_color")
        self._toast(self.lbl_upd.cget("text"),
                    {GREEN: "ok", AMBER: "warn"}.get(colour, "info"))

    def _group(self, parent, title):
        lbl = ctk.CTkLabel(parent, text=title, text_color=MUTED, anchor="w",
                           font=self.F(11, semi=True), height=16)
        lbl.pack(fill="x", padx=4, pady=(16, 6))
        return lbl

    def _ghost(self, parent, text, command):
        return ctk.CTkButton(parent, text=text, width=84, height=30,
                             corner_radius=10, fg_color="transparent",
                             hover_color=CARD_HI, border_width=1,
                             border_color=LINE, text_color=TEXT,
                             text_color_disabled=MUTED,
                             font=self.F(12), command=command)

    def _switch_row(self, card, title, note, first=False, on=True,
                    command=None):
        if not first:
            ctk.CTkFrame(card, height=1, fg_color=HAIRLINE,
                         corner_radius=0).pack(fill="x", padx=1)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=10)
        sw = ctk.CTkSwitch(row, text="", width=40, switch_width=34,
                           switch_height=18, progress_color=ACCENT,
                           fg_color=LINE, button_color=TEXT,
                           button_hover_color=ACCENT_SOFT, command=command)
        sw.pack(side="right")
        if on:
            sw.select()
        else:
            sw.deselect()
        txt = ctk.CTkFrame(row, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(txt, text=title, text_color=TEXT, font=self.F(13),
                     anchor="w", height=18).pack(fill="x")
        sw.note = ctk.CTkLabel(txt, text=note, text_color=SUBTLE,
                               font=self.F(11), anchor="w", height=16)
        sw.note.pack(fill="x")
        return sw

    def _slider_to_entry(self, value):
        if self._slider_guard:
            return
        self.e_thresh.delete(0, "end")
        self.e_thresh.insert(0, f"{float(value):.2f}")

    def _entry_to_slider(self, _e=None):
        try:
            v = float(self.e_thresh.get().strip())
        except ValueError:
            return
        self._slider_guard = True
        try:
            self.sld_thresh.set(max(0.60, min(0.95, v)))
        finally:
            self._slider_guard = False

    # ---- auto detect preset (top of Settings) ----
    DETECT_IDLE = ("Reads your screen size, its shape and Windows scaling "
                   "and applies them, then checks your weapon setup and way "
                   "back still fit.")

    def _build_detect(self, sp):
        """One long bracketed bar, not a small ghost button - it is the
        first thing to press when something looks off. The checklist under it is
        only filled in once it has been pressed."""
        self._group(sp, "SCREEN PRESET")
        card = self._card(sp, corner_radius=14, border_color=ACCENT_DEEP)
        card.pack(fill="x")
        self._sheen(card)
        box = ctk.CTkFrame(card, fg_color="transparent")
        box.pack(fill="x", padx=14, pady=14)
        pic = emoji_image("\U0001F4BB", 96)
        if pic is not None:
            tall = self._px(20)
            pic = ImageTk.PhotoImage(pic.resize(
                (max(1, round(tall * pic.width / pic.height)), tall),
                Image.LANCZOS))
        self._detect_pic = pic
        fam, size = self._tkfont(15, semi=True)
        self.btn_detect = BracketBar(
            box, self._detect_text(), self._detect_preset, self._px,
            (fam, size, "bold" if self._font_name else "normal"), image=pic)
        self.btn_detect.pack(fill="x")
        self.lbl_detect = ctk.CTkLabel(
            box, text=self.DETECT_IDLE, text_color=SUBTLE, font=self.F(11),
            anchor="w", justify="left", wraplength=560)
        self.lbl_detect.pack(fill="x", pady=(10, 0))
        self._detect_rows = ctk.CTkFrame(box, fg_color="transparent")
        self._detect_notes = [self.lbl_detect]      # wrapped to fit
        self._detect_box = box
        self._detect_busy = False
        box.bind("<Configure>", lambda e: self._detect_wrap(e.width),
                 add="+")

    def _detect_wrap(self, width):
        """The summary spans the card; each note sits after its tile and
        leaves room for the link at the end of the row."""
        self._rewrap(width, self._detect_notes[:1])
        self._rewrap(width, self._detect_notes[1:], indent=160)

    def _detect_text(self, busy=False):
        word = "Detecting..." if busy else "Auto-Detect & Apply Screen Preset"
        return word if self._detect_pic is not None else "\U0001F4BB  " + word

    def _detect_preset(self):
        """The button: a short "Detecting..." so a press visibly does
        something, then the checklist."""
        if self._detect_busy:
            return
        self._detect_busy = True
        self.btn_detect.set(self._detect_text(busy=True), enabled=False)
        self.after(450, self._detect_done)

    def _detect_done(self):
        try:
            self._detect_now()
        finally:
            self._detect_busy = False
            self.btn_detect.set(self._detect_text(), enabled=True)

    def _detect_now(self, at_open=False):
        """Detect the screen and apply what fits it - the button, and by
        itself at open. (sw, sh, pct, ok)."""
        (sw, sh), pct = screen_size(), display_scaling()
        # Apply: a way back taught on another screen shape goes, so the
        # built-in route (the owner's own) is the one in use and shown
        gone = [] if self.running else preset_misfits(sw, sh, self.cal)
        if gone:
            for key in gone:
                self.cal.pop(key, None)
            save_cal(self.cal)
            self._show_ffa()
            self.log("auto detect: the way back was taught on another "
                     "screen shape - switched to the built-in route")
        rows = detect_preset(sw, sh, pct, self.cal, ai=ai_available())
        summary, ok = preset_summary(sw, sh, pct, rows)
        # the same repaint _recheck_display does: sidebar foot, About,
        # the Weapons guide's warning
        self._screen_ok, self._scaling = screen_supported(sw, sh), pct
        self._paint_res(sw, sh, pct)
        self._paint_guide_warning()
        if (ok is not False and not self.running and self._state_title
                in ("Lower Windows scaling", "Made for widescreens")):
            self._show_cal()                 # back to Ready
        self._paint_detect(rows, summary, ok)
        bad = [r[2].lower() for r in rows if r[1] is False]
        if at_open:
            pass                        # _warn_display already said what's off
        elif bad:
            self.log(f"heads up: auto detect found {len(bad)} to fix "
                     f"({', '.join(bad)}) on {sw}x{sh} at {pct}%")
        else:
            self.log(f"screen check: {sw}x{sh} at {pct}% "
                     f"({aspect_name(sw, sh)}) - all good")
        return sw, sh, pct, ok

    def _detect_at_open(self, tries=30):
        """A moment after opening, detect the screen by itself - so a new
        download is set for its screen without pressing anything. Waits
        until the window is actually showing (it may open minimised)."""
        try:
            if not self.winfo_viewable():
                if tries:
                    self.after(2000, self._detect_at_open, tries - 1)
                return
            self._announce_screen()
        except Exception:
            pass

    def _announce_screen(self):
        """Detect and apply; say so (log + note) the first time, and again
        only when the screen or its scaling changed since."""
        sw, sh, pct, ok = self._detect_now(at_open=True)
        seen = [sw, sh, pct]
        if self.settings.get("screen_seen") == seen:
            return
        self.settings["screen_seen"] = seen
        save_settings(self.settings)
        if ok is False:
            return                      # _warn_display has said what's wrong
        taught = (self.cal or {}).get("ffa_path")
        if taught and not owner_route(taught, sw, sh):
            self.log(f"screen detected: {sw}x{sh} at {pct}% - using the way "
                     f"back you taught")
        elif creator_screen(sw, sh, pct):
            self.log(f"screen detected: {sw}x{sh} at {pct}% - same screen and "
                     f"scale as GlassMacro's owner, so the owner's own way "
                     f"into FFA is set")
            self._toast("Same screen and scale as GlassMacro's owner · the "
                        "owner's way into FFA is set", "ok",
                        pic=self._owner_pic(), ms=self.SCREEN_TOAST_MS)
        else:
            self.log(f"screen detected: {sw}x{sh} at {pct}% - the owner's way "
                     f"into FFA, fitted to this screen")
            self._toast(f"Screen detected · {sw}×{sh} at {pct}% · the "
                        f"owner's way into FFA fits it", "ok",
                        ms=self.SCREEN_TOAST_MS)

    def _owner_pic(self):
        """The owner line's emoji as a colour picture (Tk draws emoji grey),
        or None if the emoji font is missing."""
        if not hasattr(self, "_owner_img"):
            pic = emoji_image(OWNER_EMOJI, 64)
            tall = 16
            self._owner_img = None if pic is None else ctk.CTkImage(
                light_image=pic, dark_image=pic,
                size=(max(1, round(tall * pic.width / pic.height)), tall))
        return self._owner_img

    def _paint_detect(self, rows, summary, ok):
        text, pic = summary, None
        if summary.endswith(OWNER_EMOJI):
            pic = self._owner_pic()
            if pic is not None:
                text = summary[:-len(OWNER_EMOJI)].rstrip() + " "
        self.lbl_detect.configure(
            text=text, image=pic, compound="right",
            font=self.F(12, semi=True),
            text_color=GREEN if ok else AMBER if ok is False else ACCENT)
        if pic is None:
            self.lbl_detect._label.configure(image="")   # CTk keeps an old one
        for w in self._detect_rows.winfo_children():
            w.destroy()
        del self._detect_notes[1:]
        if not self._detect_rows.winfo_manager():
            self._detect_rows.pack(fill="x", pady=(4, 0))
        for key, good, title, note in rows:
            glyph, fill, colour = (("✓", GREEN_DIM, GREEN) if good else
                                   ("!", AMBER_DIM, AMBER) if good is False
                                   else ("•", ACCENT_DIM, ACCENT))
            row = ctk.CTkFrame(self._detect_rows, fg_color="transparent")
            row.pack(fill="x", pady=(8, 0))
            ctk.CTkLabel(row, text=glyph, width=28, height=28,
                         corner_radius=9, fg_color=fill, text_color=colour,
                         font=self.F(12, semi=True, family=self._fam_sym)
                         ).pack(side="left", anchor="n")
            fix = self._detect_fix(key, good)
            if fix:
                text, go = fix
                link = ctk.CTkLabel(row, text=text, text_color=ACCENT,
                                    font=self.F(11, semi=True), height=16,
                                    cursor="hand2")
                link.pack(side="right", anchor="n", pady=(1, 0))
                link.bind("<Button-1>", lambda _e, g=go: g())
            txt = ctk.CTkFrame(row, fg_color="transparent")
            txt.pack(side="left", fill="x", expand=True, padx=(12, 0))
            ctk.CTkLabel(txt, text=title, text_color=TEXT, anchor="w",
                         height=16, font=self.F(13, semi=True)).pack(fill="x")
            n = ctk.CTkLabel(txt, text=note, text_color=SUBTLE, anchor="w",
                             justify="left", font=self.F(11))
            n.pack(fill="x")
            self._detect_notes.append(n)
        w = self._detect_box.winfo_width()
        if w > 1:
            self._detect_wrap(w)

    def _detect_fix(self, key, good):
        """The link at the end of a row that needs something done."""
        if good is True:
            return None
        if key == "scaling":
            return "Display settings ›", self._open_display_settings
        if key == "weapons":
            return (("Redo setup ›" if good is False else
                     "Set up ›"), lambda: self._show_page("weapons"))
        return None

    def _open_display_settings(self):
        try:
            os.startfile("ms-settings:display")
        except Exception as exc:
            self.log(f"couldn't open display settings: {exc}")

    # ---- screen checks ----
    def _paint_res(self, sw, sh, pct):
        screen_ok = screen_supported(sw, sh)
        scale_ok = scaling_supported(sh, pct)
        if screen_ok and scale_ok:
            text, colour = (f"{sw}\u00d7{sh}" if pct == 100 else
                            f"{sw}\u00d7{sh} \u00b7 {pct}%"), MUTED
        elif scale_ok:
            text, colour = (f"{sw}\u00d7{sh} \u00b7 made for "
                            f"widescreens"), AMBER
        elif screen_ok:
            text, colour = (f"{pct}% scaling \u00b7 needs "
                            f"{best_scaling(sh)}% or less"), AMBER
        else:
            text, colour = (f"{sw}\u00d7{sh} at {pct}% \u00b7 not "
                            f"supported"), AMBER
        self.lbl_res.configure(text=text, text_color=colour)
        about = getattr(self, "lbl_res_about", None)    # the About page's
        if about is not None:
            about.configure(text=text, text_color=SUBTLE if colour == MUTED
                            else colour)

    def _paint_guide_warning(self):
        problems = []
        if not self._screen_ok:
            sw, sh = screen_size()
            problems.append(f"This screen is {sw}\u00d7{sh}. GlassMacro works "
                            f"on widescreens: 16:9 (like 1920\u00d71080), "
                            f"16:10 and 21:9 ultrawide.")
        tall = screen_size()[1]
        if not scaling_supported(tall, self._scaling):
            problems.append(f"Windows scaling is {self._scaling}%, too much "
                            f"for this screen. Set it to "
                            f"{best_scaling(tall)}% or less: Settings \u203a "
                            f"System \u203a Display \u203a Scale.")
        if problems:
            self.lbl_warn.configure(text="\n".join(problems))
            if not self._warn_box.winfo_manager():
                self._warn_box.pack(fill="x", pady=(12, 0),
                                    before=self._guide_prog)
        elif self._warn_box.winfo_manager():
            self._warn_box.pack_forget()

    def _recheck_display(self):
        """Every few seconds: did the screen size or Windows scaling change?
        Without this, a warning stayed up after the user had fixed it -
        and during setup there is no Start to press to re-check."""
        (sw, sh), pct = screen_size(), display_scaling()
        ok = screen_supported(sw, sh)
        if ok == self._screen_ok and pct == self._scaling:
            return
        self._screen_ok = ok
        if ok and scaling_supported(sh, pct):
            self._scaling = pct
            self._paint_res(sw, sh, pct)
            self._paint_guide_warning()
            self.log(f"screen check: {sw}x{sh} at {pct}% - all good now")
            if not self.running and self._state_title in (
                    "Lower Windows scaling", "Made for widescreens"):
                self._show_cal()             # back to Ready
        else:
            self._warn_display()             # logs, and repaints the header
            self._paint_guide_warning()

    def _notify(self, headline, details, settings=True):
        """Windows' warning pop-up with the Foreground sound - at most one a
        minute, and never two at once. On its own thread, so the window and
        the macro carry on behind it."""
        if not hasattr(self, "_popup"):
            self._popup = WarningPopup()
        pop = self._popup
        if pop.open or time.time() - pop.last < NOTIFY_GAP:
            return
        pop.last = time.time()

        def run():
            try:
                choice = pop.show("GlassMacro", headline, details,
                                  settings_button=settings)
            except Exception as exc:
                self._ui(lambda e=str(exc): self.log(
                    f"could not show the warning pop-up: {e}"))
                return
            if choice == "settings":
                try:
                    os.startfile("ms-settings:display")
                except Exception:
                    pass
            self._ui(lambda c=choice: self.log(
                f"warning pop-up shown: {headline} ({c or 'not shown'})"))
        threading.Thread(target=run, daemon=True).start()

    def _warn_old_setup(self, sw, sh, pct):
        """The weapon setup is three spots and two small pictures taken on ONE
        layout. Windows scaling changes the size of the tiles (4-9% bigger at
        125-150%), so a setup made before a change no longer matches. Say so,
        rather than sit in a match never picking a weapon."""
        if same_layout((self.cal or {}).get("layout"),
                       layout_tag(sw, sh, pct)):
            return
        if ai_available():
            self.log("AI setup: the screen changed since the weapon setup - "
                     "the AI reads the weapon picker again when a run starts")
            return
        self.log("heads up: the weapon setup was made on a different screen "
                 "layout - redo the weapon setup so the picker is recognised")
        self._notify("Redo the weapon setup",
                     "Your screen or its Windows scaling changed since you "
                     "set up your weapons, so GlassMacro can't recognise the "
                     "weapon picker any more.\n\n"
                     "Redo the weapon setup - it only takes three hovers.")

    def _warn_display(self):
        """A heads-up for each thing about this screen GlassMacro can't
        handle. Runs at open and on every Start; _recheck_display keeps it
        current in between."""
        (sw, sh), pct = screen_size(), display_scaling()
        self._scaling = pct
        if not screen_supported(sw, sh):
            self.log(f"heads up: this screen is {sw}x{sh} - GlassMacro is made "
                     f"for widescreens (16:9, 16:10 and 21:9), so clicks may "
                     f"miss")
        if not scaling_supported(sh, pct):
            most = best_scaling(sh)
            self.log(f"heads up: Windows scaling is {pct}% - on this screen "
                     f"GlassMacro needs {most}% or less (Settings > System > "
                     f"Display > Scale), so clicks may miss")
            self._notify(f"Windows scaling is {pct}%",
                         f"That is too much for a {sw}\u00d7{sh} screen: "
                         "Roblox's menus get too crowded for GlassMacro to "
                         "read.\n\n"
                         f"Set it to {most}% or less in Settings \u203a "
                         "System \u203a Display \u203a Scale.")
        elif not screen_supported(sw, sh):
            self._notify(f"This screen is {sw}\u00d7{sh}",
                         "GlassMacro works on widescreens - 16:9 (like "
                         "1920\u00d71080 or 2560\u00d71440), 16:10 and 21:9 "
                         "ultrawide - so on this one its clicks may land in "
                         "the wrong place.")
        else:
            self._warn_old_setup(sw, sh, pct)
        try:
            self._screen_ok = screen_supported(sw, sh)
            self._paint_res(sw, sh, pct)
            self._paint_guide_warning()
        except Exception:
            pass

    # ---- updates ----
    def _update_switched(self):
        self.settings["check_updates"] = bool(self.sw_update.get())
        save_settings(self.settings)
        self._paint_upd(None)

    def _update_worker(self):
        """Background thread: ask GitHub now and every UPDATE_EVERY seconds.
        Only touches the UI through _ui()."""
        time.sleep(4)                     # let the window settle first
        # Check now on About may find it first: then this loop is done too
        while not (getattr(self, "_update_info", None)
                   or self._check_updates_once()):
            time.sleep(UPDATE_EVERY)

    def _check_updates_once(self):
        """True once a newer release has been found and shown."""
        if not self.settings.get("check_updates", True):
            return False
        info = release_info()
        found = (info["version"], info["page"]) if info else None
        if found and version_tuple(found[0]) > version_tuple(APP_VER):
            self._ui(lambda f=found, i=info: self._show_update(*f, info=i))
            return True                   # one notice is enough
        # one quiet line on the Log page / log.txt, so "did it even check?" has
        # an answer - the feed ignores it
        if not found:
            note = "update check: couldn't reach GitHub - will try later"
        elif version_tuple(found[0]) < version_tuple(APP_VER):
            note = (f"update check: up to date - this copy ({APP_VER}) is "
                    f"newer than GitHub's {found[0]}")
        else:
            note = f"update check: up to date (latest on GitHub is {found[0]})"
        self._ui(lambda n=note: (self.log(n), self._paint_upd(n)))
        return False

    def _show_update(self, version, url, info=None):
        prev = getattr(self, "_update_info", None)
        if prev and prev.get("version") == version:
            return      # Check now and the background check both found it
        self._update_url = url
        self._update_info = info or {"version": version, "page": url,
                                     "zip": None, "sha256": None}
        self.lnk_update.configure(text=f"Update {version} available \u203a")
        self.lbl_res.pack_forget()
        self.lnk_update.pack(side="left", padx=20)
        self._paint_upd(f"Update {version} is out · click here to get it",
                        ACCENT)
        self._paint_badges()
        self.log(f"update available: GlassMacro {version}")
        self._ask_update()

    def _open_update(self):
        """The header link: ask again, the same way - or, after Later, offer
        the update that is already downloaded."""
        if getattr(self, "_updating", False):
            return
        ready = getattr(self, "_update_ready", None)
        if ready and os.path.isfile(ready):
            if self.running:
                self._toast("Stop GlassMacro first, then install", "warn")
                return
            self._updating = True
            threading.Thread(target=self._offer_install, args=(
                self._update_info, ready), daemon=True).start()
            return
        self._update_asked = False
        self._ask_update()

    def _open_discord(self):
        try:
            os.startfile(DISCORD_URL)
        except Exception as exc:
            self.log(f"could not open the Discord link: {exc}")

    def _open_release_page(self):
        try:
            os.startfile(self._update_url)
        except Exception as exc:
            self.log(f"could not open the release page: {exc}")

    def _ask_update(self):
        """'An update is available - do you want to update?'. Never while a
        run is going: that would end someone's AFK session - it waits for
        the run to stop instead (see _tick)."""
        info = getattr(self, "_update_info", None)
        if not info or getattr(self, "_updating", False):
            return
        if self.running:
            self._update_pending = True
            return
        if getattr(self, "_update_asked", False):
            return
        if not hasattr(self, "_popup"):
            self._popup = WarningPopup()
        pop = self._popup
        if pop.open:
            # another pop-up (a screen warning) is up - ask once it's gone,
            # rather than never
            self.after(3000, self._ask_update)
            return
        self._update_asked = True
        self._update_pending = False

        def run():
            pop.open, pop.last = True, time.time()
            try:
                choice = ask_to_update(info["version"],
                                       notes_text(info.get("notes")),
                                       info.get("page"))
            except Exception as exc:
                choice = None
                self._ui(lambda e=str(exc): self.log(
                    f"could not show the update pop-up: {e}"))
            finally:
                pop.open = False
            self._ui(lambda c=choice: self._update_answer(c))
        threading.Thread(target=run, daemon=True).start()

    def _update_answer(self, choice):
        self.log(f"update pop-up: {choice or 'not shown'}")
        if choice != "yes":
            return
        if self.running:
            # they said yes, then started a run before clicking it - keep the
            # yes and update the moment the run stops (see _tick)
            self._update_yes_pending = True
            self.log("update: will install when this run stops")
            return
        self._start_update()

    def _can_self_update(self):
        """Only a built app can replace itself, and only somewhere it may
        write. Anything else: the release page does it by hand."""
        if not getattr(sys, "frozen", False):
            return False
        if not update_sources(self._update_info):
            return False
        here = os.path.dirname(own_exe())
        probe = os.path.join(here, ".glassmacro-write-test")
        try:
            with open(probe, "w") as fh:
                fh.write("ok")
            os.remove(probe)
            return True
        except OSError:
            return False

    def _start_update(self):
        if self.running or getattr(self, "_updating", False):
            return
        if not self._can_self_update():
            self.log("update: this copy can't update itself - opening the "
                     "download page")
            self._open_release_page()
            return
        self._updating = True
        info = self._update_info
        self.set_state(f"Updating to {info['version']}",
                       "Downloading \u00b7 0%", ACCENT)
        threading.Thread(target=self._update_job, args=(info,),
                         daemon=True).start()

    def _update_job(self, info):
        """Worker thread: download, check and unpack behind the "Updating..."
        box, then hand over to the new version once Install is pressed. Any
        failure, Cancel or Later: nothing changes."""
        win = None
        try:
            win = UpdateWindow(info["version"])
            if not win.open() and not win.cancelled:
                win = None                # no box: update the way 1.3.2 did
            os.makedirs(UPDATE_DIR, exist_ok=True)
            shown = [-1]

            def progress(done, total):
                if win and win.cancelled:
                    raise RuntimeError("cancelled")     # ends the download
                pct = int(done * 100 / total) if total else 0
                if pct != shown[0]:
                    shown[0] = pct
                    mb = f" of {total / 1048576:.0f} MB" if total else ""
                    self._ui(lambda p=pct, m=mb: self.set_state(
                        f"Updating to {info['version']}",
                        f"Downloading \u00b7 {p}%{m}", ACCENT))
                    if win:
                        win.progress(pct, f"Downloading \u00b7 {pct}%{mb}")
            got = None
            for kind, url, sha in update_sources(info):
                path = os.path.join(UPDATE_DIR,
                                    f"GlassMacro-v{info['version']}.{kind}")
                shown[0] = -1
                if download_update(url, sha, path, progress):
                    got = (kind, path)
                    break
                if win and win.cancelled:
                    break
                self._ui(lambda k=kind: self.log(
                    f"update: the {k} download didn't arrive in one piece"))
            if win and win.cancelled:
                self._drop_download()
                self._updating = False
                self._ui(self._update_cancelled)
                return
            if not got:
                raise RuntimeError("the download didn't arrive in one piece")
            kind, dl_path = got
            self._ui(lambda k=kind: self.set_state(
                f"Updating to {info['version']}",
                "Unpacking..." if k == "zip" else "Getting it ready...",
                ACCENT))
            if win:
                win.progress(100, "Unpacking..." if kind == "zip"
                             else "Getting it ready...")
            new_exe = stage_update_patiently(
                dl_path, os.path.join(UPDATE_DIR, "new"),
                on_wait=lambda n: self._ui(lambda: self.set_state(
                    f"Updating to {info['version']}",
                    "Waiting for Windows to check the download...", ACCENT)),
                stage=stage_exe_update if kind == "exe" else None)
            try:
                os.remove(dl_path)
            except OSError:
                pass
            if not new_exe:
                raise RuntimeError("the download wasn't a GlassMacro build")
            if win and win.cancelled:
                self._drop_download()
                self._updating = False
                self._ui(self._update_cancelled)
                return
        except Exception as exc:
            if win:
                win.close()
            self._updating = False
            self._ui(lambda e=str(exc): self._update_failed(e))
            return
        self._offer_install(info, new_exe, win)

    def _offer_install(self, info, new_exe, win=None):
        """Worker thread: "Your update is ready to install." - and on Install
        hand over to the new version and close. Later keeps it: the link at
        the bottom left then says Install."""
        try:
            self._ui(lambda: self.set_state(
                "Your update is ready", f"Press Install to get "
                f"{info['version']}.", ACCENT))
            if win is None and getattr(self, "_update_ready", None):
                win = UpdateWindow(info["version"])
                if not win.open("ready"):
                    win = None
            if win:
                play_foreground_sound()
                choice = win.ask_install()
                self._ui(lambda c=choice: self.log(f"update ready: {c}"))
                if choice != "install":
                    self._updating = False
                    self._update_ready = new_exe
                    self._ui(self._update_later)
                    return
            here, name = os.path.split(own_exe())
            subprocess.Popen(
                [new_exe, "--finish-update", here, str(os.getpid()), APP_VER,
                 name],
                cwd=os.path.dirname(new_exe), close_fds=True,
                creationflags=0x00000008 | 0x00000200)  # DETACHED, NEW_GROUP
            self._ui(lambda: self.log(
                f"update: handing over to {info['version']} - GlassMacro "
                f"will reopen by itself"))
            self._ui(self._close)
        except Exception as exc:
            self._updating = False
            self._ui(lambda e=str(exc): self._update_failed(e))

    @staticmethod
    def _drop_download():
        """After Cancel: no 58 MB left behind."""
        shutil.rmtree(os.path.join(UPDATE_DIR, "new"), ignore_errors=True)
        try:
            for name in os.listdir(UPDATE_DIR):
                if re.fullmatch(r"GlassMacro-v[\d.]+\.(zip|exe)(\.part)?", name):
                    os.remove(os.path.join(UPDATE_DIR, name))
        except OSError:
            pass

    def _update_cancelled(self):
        self.log("update: cancelled - nothing changed")
        self.set_state("Ready", "The update was cancelled. Nothing changed.")

    def _update_later(self):
        version = self._update_info["version"]
        self.lnk_update.configure(text=f"Install update {version} \u203a")
        self.set_state("Ready", f"Update {version} is downloaded. Install it "
                                f"at the bottom left whenever you want.")

    def _update_failed(self, why):
        self.log(f"update failed: {why}")
        self.set_state("Update didn't work",
                       "Nothing changed. Opening the download page instead.",
                       RED)
        self._open_release_page()

    def _after_update(self):
        """First start after an update: say so, and tidy the staging folder
        once the hand-over process has had time to exit."""
        flag = os.path.join(UPDATE_DIR, "updated.txt")
        try:
            with open(flag, encoding="utf-8") as fh:
                old = fh.read().strip()
            os.remove(flag)
        except OSError:
            return          # not just updated: never touch the staging folder,
            #                 a hand-over might be running from it right now
        self.log(f"updated: GlassMacro {old} -> {APP_VER}")
        if (version_tuple(old) or (0,)) < NOTES_IN_POPUP_FROM:
            # its update pop-up had no notes in it: show them now, once
            self._whats_new()

        def tidy():
            time.sleep(20)
            # reopened by an older hand-over, this app may be standing in
            # the staging folder itself - step out, or it can't be deleted
            here = os.path.dirname(own_exe())
            try:
                if os.path.abspath(os.getcwd()).lower().startswith(
                        os.path.abspath(UPDATE_DIR).lower()):
                    os.chdir(here)
            except OSError:
                pass
            shutil.rmtree(os.path.join(UPDATE_DIR, "new"), ignore_errors=True)
            for name in (FILES_DIR, "_internal"):
                shutil.rmtree(os.path.join(here, name + ".old"),
                              ignore_errors=True)
        threading.Thread(target=tidy, daemon=True).start()

    def _whats_new(self):
        """Right after an update from a version whose update pop-up had no
        notes (1.3.0 and older): show this version's release notes from
        GitHub once ("GlassMacro is now v1.3.1." + What's new). Skipped
        quietly with no network, no notes, a run already going, or update
        checks turned off (then GlassMacro never contacts GitHub)."""
        if not self.settings.get("check_updates", True):
            return
        if not hasattr(self, "_popup"):
            self._popup = WarningPopup()
        pop = self._popup

        def run():
            info = release_info(tag=APP_VER)
            notes = notes_text((info or {}).get("notes"))
            # another pop-up (the screen check at open) goes first
            end = time.time() + WHATS_NEW_WAIT
            while pop.open and time.time() < end:
                time.sleep(0.5)
            if not notes or self.running or pop.open:
                return
            pop.open, pop.last = True, time.time()
            try:
                show_whats_new(APP_VER, notes, (info or {}).get("page"))
                self._ui(lambda: self.log(
                    f"showed what's new in {APP_VER}"))
            except Exception as exc:
                self._ui(lambda e=str(exc): self.log(
                    f"could not show what's new: {e}"))
            finally:
                pop.open = False
        threading.Thread(target=run, daemon=True).start()

    def open_data(self):
        try:
            os.startfile(DATA_DIR)
        except Exception as exc:
            self.log(f"could not open the data folder: {exc}")

    # ------------------------------------------------------ live pieces --
    def set_state(self, title, detail="", colour=None):
        if title != self._state_title:
            self._state_title = title
            self._state_since = time.time()
        self.lbl_state.configure(text=title)
        self.lbl_detail.configure(text=detail)
        self._state_detail = detail
        self._dot_colour = colour or MUTED
        self._paint_dot()
        self._paint_pill()

    def _status(self, text, colour):
        """RUNNING / IDLE / WATCHING. Only the dot shows it now - the old
        header pill said the same thing as the card, and they could briefly
        disagree."""
        self._run_mode = text
        if text != "RUNNING":
            self._dot_colour = colour if text == "WATCHING" else MUTED
        self._paint_dot()
        self._paint_pill()

    def _pulsing(self):
        return (self._run_mode in ("RUNNING", "WATCHING")
                and self._dot_colour in (GREEN, ACCENT, AMBER))

    def _paint_dot(self):
        try:
            self.dotc.itemconfigure(self._core, fill=self._dot_colour)
            if not self._pulsing():
                c = self._px(16) / 2
                self.dotc.coords(self._halo, c, c, c, c)
        except Exception:
            pass

    # ---- motion: one clock for everything that moves ----
    def _motion(self):
        """Settings > Animations. Off = nothing slides, fades or breathes."""
        return self.settings.get("motion", True) is not False

    def _shimmer_mode(self):
        """What the header hairline shows: None, "run", "amber" (paused or
        recovering) or ("bar", percent) while an update downloads."""
        if getattr(self, "_updating", False):
            m = re.search(r"Downloading · (\d+)%", self._state_detail)
            return ("bar", min(100, int(m.group(1)))) if m else "run"
        if self._run_mode == "RUNNING":
            if self._state_title == "Paused" or self._dot_colour in (AMBER,
                                                                     RED):
                return "amber"
            return "run"
        return None

    def _anim_delay(self):
        """How soon the clock ticks again: 40 ms while the shimmer runs, 60
        while only a dot breathes, 300 when nothing moves (idle, minimised,
        or Animations off) - so an idle window costs next to nothing."""
        try:
            if not self._motion() or self.state() in ("iconic", "withdrawn"):
                return 300
        except Exception:
            return 300
        if self._shimmer_mode():
            return 40
        if self._pulsing() or self._pill_pulse:
            return 60
        return 300

    def _animate(self):
        """The one animation clock: the hero dot's halo, the pill's dot and
        the shimmer along the header line. Only moves and recolours canvas
        items made once at start-up - nothing is created here."""
        delay = 300
        try:
            delay = self._anim_delay()
            now = time.perf_counter()          # tests patch time.time
            live = delay < 300
            self._anim_halo(now if live and self._pulsing() else None)
            self._anim_pill(now if live and self._pill_pulse else None)
            self._anim_shimmer(now if live else None)
        except Exception:
            pass
        self._anim_delay_now = delay
        self.after(delay, self._animate)

    def _anim_halo(self, now):
        c = self._px(16) / 2
        if now is None:
            if "halo" not in self._anim_rest:
                self._anim_rest.add("halo")
                self.dotc.coords(self._halo, c, c, c, c)
            return
        self._anim_rest.discard("halo")
        period = 2.4 if self._dot_colour == AMBER else 1.6
        t = (now / period) % 1.0
        rad = self._px(4) + self._px(4) * t
        self.dotc.coords(self._halo, c - rad, c - rad, c + rad, c + rad)
        self.dotc.itemconfigure(
            self._halo, fill=blend(blend(self._dot_colour, CARD, 0.45), CARD,
                                   t))

    def _anim_pill(self, now):
        dot, fill = self._pill_colours
        if now is None:
            if "pill" not in self._anim_rest:
                self._anim_rest.add("pill")
                self.pill_dot.itemconfigure(self._pill_core, fill=dot)
            return
        self._anim_rest.discard("pill")
        k = 0.5 - 0.5 * math.cos(2 * math.pi * ((now / 1.6) % 1.0))
        self.pill_dot.itemconfigure(self._pill_core,
                                    fill=blend(dot, fill, 0.6 * k))

    def _anim_shimmer(self, now):
        """17 soft steps of a ramp, sliding along the 2px line; amber while
        paused or recovering; a plain progress bar while an update
        downloads."""
        hair = self.hair
        mode = self._shimmer_mode() if now is not None else None
        h = self._px(2)
        if mode is None:
            if "shim" not in self._anim_rest:
                self._anim_rest.add("shim")
                self._shim_mode = None
                for r in self._shim + [self._shim_bar]:
                    hair.coords(r, -99, 0, -98, h)
            return
        self._anim_rest.discard("shim")
        w = max(1, hair.winfo_width())
        if isinstance(mode, tuple):            # downloading: how far along
            if self._shim_mode != "bar":
                self._shim_mode = "bar"
                for r in self._shim:
                    hair.coords(r, -99, 0, -98, h)
            hair.coords(self._shim_bar, 0, 0, w * mode[1] / 100.0, h)
            return
        if self._shim_mode != mode:            # recolour only on a change
            self._shim_mode = mode
            lo, hi = SHIMMER_AMBER if mode == "amber" else SHIMMER_RUN
            mid = (SHIMMER_RECTS - 1) / 2
            for i, r in enumerate(self._shim):
                t = 1 - abs(i - mid) / mid
                hair.itemconfigure(r, fill=blend(lo, hi, t * t))
            hair.coords(self._shim_bar, -99, 0, -98, h)
        seg = self._px(10)
        band = seg * SHIMMER_RECTS
        speed = self._px(300)                  # px a second
        x = (now * speed) % (w + band) - band
        for i, r in enumerate(self._shim):
            hair.coords(r, x + i * seg, 0, x + (i + 1) * seg, h)

    def _show_playtime(self, secs, live=False):
        """The big number. None = never run; live = counting now; otherwise
        the last run, dimmed, so stopping does not wipe it to zero."""
        n = self._num
        if secs is None:
            self.lbl_play_cap.configure(text="PLAYTIME")
            for lbl, t in zip(n, ("—", "", "", "")):
                lbl.configure(text=t)
            n[0].configure(text_color=MUTED)
            # a CTkProgressBar at 0 still draws a nub; hide it in the track
            self.bar_hour.configure(progress_color=HAIRLINE)
            self.bar_hour.set(0)
            self.lbl_play_sub.configure(
                text="Counts once you press Start")
            return
        s = int(secs)
        if s >= 3600:
            parts = (str(s // 3600), "h", f"{s % 3600 // 60:02d}", "m")
        else:
            parts = (str(s // 60), "m", f"{s % 60:02d}", "s")
        colour = TEXT if live else SUBTLE
        for lbl, t in zip(n, parts):
            lbl.configure(text=t)
        n[0].configure(text_color=colour)
        n[2].configure(text_color=colour)
        self.lbl_play_cap.configure(text="PLAYTIME" if live else "LAST RUN")
        for v in (self.val_picks, self.val_joins, self.val_recov):
            key = "bump:%d" % id(v)
            if live and key in self._tweens:    # mid-flash: let it finish
                continue
            # stopped: a flash still going would end on the live colour
            job = self._tweens.pop(key, None)
            if job:
                try:
                    self.after_cancel(job[0])
                except Exception:
                    pass
            v.configure(text_color=colour)
        if live:
            self.bar_hour.configure(progress_color=ACCENT)
            self.bar_hour.set((s % 3600) / 3600.0)
            left = 60 - (s % 3600) // 60
            self.lbl_play_sub.configure(
                text=f"{left}m to {s // 3600 + 1}h")
        else:
            self.bar_hour.configure(progress_color=HAIRLINE)
            self.bar_hour.set(0)
            end = (self._last_run or {}).get("end", "")
            self.lbl_play_sub.configure(text=f"ended {end}" if end else "")

    def _tick(self):
        """Once a second, main thread: playtime, 'since', setup countdown."""
        try:
            now = time.time()
            self._ticks = getattr(self, "_ticks", 0) + 1
            if self._ticks % 5 == 0:
                try:
                    self._recheck_display()
                except Exception:
                    pass
            if self.running and self.session_start:
                self._run_t0 = self.session_start
                self._was_running = True
                self._show_playtime(now - self.session_start, live=True)
                self._live_tick(now)
            elif self._was_running:
                # stopped - by Stop (key or button), or the worker erroring
                self._was_running = False
                keep_awake(False)
                self._apply_topmost()
                if getattr(self, "_update_yes_pending", False):
                    self._update_yes_pending = False
                    self.after(1500, self._start_update)
                elif getattr(self, "_update_pending", False):
                    self.after(1500, self._ask_update)
                self._last_run = {"secs": now - (self._run_t0 or now),
                                  "end": time.strftime("%H:%M")}
                self._show_playtime(self._last_run["secs"], live=False)
                if self._live_run:
                    # a moment later, so an error line the worker queued just
                    # before it stopped has been read first
                    self.after(200, lambda n=now, r=self._last_run["secs"],
                               s=self._run_seq: self._run_ended(n, ran=r,
                                                                seq=s))
            if self.running and self._state_since:
                self.lbl_since.configure(text="since " + time.strftime(
                    "%H:%M", time.localtime(self._state_since)))
            else:
                self.lbl_since.configure(text="")
            if self._ticks % 5 == 0 or self._live_run:
                today = self._today_text()
                if self.val_today.cget("text") != today:
                    self.val_today.configure(text=today)
            if self._page == "stats":
                self._paint_stats()
            if self._setup_active and self._guide["t0"]:
                # no countdown: the setup worker only checks its time limit
                # when a key arrives, so a clock reaching 0:00 would be a lie
                self._guide_status("Esc cancels · take your time",
                                   SUBTLE)
            self._paint_pill()
        except Exception:
            pass
        self.after(1000, self._tick)

    # A friendly reading of the log. Every path through the macro already logs
    # what it is doing, so the card and the feed follow the log instead of the
    # worker being re-plumbed - the tested behaviour stays exactly as it is.
    # First match wins, so the more specific phrases come first. "{n}" in a
    # detail is filled with the first number in the log line.
    STATUS_RULES = (
        ("RUN ENDED - Roblox says", "Kicked or banned",
         "Roblox kicked you, so it stopped for good. The Log page has the "
         "message.", "RED", None),
        ("RUN ENDED - ", "Stopped, not rejoining",
         "It couldn't be sure this wasn't a kick. The Log page says more.",
         "RED", None),
        ("Roblox keeps disconnecting", "Roblox keeps disconnecting",
         "Waiting a while before it tries again.", "RED", None),
        ("stopped on an error", "Stopped on an error",
         "The Log page says what happened.", "RED", None),
        ("Roblox closed - reopening Rivals", "Reopening Rivals",
         "Roblox closed, so it's starting Rivals again.", "AMBER", None),
        ("Roblox keeps closing", "Roblox keeps closing",
         "It won't reopen it again this hour.", "RED", None),
        ("Roblox froze", "Restarting Roblox",
         "The game froze, so it's starting fresh.", "AMBER", None),
        ("Roblox keeps freezing", "Roblox keeps freezing",
         "It won't restart it again this hour.", "RED", None),
        ("just playing", "In a match", "Picked up where you were.",
         "GREEN", None),
        ("choosing loadout", "Picking a loadout",
         "Grenade Launcher, then Random.", "ACCENT", None),
        ("done, back to jumping", "In a match",
         "Jumping and firing until the next pick.", "GREEN", "picks"),
        ("in the hub - joining", "Joining Free For All",
         "Walking the menu from the hub.", "ACCENT", None),
        ("match started - stopping the join", "In a match",
         "A round started mid-join, so it stopped clicking the menu.",
         "GREEN", None),
        ("  in a match", "In a match",
         "Joined · waiting for the weapon picker.", "GREEN", "joins"),
        ("PAUSED", "Paused", "Click into Rivals and it carries on.",
         "AMBER", None),
        ("back in front", "Back in Rivals", "Carrying on.", "ACCENT", None),
        ("connection dialog", "Reconnecting",
         "Got disconnected · clicking Reconnect.", "AMBER", None),
        ("restarting Roblox", "Restarting Roblox",
         "Reconnect didn't work, so it's starting fresh.", "AMBER", None),
        ("Join prompt showing", "Between rounds",
         "Waiting for the next round to start.", "ACCENT", None),
        ("still spectating", "Joining the match",
         "Was stuck spectating · pressed Join.", "ACCENT", None),
        ("quiet for", "All quiet",
         "{n} min with nothing to do. The best case for playtime.",
         "GREEN", None),
        ("could not get into a match", "Couldn't get in",
         "Tried three times · it'll keep trying.", "RED", None),
        (" stops it", "Starting", "Checking where you are.",
         "ACCENT", None),
        ("pressing F11 for fullscreen", "Going fullscreen",
         "Roblox was in a window · pressed F11.", "ACCENT", None),
        ("  fullscreen now", "Fullscreen", "Carrying on.", "GREEN", None),
        ("couldn't make Roblox fullscreen", "Roblox isn't fullscreen",
         "Press F11 in Roblox · clicks can miss in a window.",
         "AMBER", None),
        ("heads up: Windows scaling is", "Lower Windows scaling",
         "Windows is at {n}%, too much for this screen. Lower it in "
         "Settings \u203a System \u203a Display \u203a Scale - this clears "
         "by itself.", "AMBER", None),
        ("heads up: this screen is", "Made for widescreens",
         "This screen is a different shape, so clicks may land in the "
         "wrong place.", "AMBER", None),
        ("heads up: the weapon setup was made", "Redo the weapon setup",
         "Your screen or its scaling changed since you set it up.",
         "AMBER", None),
        ("calibrate first", "Set up your weapons first",
         "It only takes three hovers.", "AMBER", None),
        ("recalibrate - it now needs", "Redo setup",
         "It needs your first loadout slot too now.", "RED", None),
        ("calibration looks like the same", "Redo setup",
         "Random, then the Grenade Launcher, then the loadout slot.",
         "RED", None),
        ("AI setup: learned the weapon picker", "AI learned your weapons",
         "Grenade Launcher + Random saved · picking now.", "GREEN", None),
        ("AI setup: no weapon setup yet", "AI setup",
         "The AI reads your weapon picker the first time it opens.",
         "ACCENT", None),
        ("AI setup: the launcher's picture changed", "AI fixed the launcher",
         "Read its name · setup updated, no pick lost.", "GREEN", None),
        ("the Grenade Launcher is in your hands", "In a match",
         "The AI checked · Grenade Launcher in hand.", "GREEN", None),
        ("the Grenade Launcher is out now", "In a match",
         "Pressed 1 · the Grenade Launcher is out.", "GREEN", None),
        ("AI check: holding", "Wrong weapon in hand",
         "Not the Grenade Launcher · the AI checks the next picker.",
         "AMBER", None),
        ("that picked another weapon", "Wrong weapon picked",
         "Going back for the Grenade Launcher.", "AMBER", None),
        ("AI check: the Grenade Launcher is at", "AI fixed the launcher",
         "The setup pointed at another weapon · fixed.", "GREEN", None),
        ("AI setup: the screen changed", "Screen changed",
         "The AI reads your weapon picker again when a run starts.",
         "ACCENT", None),
        ("picks in a row failed - the AI", "Re-reading the picker",
         "Picks kept failing · the AI reads the weapon picker again.",
         "AMBER", None),
        ("AI setup: the saved setup missed", "Re-reading the picker",
         "The saved setup stopped matching · the AI reads it again.",
         "AMBER", None),
        ("AI setup: still can't read the Grenade Launcher",
         "Set up by hand", "The AI can't read the launcher's name · Weapons "
         "page, three hovers.", "AMBER", None),
        ("AI setup: saw the weapon picker but", "AI couldn't read the picker",
         "It tries again the next time the picker opens.", "AMBER", None),
        ("auto setup: open the weapon picker", "Auto setup",
         "Open the weapon picker in Rivals, then press {setup} there.",
         "ACCENT", None),
        ("NOTE: auto setup:", "Auto setup couldn't finish",
         "The Log page says why \u00b7 or set up by hand.", "AMBER", None),
        ("calibration saved", "Weapons set up",
         "Open Rivals and press {start}, or hit Start.", "GREEN", None),
        ("from the LOBBY", "Teaching the way back · 1 of 3",
         "In the hub: hover Play, press {setup}, then click it yourself.",
         "ACCENT", None),
        ("now hover FREE FOR ALL", "Teaching the way back · 2 of 3",
         "Scroll to Free For All, hover it, press {setup}, then click it.",
         "ACCENT", None),
        ("now hover PLAY on", "Teaching the way back · 3 of 3",
         "Hover Play on the Free For All screen and press {setup}.",
         "ACCENT", None),
        ("saved the way back", "Way back saved",
         "Open Rivals and press {start}, or hit Start.", "GREEN", None),
        ("timed out - nothing saved", "Nothing saved",
         "Took too long between presses.", "MUTED", None),
        ("stop the macro first", "Stop it first",
         "Press Stop, then try that again.", "AMBER", None),
    )

    # The activity feed: (needle, key, glyph, colour, title, sub). A sub may
    # use {n} like above. Lines that match nothing stay out of the feed - they
    # are still on the Log page and in log.txt.
    FEED_RULES = (
        ("RUN ENDED - Roblox says", "kicked", "×", "RED",
         "Kicked or banned", "stopped, not rejoining"),
        ("RUN ENDED - ", "kicked", "×", "RED",
         "Stopped, not rejoining", "this may be a kick"),
        ("Roblox keeps disconnecting", "reopenstop", "×", "RED",
         "Roblox keeps disconnecting", "waiting before it tries again"),
        ("stopped on an error", "err", "×", "RED",
         "Stopped on an error", "see the Log page"),
        ("Roblox closed - reopening Rivals", "reopen", "!", "AMBER",
         "Reopened Rivals", "Roblox had closed"),
        ("Roblox keeps closing", "reopenstop", "×", "RED",
         "Roblox keeps closing", "not reopening it again this hour"),
        ("Roblox froze", "frozen", "!", "AMBER", "Restarted Roblox",
         "the game had frozen"),
        ("Roblox keeps freezing", "frozenstop", "×", "RED",
         "Roblox keeps freezing", "not restarting it again this hour"),
        ("just playing", "resume", "▶", "SUBTLE", "Already in a match",
         "picking up from here"),
        ("in the hub - joining", "hub", "➜", "ACCENT",
         "Joining Free For All", "from the hub"),
        ("match started - stopping the join", "back", "➜", "ACCENT",
         "Back in Free For All", "a round started mid-join"),
        ("  in a match", "back", "➜", "ACCENT", "Back in Free For All",
         ""),
        ("done, back to jumping", "pick", "◆", "ACCENT",
         "Picked a loadout", ""),
        ("NOT the launcher there", "miss", "!", "AMBER", "Skipped a pick",
         "couldn't see the Grenade Launcher"),
        ("quiet for", "quiet", "●", "GREEN", "All quiet",
         "{n} min with nothing to do"),
        ("connection dialog", "disc", "!", "AMBER", "Disconnected",
         "clicked Reconnect"),
        ("restarting Roblox", "restart", "!", "AMBER", "Restarting Roblox",
         "Reconnect didn't work"),
        ("could not get into a match", "noin", "×", "RED",
         "Couldn't get into a match", "will keep trying"),
        ("still spectating", "spec", "➜", "ACCENT",
         "Joined from spectate", ""),
        ("PAUSED", "pause", "❚❚", "AMBER", "Paused",
         "Rivals isn't in front"),
        ("back in front", "resume", "▶", "SUBTLE", "Resumed", ""),
        ("pressing F11 for fullscreen", "fs", "⤢", "ACCENT",
         "Back to fullscreen", "pressed F11"),
        ("couldn't make Roblox fullscreen", "nofs", "!", "AMBER",
         "Roblox isn't fullscreen", "press F11 in Roblox"),
        ("screen check:", "screenok", "\u2713", "GREEN",
         "Screen settings look right", "screen and scaling are fine"),
        ("scale as GlassMacro's owner", "screenok", "\u2713", "GREEN",
         "Same screen and scale as GlassMacro's owner",
         "the owner's way into FFA is set"),
        ("screen detected:", "screenok", "\u2713", "GREEN",
         "Screen detected", "set up for this screen"),
        ("heads up: Windows scaling is", "scaling", "!", "AMBER",
         "Too much Windows scaling", "lower it in Windows display settings"),
        ("heads up: this screen is", "screen", "!", "AMBER",
         "Screen isn't a widescreen", "clicks may miss"),
        ("heads up: the weapon setup was made", "needsetup", "!", "AMBER",
         "Setup needs redoing", "the screen or its scaling changed"),
        ("NOTE: those two points are almost", "needsetup", "!", "AMBER",
         "Setup needs redoing", "the same spot was hovered twice"),
        ("NOTE: setup check:", "needsetup", "!", "AMBER",
         "Setup may miss", "the Log page says why"),
        ("NOTE: auto setup:", "autofail", "!", "AMBER",
         "Auto setup couldn't finish", "the Log page says why"),
        ("AI setup: learned the weapon picker", "ailearn", "✓", "GREEN",
         "AI learned your weapons", "Grenade Launcher + Random"),
        ("AI setup: the launcher's picture changed", "aifix", "✓", "GREEN",
         "AI fixed the launcher", "read its name, setup updated"),
        ("the Grenade Launcher is out now", "aiheld", "✓", "GREEN",
         "AI took out the launcher", "you were holding another weapon"),
        ("AI check: holding", "wrongweapon", "!", "AMBER",
         "Wrong weapon in hand", "the AI checks the next picker"),
        ("AI check: the Grenade Launcher is at", "aifix", "✓", "GREEN",
         "AI fixed the launcher", "the setup pointed at another weapon"),
        ("picks in a row failed - the AI", "airelearn", "!", "AMBER",
         "AI is re-reading the picker", "picks kept failing"),
        ("AI setup: the saved setup missed", "airelearn", "!", "AMBER",
         "AI is re-reading the picker", "the saved setup stopped matching"),
        ("AI setup: still can't read the Grenade Launcher", "aihand", "!",
         "AMBER", "AI can't read the launcher", "set up by hand on Weapons"),
        ("AI setup: the screen changed", "aiscreen", "✦", "ACCENT",
         "Screen changed", "the AI reads the picker again"),
        ("updated: GlassMacro", "updated", "\u2713", "GREEN",
         "Updated", "you're on the newest version"),
        ("update failed:", "updfail", "!", "AMBER", "Update didn't work",
         "nothing changed - try the download page"),
        ("update available:", "update", "\u2191", "ACCENT",
         "Update available", "open About to get it"),
        ("calibration saved", "setup", "✓", "GREEN", "Weapons set up",
         ""),
        ("saved the way back", "way", "✓", "GREEN", "Way back saved",
         ""),
        ("calibrate first", "needsetup", "!", "AMBER", "Setup needed",
         "three hovers in the weapon picker"),
        ("recalibrate - it now needs", "needsetup", "!", "AMBER",
         "Setup needed", "redo it with the loadout slot"),
        ("calibration looks like the same", "needsetup", "!", "AMBER",
         "Setup needed", "one tile was hovered twice"),
        (" stops it", "start", "▶", "SUBTLE", "Started", ""),
    )

    # Lifetime stats and Discord alerts: (needle, key), first match wins.
    # Read by _events_from_log; counters only move during a real run.
    EVENT_RULES = (
        ("RUN ENDED - ", "kicked"),
        ("Roblox keeps disconnecting", "disc_gave_up"),
        ("stopped on an error", "error"),
        ("Roblox keeps closing", "gave_up"),
        ("Roblox keeps freezing", "froze_gave_up"),
        ("Roblox froze", "frozen"),
        ("could not get into a match", "no_join"),
        ("Roblox closed - reopening Rivals", "reopen"),
        ("still stuck - restarting Roblox", "restart"),
        ("connection dialog", "reconnect"),
        ("PAUSED - Roblox is not the focused window", "paused"),
        ("Roblox is back in front - resuming", "resumed"),
        ("quiet for", "quiet"),
        ("NOT the launcher there", "skipped"),
        ("updated: GlassMacro", "updated"),
    )
    # event key -> the stats.json counter it bumps
    STAT_OF = {"error": "errors", "gave_up": "reopen_giveups",
               "froze_gave_up": "reopen_giveups",
               "disc_gave_up": "reopen_giveups", "frozen": "roblox_restarts",
               "no_join": "join_failures", "reopen": "roblox_reopens",
               "restart": "roblox_restarts", "reconnect": "reconnects",
               "quiet": "quiet_stretches", "skipped": "skipped_picks"}
    # alert kind -> the settings group that switches it on
    HOOK_GROUP = {"start": "start_stop", "stop": "start_stop",
                  "closed": "start_stop", "hourly": "hourly",
                  "error": "error", "gave_up": "stuck", "no_join": "stuck",
                  "froze_gave_up": "stuck", "disc_gave_up": "stuck",
                  "frozen": "recover",
                  "paused10": "paused", "reopen": "recover",
                  "restart": "recover", "reconnect": "recover",
                  "updated": "updated"}

    @staticmethod
    def _fill_n(template, text):
        if "{n}" not in template:
            return template
        import re
        m = re.search(r"\d+", text)
        return template.replace("{n}", m.group(0) if m else "a few")

    def _status_from_log(self, msg):
        text = str(msg)
        if text.startswith("started - ") and text.endswith(" stops it"):
            # toggle_run sets session_start just before logging this. Taking
            # it here, not on the next 1s tick, keeps a run stopped within a
            # second from being reported with the PREVIOUS run's length.
            self._run_t0 = self.session_start or time.time()
            self._was_running = True
        if text == "stopped":
            self._end_reason = "stopped"
            secs = time.time() - self._run_t0 if self._run_t0 else 0
            self.set_state("Stopped", f"Ran {span(secs)} · "
                           f"{self.n_picks} loadouts · "
                           f"{self.n_joins} rejoins", MUTED)
            return
        if text == "cancelled":
            self.set_state("Cancelled", "Nothing changed.", MUTED)
            return
        for needle, title, detail, colour, counter in self.STATUS_RULES:
            if needle in text:
                self.set_state(title, self._kt(self._fill_n(detail, text)),
                               globals()[colour])
                if counter == "picks":
                    self.n_picks += 1
                    self.val_picks.configure(text=str(self.n_picks))
                    self._bump(self.val_picks)
                elif counter == "joins":
                    self.n_joins += 1
                    self.val_joins.configure(text=str(self.n_joins))
                    self._bump(self.val_joins)
                return

    def _feed_from_log(self, msg):
        text = str(msg)
        if text == "stopped":
            secs = time.time() - self._run_t0 if self._run_t0 else 0
            self._feed_add("stop", "■", "SUBTLE", "Stopped",
                           f"after {span(secs)}")
            return
        for needle, key, glyph, colour, title, sub in self.FEED_RULES:
            if needle in text:
                self._feed_add(key, glyph, colour, title,
                               self._fill_n(sub, text))
                return

    def _feed_add(self, key, glyph, colour, title, sub):
        """Newest on top. The same event twice in a row becomes one row with a
        count ('Picked a loadout  x6'), so hours of play read as a few lines."""
        # the model behind every view: same merge rule, newest first
        items = self._feed_items
        it = {"key": key, "glyph": glyph, "colour": colour, "title": title,
              "sub": sub, "count": 1, "ts": time.strftime("%H:%M")}
        if items and items[0]["key"] == key and key not in ("start", "stop"):
            it["count"] = items[0]["count"] + 1
            items[0] = it
        else:
            items.insert(0, it)
            del items[300:]
        if self._page != "activity":       # the sidebar's unread count
            self._unread += 1
            self._paint_badges()
        if self._feed_filter != "All":
            # the textbox merge below assumes its top row is _feed_top, which
            # isn't true under a filter - redraw from the model instead
            self._feed_top = (key, it["count"])
            self._feed_rows = len(items)
            self._feed_rebuild()
            self._paint_recent()
            return
        tb = self.feed
        count = 1
        if self._feed_top and self._feed_top[0] == key and key not in (
                "start", "stop"):
            count = self._feed_top[1] + 1
            tb.configure(state="normal")
            tb._textbox.delete("1.0", "2.0")
            tb.configure(state="disabled")
            self._feed_rows -= 1
        self._feed_top = (key, count)
        t = tb._textbox
        tb.configure(state="normal")
        at = "1.0"
        parts = [(time.strftime("%H:%M") + "\t", "ts"),
                 (glyph + "\t", "g_" + colour), (title, "title")]
        if sub:
            parts.append(("   " + sub, "sub"))
        if count > 1:
            parts.append((f"   ×{count}", "chip"))
        parts.append(("\n", "title"))
        for chunk, tag in reversed(parts):
            t.insert(at, chunk, tag)
        self._feed_rows += 1
        if self._feed_rows > 300:
            t.delete("301.0", "end")
            self._feed_rows = 300
        tb.configure(state="disabled")
        t.see("1.0")
        self._paint_feed_empty()
        self._paint_recent()

    # ---- lifetime stats and Discord alerts follow the log too ----
    # Nothing here can count or send unless _live_run is set, and only the
    # start path of toggle_run sets it - so the tests and the screenshot tool,
    # which only ever log lines, can never post or add to stats.json.
    HOOK_TEXT = {
        "paused10": ("Paused for 10 minutes",
                     "Rivals isn't the focused window. Click into it and "
                     "the run carries on."),
        "gave_up": ("Roblox kept closing",
                    "It won't be reopened again this hour."),
        "disc_gave_up": ("Roblox keeps disconnecting",
                         "It waits a while before it tries again."),
        "no_join": ("Couldn't join a match",
                    "Tried 3 times - it keeps trying."),
        "reopen": ("Reopened Rivals",
                   "Roblox had closed, so it was started again."),
        "restart": ("Restarted Roblox",
                    "Reconnecting didn't work, so Roblox was started fresh."),
        "frozen": ("Restarted Roblox",
                   "The game froze (the picture stopped moving), so Roblox "
                   "was started fresh."),
        "froze_gave_up": ("Roblox kept freezing",
                          "It won't be restarted again this hour."),
        "reconnect": ("Reconnected",
                      "Got disconnected and clicked Reconnect."),
        "updated": ("Updated", ""),
    }

    def _events_from_log(self, msg):
        text = str(msg)
        if text.startswith("webhook:"):
            return                       # never react to our own lines
        for needle, key in self.EVENT_RULES:
            if needle in text:
                break
        else:
            return
        if key == "paused":
            if self._paused_since is None:
                self._paused_since = time.time()
            return
        if key == "resumed":
            self._paused_since, self._paused_sent = None, False
            return
        if key in ("reopen", "restart", "frozen"):
            # Roblox came back without a "resuming" line; if it isn't in
            # front the worker logs PAUSED again and the clock restarts
            self._paused_since, self._paused_sent = None, False
        wh = self.settings.get("webhook")
        detail = scrub(text, wh.get("url") if isinstance(wh, dict) else None)
        if key == "updated":
            # logged at start-up, before any run - it goes out with the
            # next real Start
            self._updated_note = detail
            return
        if self._live_run and key in self.STAT_OF:
            st = self._stats
            st[self.STAT_OF[key]] = st.get(self.STAT_OF[key], 0) + 1
        if self._live_run and key in ("reopen", "restart", "frozen",
                                      "reconnect"):
            self.n_recov += 1
            self.val_recov.configure(text=str(self.n_recov))
            self._bump(self.val_recov)
        if key == "error":
            # the worker has stopped; the stop alert carries this
            self._end_reason, self._end_detail = "error", detail
            return
        if key == "kicked":
            self._end_reason = "kicked"
            self._end_detail = detail.replace("RUN ENDED - ", "", 1)
            return
        if key in self.HOOK_GROUP:
            self._hook(key, detail)

    def _stats_flush(self, now, counters=False, save=False):
        """Add the time since the last tick (0-5 s, so a clock that jumps
        can't add hours) and, with counters/save, the new loadouts and
        rejoins."""
        st = self._stats
        d = min(5.0, max(0.0, now - self._flushed_at))
        stats_add_time(st, now - d, now)
        self._flushed_at = now
        cur = st.get("current")
        if cur is not None:
            cur["secs"] = cur.get("secs", 0) + d
        if counters or save:
            st["loadouts"] += max(0, self.n_picks - self._flushed_picks)
            st["rejoins"] += max(0, self.n_joins - self._flushed_joins)
            self._flushed_picks, self._flushed_joins = self.n_picks, self.n_joins
        if save:
            if cur is not None:
                cur["flushed_at"] = now
            save_stats(st)
            self._stats_saved_at = now

    def _live_tick(self, now):
        """Every second of a real run: stats (saved once a minute), the
        hourly alert and the 10-minute pause alert."""
        if not self._live_run:
            return
        try:
            due = (now - self._stats_saved_at >= 60
                   or now < self._stats_saved_at)
            self._stats_flush(now, save=due)
        except Exception:
            pass
        try:
            h = int((now - self.session_start) // 3600)
            if self._hour_sent is not None and h > self._hour_sent:
                self._hour_sent = h
                self._hook("hourly")
                self._toast(f"{h}h of playtime · still going", "ok")
            if (self._paused_since is not None and not self._paused_sent
                    and now - self._paused_since >= 600):
                self._paused_sent = True
                self._hook("paused10")
        except Exception:
            pass

    def _run_started(self):
        """The start path of toggle_run, once the worker is running: the only
        place a run starts counting, and the only way alerts get armed."""
        now = time.time()
        if self._live_run:               # restarted before the end was seen
            self._run_ended(now)
        st = self._stats
        stamp = time.strftime("%Y-%m-%d %H:%M")
        self._run_seq += 1
        self._live_run = True
        self._hour_sent = 0
        self._paused_since, self._paused_sent = None, False
        self._end_reason, self._end_detail = "stopped", ""
        self._flushed_at = self._stats_saved_at = now
        self._flushed_picks, self._flushed_joins = self.n_picks, self.n_joins
        st["runs"] = st.get("runs", 0) + 1
        st["first_run"] = st.get("first_run") or stamp
        st["last_run"] = stamp
        st["current"] = {"start": stamp, "secs": 0, "flushed_at": now}
        save_stats(st)
        self._hook("start")
        if self._updated_note:
            self._hook("updated", self._updated_note)
            self._updated_note = None

    def _run_ended(self, now, kind="stop", ran=None, seq=None):
        """A real run ended (Stop, the Stop key, an error, or closing the app): final
        stats, the longest run, and the stop alert."""
        if not self._live_run or (seq is not None and seq != self._run_seq):
            return
        st = self._stats
        secs = 0
        try:
            self._stats_flush(now, counters=True)
            cur = st.get("current") or {}
            secs = cur.get("secs", 0)
            if secs > st.get("longest_secs", 0):
                st["longest_secs"] = secs
                st["longest_on"] = str(cur.get("start", ""))[:10]
            st["current"] = None
            save_stats(st)
        except Exception:
            pass
        try:
            self._hook(kind, self._end_detail,
                       ran=secs if ran is None else ran)
        finally:
            self._live_run = False
            self._hour_sent = None
            self._paused_since, self._paused_sent = None, False

    def _hook_log(self, line):
        """The sender's 'webhook:' lines, from its own thread."""
        self._ui(lambda: self.log(line))

    def _hook(self, kind, detail="", ran=None):
        """Queue one Discord alert - only during a real run, with alerts
        switched on, a valid link and that kind of alert ticked."""
        try:
            if not self._live_run:
                return False
            if kind not in ("stop", "closed") and not (
                    self._worker is not None and self._worker.is_alive()):
                return False
            wh = self.settings.get("webhook")
            if not isinstance(wh, dict) or wh.get("enabled") is not True:
                return False
            url = normalize_hook(wh.get("url"))
            if not url:
                return False
            events = wh.get("events")
            events = events if isinstance(events, dict) else {}
            group = self.HOOK_GROUP.get(kind)
            if (kind == "stop" and self._end_reason in ("error", "kicked")
                    and events.get("error")):
                group = "error"
            if not group or not events.get(group):
                return False
            uid = str(wh.get("user_id") or "").strip()
            mentions = wh.get("mention")
            mentions = mentions if isinstance(mentions, dict) else {}
            mention = uid if (group in ("error", "stuck", "paused")
                              and mentions.get(group)
                              and re.fullmatch(r"\d{17,20}", uid)) else None
            embed = self._hook_embed(kind, detail, ran)
            if self._sender is None or self._sender.url != url:
                self._sender = WebhookSender(url, log=self._hook_log)
            pri = (PRI_PERIODIC if kind == "hourly" else
                   PRI_MILESTONE if kind in ("start", "updated", "reopen",
                                             "restart", "reconnect")
                   else PRI_NORMAL)
            return self._sender.enqueue({"embed": embed, "mention": mention},
                                        pri)
        except Exception:
            return False

    def _hook_embed(self, kind, detail, ran=None):
        st = self._stats
        live = time.time() - self.session_start if self.session_start else 0
        life = ("Lifetime", span(st.get("total_secs", 0)))
        counts = [("Loadouts", self.n_picks), ("Rejoins", self.n_joins)]
        colour = None
        if kind == "start":
            title, desc = "Run started", "Playing Free For All."
            fields = [life]
        elif kind in ("stop", "closed"):
            secs = ran if ran is not None else live
            if kind == "stop" and self._end_reason == "error":
                title, colour = "Stopped by an error", HOOK_RED
                desc = detail or "The log says what happened."
            elif kind == "stop" and self._end_reason == "kicked":
                title, colour = "Stopped: kicked or disconnected", HOOK_RED
                desc = detail or "The log says what happened."
            elif kind == "closed":
                title, desc = "GlassMacro was closed", "The run ended with it."
                colour = HOOK_MUTED
            else:
                title, desc, colour = "Run stopped", "", HOOK_MUTED
            fields = [("Ran", span(secs))] + counts + [life]
        elif kind == "hourly":
            title, desc = f"{self._hour_sent}h of playtime", "Still going."
            fields = [("Playtime", span(live))] + counts + [life]
        else:
            title, desc = self.HOOK_TEXT.get(kind, (kind, ""))
            if kind == "updated":
                desc = detail
            fields = [("Playtime", span(live))] if self.session_start else []
        footer = f"{APP_NAME} {APP_VER} · run #{st.get('runs', 0)}"
        return build_embed(kind, title, desc, colour, fields, footer)

    # ---- the setup guide follows the setup's own log lines ----
    def _guide_from_log(self, msg):
        text = str(msg)
        g = self._guide
        if text.startswith("hover RANDOM"):
            self._setup_active = True
            g.update(step=1, done=set(), t0=time.time(), bad=0)
        elif text.startswith("  got RANDOM"):
            g["done"].add(1)
        elif text.startswith("hover GRENADE LAUNCHER"):
            g["step"] = 2
        elif text.startswith("  got GRENADE LAUNCHER"):
            g["done"].add(2)
            self._guide_clear_bad()
        elif text.startswith("hover the FIRST loadout"):
            g["step"] = 3
        elif text.startswith("  got the FIRST loadout"):
            g["done"].add(3)
            self._guide_clear_bad()
        elif self._setup_active and text.startswith(
                "NOTE: that was the same spot as"):
            # a press on a tile that is already saved: that step again
            step = 2 if g["step"] <= 2 else 3
            g.update(step=step, t0=0.0, bad=step)
            self._guide_status(
                "That was the same spot again · hover "
                + ("the Grenade Launcher" if step == 2 else
                   "the first loadout slot at the top")
                + f" and press {self.keys['setup']}.", RED)
        elif text.startswith("NOTE: those two points are almost"):
            g.update(step=2, done={1}, t0=0.0, bad=2)
            self._guide_status("That was the same spot as Random · redo "
                               "it, and hover the Grenade Launcher.", RED)
        elif text == "calibration saved":
            g.update(step=0, done={1, 2, 3}, t0=0.0)
            self._setup_active = False
        elif self._setup_active and text in ("calibration cancelled",
                                             "timed out - nothing saved"):
            g.update(step=0, done=set(), t0=0.0)
            self._setup_active = False
            self._guide_status(
                "Cancelled · nothing changed." if "cancel" in text else
                "Took too long between presses · nothing saved. Try "
                "again whenever.", SUBTLE)
        elif self._setup_active and text.startswith("calibration failed"):
            g.update(step=0, done=set(), t0=0.0)
            self._setup_active = False
            self._guide_status("Something went wrong · nothing saved. "
                               "The Log page has the details.", RED)
        else:
            return
        self._paint_guide()
        self._refresh_layout()

    def _draw_badge(self, cv, text, fill, colour, bg):
        cv.delete("all")
        cv.configure(bg=bg)
        d = self._px(26)
        cv.create_oval(1, 1, d - 1, d - 1, fill=fill, outline="")
        cv.create_text(d / 2, d / 2, text=text, fill=colour,
                       font=self._tkfont(12, semi=True,
                                         family=self._fam_sym
                                         if text == "✓" else None))

    def _guide_status(self, text, colour):
        self.lbl_guide.configure(text=text, text_color=colour)

    def _guide_clear_bad(self):
        """A good press after a same-spot one: the red goes, the usual
        'Esc cancels' line comes back (the tick writes it while t0 is set)."""
        g = self._guide
        if g.get("bad"):
            g["bad"] = 0
            g["t0"] = g.get("t0") or time.time()
            self._guide_status("Esc cancels · take your time", SUBTLE)

    def _paint_guide(self):
        g = self._guide
        for i, seg in enumerate(self._segs, start=1):
            seg.configure(fg_color=GREEN if i in g["done"] else
                          ACCENT if i == g["step"] else LINE)
        # not started yet: still point at step 1, so the picture shows what
        # to hover first
        current = g["step"] or (1 if not g["done"] else 0)
        for i, row in enumerate(self._step_rows, start=1):
            is_cur = i == current and i not in g["done"]
            bad = g.get("bad") == i
            border = RED if bad else (ACCENT if is_cur else HAIRLINE)
            fill = CARD_HI if is_cur else "transparent"
            row["row"].configure(border_color=border, fg_color=fill)
            bg = CARD_HI if is_cur else CARD
            if i in g["done"]:
                self._draw_badge(row["badge"], "✓", GREEN_DIM, GREEN, bg)
            else:
                self._draw_badge(row["badge"], str(i),
                                 ACCENT if is_cur else CARD_HI,
                                 INK if is_cur else SUBTLE, bg)
            if is_cur and not self._guide_wide:
                self._draw_picker(row["pic"], i - 1, CARD_HI)
                row["pic"].pack(side="right", padx=(8, 0))
            else:
                row["pic"].pack_forget()
        if self._guide_wide:
            step = min(3, max(1, current))
            self._draw_picker(self.pic_preview, step - 1, INSET,
                              self.PREVIEW_K)
            self.lbl_preview_cap.configure(text=f"STEP {step} OF 3")
            self.lbl_preview.configure(text=self.STEPS[step - 1][0])
            if not self._preview.winfo_manager():
                self._preview.pack(side="right", fill="y", padx=(16, 0),
                                   before=self._guide_body)
        elif self._preview.winfo_manager():
            self._preview.pack_forget()
        if self._setup_active:
            self.btn_cal.configure(state="disabled",
                                   text=f"Hover it and press {self.keys['setup']}",
                                   fg_color=CARD_HI)
        else:
            self.btn_cal.configure(state="normal",
                                   text="I'm on the weapon picker · "
                                        "start setup", fg_color=ACCENT)

    def _refresh_layout(self):
        """Home shows the status card once setup is done; until then a card
        pointing at the Weapons page, where the guide lives."""
        want = self._setup_active or not self._can_start()
        if want == self._guide_visible:
            return
        self._guide_visible = want
        if want:
            self.hero.grid_remove()
            self.tiles.grid_remove()
            self.cta.grid(row=0, column=0, sticky="ew")
            # the setup summary and recent activity still fill the rest
            self.home_low.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
            # the Weapons page: the guide instead of the summary
            self.weap_ready.pack_forget()
            self.guide.pack(fill="x", pady=(16, 0), before=self._det_group)
        else:
            self.cta.grid_remove()
            self.hero.grid(row=0, column=0, sticky="ew")
            self.tiles.grid(row=1, column=0, sticky="ew", pady=(12, 0))
            self.home_low.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
            self.guide.pack_forget()
            self.weap_ready.pack(fill="x", pady=(16, 0),
                                 before=self._det_group)

    def log(self, msg):
        stamp = time.strftime("%H:%M:%S")
        try:
            with io.open(LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  " + str(msg)
                         + chr(10))
        except Exception:
            pass                      # never let logging break the macro
        try:
            self.txt.configure(state="normal")
            first = int(self.txt.index("end-1c").split(".")[0])
            self.txt.insert("end", f"{stamp}  ", "ts")
            sub = str(msg).startswith("  ")
            self.txt.insert("end", f"{msg}\n", "sub" if sub else "top")
            # coloured and filtered as it goes in
            tb = self.txt._textbox
            text = str(msg)
            end = int(self.txt.index("end-1c").split(".")[0])
            cls = self._log_class(text)
            if cls:
                tb.tag_add(cls, f"{first}.10", f"{end}.0")
            if cls == "err" and self._page != "log" and not self._log_alert:
                self._log_alert = True       # a red dot on Log until seen
                self._paint_badges()
            if self._log_query or self._log_mode != "All":
                if self._log_visible(text):
                    self._log_shown += 1
                    q = self._log_query
                    at = text.lower().find(q) if q else -1
                    if at >= 0:
                        tb.tag_add("hit", f"{first}.{at + 10}",
                                   f"{first}.{at + 10 + len(q)}")
                else:
                    tb.tag_add("hide", f"{first}.0", f"{end}.0")
            # A day-long run logs tens of thousands of lines, and a Text widget
            # that size gets slow. The full history is in log.txt anyway.
            lines = int(self.txt.index("end-1c").split(".")[0])
            if lines > 2000:
                self.txt.delete("1.0", f"{lines - 1500}.0")
                if self._log_query or self._log_mode != "All":
                    self._log_refilter()
            if self._page == "log" and self._log_follow:
                self.txt.see("end")
            self.txt.configure(state="disabled")
            self._paint_log_count()
        except Exception:
            pass
        for fn in (self._status_from_log, self._feed_from_log,
                   self._guide_from_log, self._events_from_log,
                   self._way_from_log, self._toast_from_log):
            try:
                fn(msg)
            except Exception:
                pass                  # the UI is cosmetic; never let it break

    def _saved_randoms(self):
        if self.cal and "randoms" in self.cal:
            return self.cal["randoms"]
        return DEFAULT_RANDOMS

    def randoms(self):
        return self._saved_randoms()

    def place_id(self):
        return str((self.cal or {}).get("place_id") or RIVALS_PLACE)

    def _saved_scroll(self):
        if self.cal and "ffa_scroll_secs" in self.cal:
            return self.cal["ffa_scroll_secs"]
        return DEFAULT_SCROLL_SECS

    def ffa_scroll(self):
        """Seconds of scrolling down, to get to the bottom of the list."""
        return self._saved_scroll()

    def _saved_gl_nudge(self):
        if self.cal and "gl_nudge" in self.cal:
            return self.cal["gl_nudge"]
        return list(DEFAULT_GL_NUDGE)

    def gl_nudge(self):
        return tuple(self._saved_gl_nudge())

    def _saved_nudge(self):
        if self.cal and "nudge3" in self.cal:
            return self.cal["nudge3"]
        return DEFAULT_NUDGE3

    def nudge3(self):
        return self._saved_nudge()

    def _saved_threshold(self):
        if self.cal and "threshold" in self.cal:
            return self.cal["threshold"]
        return DEFAULT_THRESHOLD

    def threshold(self):
        try:
            return max(0.1, min(0.99, float(self.e_thresh.get().strip())))
        except ValueError:
            return self._saved_threshold()

    def _say_ready(self):
        if self._ready():
            self.set_state("Ready", self._kt("Open Rivals and press {start}, "
                                             "or hit Start."), MUTED)
        else:
            self.set_state("Ready", self._kt(
                "Open Rivals and press {start} · the AI reads your weapon "
                "picker the first time it opens."), MUTED)

    def _ready(self):
        """Calibrated well enough that Start will actually run."""
        if not self.cal or not self.cal.get("tab_offset"):
            return False
        dx, dy = self.cal["gl_offset"]
        return max(abs(dx), abs(dy)) >= 40

    def _paint_run(self):
        """One place that decides how the big button looks."""
        b = self.btn_run
        if self.running:
            # neutral, not a red slab - a 3-hour run should not look like an
            # error the whole time
            b.configure(text="Stop", glyph="■", key=self.keys["stop"],
                        fg_color=CARD_HI,
                        hover_color=RED_DIM, text_color=TEXT, glyph_color=RED,
                        border_color=LINE, key_fg=PANEL,
                        key_border=KEYCAP_LINE, key_text=SUBTLE)
        elif self.calibrating:
            # Start is ignored during setup (_run_clicked, _hotkey)
            b.configure(text="Setting up", glyph="…", key=self.keys["setup"],
                        fg_color=CARD_HI, hover_color=CARD_HI, text_color=MUTED,
                        glyph_color=ACCENT, border_color=LINE, key_fg=PANEL,
                        key_border=KEYCAP_LINE, key_text=MUTED)
        elif self._can_start():
            b.configure(text="Start", glyph="▶", key=self.keys["start"],
                        fg_color=ACCENT,
                        hover_color=ACCENT_SOFT, text_color=INK,
                        glyph_color=INK, border_color=ACCENT,
                        key_fg=tint("#4ab8ec"), key_border=tint("#2b93d1"),
                        key_text=INK)
        else:
            b.configure(text="Set up first", glyph="!", key=self.keys["start"],
                        fg_color=CARD_HI, hover_color=LINE, text_color=MUTED,
                        glyph_color=AMBER, border_color=LINE, key_fg=PANEL,
                        key_border=KEYCAP_LINE, key_text=MUTED)

    def _show_cal(self):
        if not self.calibrating:
            self._setup_active = False       # the setup worker has finished
        if self._ready():
            made = (self.cal or {}).get("made", "")
            try:
                when = time.strftime("%b %d", time.strptime(made[:10],
                                                            "%Y-%m-%d"))
                when = when.replace(" 0", " ")
            except Exception:
                when = ""
            cal_text = (f"Grenade Launcher + {self._saved_randoms()} Random"
                        + (f" · set up {when}" if when else ""))
            for tile, title, sub in (
                    (self.weap_tile, self.lbl_weap, self.lbl_cal),
                    (self._wp_tile, self._wp_title, self._wp_cal)):
                title.configure(text="Weapons ready")
                sub.configure(text=cal_text)
                tile.configure(text="✓", fg_color=GREEN_DIM,
                               text_color=GREEN)
            self._paint_ai_picture(bool((self.cal or {}).get("auto"))
                                   and os.path.exists(AUTO_SHOT_PATH))
        else:
            self._paint_ai_picture(False)
            # Home's summary row, shown under the setup card before setup
            if ai_available():
                # nothing to do: the first run reads the picker itself
                self.lbl_weap.configure(text="Weapons · the AI sets them up")
                self.lbl_cal.configure(text="It reads your weapon picker the "
                                            "first time it opens")
                self.weap_tile.configure(text="✦", fg_color=ACCENT_DIM,
                                         text_color=ACCENT)
            else:
                self.lbl_weap.configure(text="Weapons not set up")
                self.lbl_cal.configure(text="Three hovers in the weapon "
                                            "picker, about 30 seconds")
                self.weap_tile.configure(text="!", fg_color=AMBER_DIM,
                                         text_color=AMBER)
        self._paint_run()
        self._paint_recent()
        self._paint_guide()
        self._refresh_layout()
        if (not self.running and self._can_start()
                and not self._setup_active):
            self._say_ready()
        self._apply_topmost()        # the pin comes back once setup ends
        self._paint_pill()
        self._paint_badges()

    def _paint_ai_picture(self, show):
        """The Weapons page's "See what the AI saw" link, shown or not."""
        link = getattr(self, "lnk_ai_pic", None)
        if link is None:
            return
        if show and not link.winfo_manager():
            link.pack(fill="x", pady=(4, 0))
        elif not show and link.winfo_manager():
            link.pack_forget()

    def _open_ai_picture(self):
        """Open the picture of the picker the AI last read, with Random,
        the Grenade Launcher and the loadout slot ringed (it never leaves
        this PC)."""
        try:
            os.startfile(AUTO_SHOT_PATH)
            self.log("opened the AI's picture of your weapon picker")
        except Exception as exc:
            self.log(f"could not open the AI's picture: {exc}")

    # ----------------------------------------------------------- actions --
    def calibrate(self):
        if self.calibrating:
            return
        if self.running or self.watching:
            self.log("stop the macro first")
            return
        self.calibrating = True
        self._drop_pin()             # setup grabs the screen under us
        self._paint_run()
        self._show_page("weapons")
        self.btn_cal.configure(text=f"Waiting for {self.keys['setup']}...",
                               state="disabled")
        self.log(f"hover RANDOM and press {self.keys['setup']}")
        threading.Thread(target=self._calibrate_worker, daemon=True).start()

    def _calibrate_worker(self):
        spots = []
        WANT = ("RANDOM", "GRENADE LAUNCHER", "the FIRST loadout slot at the top")
        deadline = time.time() + 180
        try:
            while len(spots) < 3 and time.time() < deadline:
                ev = keyboard.read_event(suppress=False)
                if ev.event_type != "down":
                    continue
                if ev.name == "esc":
                    self._ui(lambda: self.log("calibration cancelled"))
                    return
                if ev.name != self.keys["setup"].lower():
                    continue
                p = cursor_pos()
                # the three spots are three different tiles: a press on one
                # already saved is asked for again, never saved - a setup
                # with the launcher on Random's spot can't run at all
                same = [i for i, q in enumerate(spots)
                        if max(abs(p[0] - q[0]), abs(p[1] - q[1])) < SAME_SPOT]
                if same:
                    self._ui(lambda a=WANT[same[0]], b=WANT[len(spots)]:
                             self.log(f"NOTE: that was the same spot as {a} "
                                      f"- hover {b} and press "
                                      f"{self.keys['setup']}"))
                    wait_key_release(self.keys["setup"])
                    time.sleep(0.1)
                    continue
                spots.append(p)
                n = len(spots)
                self._ui(lambda n=n, p=spots[-1]: self.log(
                    f"  got {WANT[n - 1]} at {p}"))
                if n < len(WANT):
                    self._ui(lambda n=n: self.log(
                        f"hover {WANT[n]} and press {self.keys['setup']}"))
                # a held key repeats by itself: only a NEW press is the next spot
                wait_key_release(self.keys["setup"])
                time.sleep(0.1)

            if len(spots) < 3:
                self._ui(lambda: self.log("timed out - nothing saved"))
                return

            self._save_weapon_setup(grab_gray(), spots)
        except Exception as exc:
            self._ui(lambda e=str(exc): self.log(f"calibration failed: {e}"))
        finally:
            self.calibrating = False
            self._ui(lambda: self.btn_cal.configure(state="normal"))
            self._ui(self._show_cal)

    # a new weapon setup replaces the three spots, never the way back or the
    # tweaks: redoing setup used to drop the taught way back and the click
    # nudges along with the old spots
    WEAPON_KEEP = ("ffa_path", "ffa_scroll_secs", "place_id", "randoms",
                   "nudge3", "gl_nudge")

    def _save_weapon_setup(self, shot, spots, auto=False, threshold=None,
                           in_run=False):
        """Save a weapon setup from a 1080-tall greyscale screenshot and the
        three spots on it (Random, launcher, first loadout slot), then check
        it. Runs on the setup thread; threshold is read on the UI thread
        beforehand when it can be. in_run: the AI learned it mid-run - no
        "Weapons set up · press Start" status or toast, the run says what
        happened itself. The notes it found, [] if none."""
        if threshold is None:
            threshold = self.threshold()
        (rx, ry), (gx, gy), (tx, ty) = spots
        h, w = shot.shape
        x0, y0 = max(0, rx - GRAB // 2), max(0, ry - GRAB // 2)
        x1, y1 = min(w, x0 + GRAB), min(h, y0 + GRAB)
        write_png(TEMPLATE_PATH, shot[y0:y1, x0:x1])
        gx0, gy0 = max(0, gx - GRAB // 2), max(0, gy - GRAB // 2)
        write_png(GL_TEMPLATE_PATH,
                    shot[gy0:min(h, gy0 + GRAB), gx0:min(w, gx0 + GRAB)])
        cal = {
            "screen": [w, h],
            # the tiles change size with Windows scaling, so this setup
            # only fits the layout it was made on
            "layout": layout_tag(),
            "anchor_offset": [rx - x0, ry - y0],
            # constant in pixels however far the grid slides
            "gl_offset": [gx - rx, gy - ry],
            # the primary loadout slot, clicked to get back to the weapons
            # tab. Random appears in EVERY tab, so a perfect Random match
            # says nothing about which tab is showing - and the macro sat
            # on the melee tab for minutes refusing to click, correctly.
            "tab_offset": [tx - rx, ty - ry],
            "threshold": threshold,
            "made": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        if auto:
            cal["auto"] = True
        for key in self.WEAPON_KEEP:
            if self.cal and key in self.cal:
                cal[key] = self.cal[key]
        save_cal(cal)
        self.cal, self.tile = load_cal()
        self._ui(self._show_cal)
        if not in_run:
            self._ui(lambda: self.log("calibration saved"))
        dx, dy = cal["gl_offset"]
        redo = self.auto_setup if auto else self.calibrate
        if max(abs(dx), abs(dy)) < 40:
            self._ui(lambda: self.log(
                "NOTE: those two points are almost the same spot - looks "
                "like the same tile was hovered twice. Worth redoing."))
            return ["same spot"]
        self._ui(lambda x=dx, y=dy: self.log(
            f"  launcher is {x:+d}, {y:+d} from Random"))
        try:
            notes = setup_notes(shot, spots, threshold, max(1.0, ui_growth()))
        except Exception as exc:
            notes = []
            self._ui(lambda e=str(exc): self.log(
                f"  setup check skipped: {e}"))
        for line, _toast in notes:
            self._ui(lambda m=line: self.log("NOTE: setup check: " + m))
        if notes and not in_run:
            # replaces the "Weapons set up" toast
            self._ui(lambda t=notes[0][1]: self._toast(
                t, "warn", ("Redo", redo)))
        elif not notes:
            # (an AI setup mid-run with notes used to log them AND this)
            self._ui(lambda: self.log(
                "  setup check: Random and the launcher are clear "
                "and easy to spot"))
        return notes

    AUTO_TEXT = "Auto Setup \u00b7 Reads Your Weapon Picker"

    def _auto_text(self, busy=None):
        text = busy or self.AUTO_TEXT
        return text if getattr(self, "_auto_pic", None) else "\u2728  " + text

    def _auto_buttons(self, busy=None):
        """Auto setup's buttons while it waits or reads (busy = the text
        to show), and back to normal after (busy None)."""
        bar = getattr(self, "btn_auto", None)
        if bar is not None:
            bar.set(text=self._auto_text(busy), enabled=busy is None)
        state = "disabled" if busy else "normal"
        for name in ("btn_auto_redo", "btn_cal", "btn_redo"):
            b = getattr(self, name, None)
            if b is not None:
                b.configure(state=state)

    def auto_setup(self):
        """One press of the setup key with the weapon picker open: it reads
        the picker and finds all three spots by itself."""
        if self.calibrating:
            return
        if self.running or self.watching:
            self.log("stop the macro first")
            return
        if ocr_engine() is None:
            self.log("NOTE: auto setup: Windows text recognition isn't "
                     "available on this PC - use the normal setup instead")
            self._toast("Auto setup isn't available here \u00b7 set up by "
                        "hand", "warn", ("Set up", self.calibrate))
            return
        self.calibrating = True
        self._drop_pin()             # it reads the screen under us
        self._paint_run()
        self._show_page("weapons")
        key = self.keys["setup"]
        self._auto_threshold = self.threshold()   # Tk only on this thread
        self._auto_buttons(f"Waiting for {key}...")
        self.log(f"auto setup: open the weapon picker in Rivals and press "
                 f"{key} (Esc cancels)")
        threading.Thread(target=self._auto_worker, daemon=True).start()

    def _wait_setup_press(self, seconds=180):
        """Block until the setup key is pressed (True), or Esc or the time
        runs out (False)."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            ev = keyboard.read_event(suppress=False)
            if ev.event_type != "down":
                continue
            if ev.name == "esc":
                self._ui(lambda: self.log("auto setup cancelled"))
                return False
            if ev.name == self.keys["setup"].lower():
                wait_key_release(self.keys["setup"])
                return True
        self._ui(lambda: self.log("auto setup timed out - nothing saved"))
        return False

    def _auto_worker(self):
        try:
            if not self._wait_setup_press():
                return
            self._ui(lambda: self._auto_buttons("Reading the picker..."))
            best = None
            for _ in range(3):   # a menu still sliding in gets a second look
                bgr = np.ascontiguousarray(np.array(ImageGrab.grab())[:, :, ::-1])
                res = find_setup(bgr)
                got = (res["random"] is not None) + (res["launcher"] is not None)
                if best is None or got > best[0]:
                    best = (got, res, bgr)
                if got == 2:
                    break
                time.sleep(0.3)
            got, res, bgr = best
            try:
                draw_setup(bgr, res, AUTO_SHOT_PATH)
            except Exception:
                pass
            if got < 2:
                for why in res["why"] or ["couldn't find everything"]:
                    self._ui(lambda m=why: self.log("NOTE: auto setup: " + m))
                self._ui(lambda t=res["short"]: self._toast(
                    f"Auto setup couldn't finish \u00b7 {t}", "warn",
                    ("By hand", self.calibrate)))
                return
            how = res["how"]
            self._ui(lambda r=res: self.log(
                f"auto setup: found Random at {r['random']} "
                f"({how.get('random')}), Grenade Launcher at "
                f"{r['launcher']} ({how.get('launcher')}), loadout slot at "
                f"{r['slot']} ({how.get('slot')})"))
            shot = _virt(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
            notes = self._save_weapon_setup(
                shot, [res["random"], res["launcher"], res["slot"]], auto=True,
                threshold=self._auto_threshold)
            if not notes:
                self._ui(lambda: self._toast(
                    "Auto setup done \u00b7 press Start with Rivals open",
                    "ok"))
        except Exception as exc:
            self._ui(lambda e=str(exc): self.log(f"auto setup failed: {e}"))
        finally:
            self.calibrating = False
            self._ui(lambda: self._auto_buttons(None))
            self._ui(self._show_cal)

    # ---- the AI during a run ----
    def _can_start(self):
        """Start will run: set up, or the AI can read the picker itself."""
        return self._ready() or ai_available()

    def _using_ai(self):
        """This run finds the picker with the AI, not the saved pictures."""
        return self._ai_learn or not self._ready()

    @staticmethod
    def _grab_both():
        """One screenshot as (full-size BGR for the AI, the 1080-tall grey
        picture grab_gray() would give)."""
        rgb = np.array(ImageGrab.grab())
        return (np.ascontiguousarray(rgb[:, :, ::-1]),
                _virt(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)))

    def _picker_up_now(self):
        """Is the weapon picker open? The saved setup's picture when the run
        trusts it, otherwise the built-in picture of Random."""
        if not self._using_ai():
            _sc, p = find_random(self.cal, self.tile, self.threshold())
            return p is not None
        gray = grab_gray()
        quick = random_ref_quick(gray)
        if quick >= 0.85 or quick < 0.72:
            return quick >= 0.85
        # in between: the full-size picture decides. A picker missed here
        # means menu clicks landing on the weapon grid.
        return match_random_ref(gray, None, 1.0, 0)[0] >= 0.85

    def _ai_look(self, state, log):
        """Run worker, while the run has no setup it trusts: look for the
        weapon picker with the AI. True: read it, saved the setup (the next
        look picks with it). None: a picker is open but it couldn't read all
        of it, or it was still moving. False: no picker (or not time yet)."""
        now = time.time()
        if now - state["at"] < AI_LOOK_EVERY:
            # between looks the last answer stands: a picker it couldn't
            # read yet stays hands-off, instead of being jumped on until the
            # next look
            return None if state.get("last", False) is None else False
        state["at"] = now
        state["last"] = False
        bgr, gray = self._grab_both()
        seen = []
        if not picker_hint(bgr, gray, seen):
            return False                # the quick look: no picker here
        first = find_setup(bgr, seen)
        if first["random"] is None:
            return False
        state["last"] = None
        if first["launcher"] is None:
            if (first.get("slot") is not None and self.running and focused()
                    and now - state.get("tabbed", 0.0) > AI_TAB_GAP):
                # the picker can open on another tab (secondary, melee,
                # utility - 9 times in a real log): the first loadout slot
                # shows the weapons. Read again right after, before giving
                # this picker up as unreadable.
                state["tabbed"] = now
                log("  AI setup: no Grenade Launcher on this tab - clicking "
                    "the first loadout slot to show the weapons")
                click(*first["slot"], settle=0.6)
                state["at"] = 0.0
                return None
            if now - state["told"] > 60:
                state["told"] = now
                state["misses"] = state.get("misses", 0) + 1
                if state["misses"] == AI_GIVE_HINT_AFTER:
                    # a picker the AI can never read - Roblox in another
                    # language, say. Without this it would wait all night.
                    log("AI setup: still can't read the Grenade Launcher "
                        "after 3 pickers - if Roblox isn't in English, stop "
                        "and set up by hand on the Weapons page (three hovers)")
                else:
                    log(f"AI setup: saw the weapon picker but "
                        f"{first.get('short') or 'could not read it'} - it "
                        f"tries again next time it opens")
            return None
        # a second look that must agree: a menu still sliding in reads a
        # little off, and its pictures would be saved off too. Quick when it
        # can be: only the Random picture where the first look found it
        # (0.005 s) - the whole picker read again took 0.2-1 s
        time.sleep(AI_QUICK_GAP)
        still = self._ai_still(first)
        if still is False:
            return None                 # moved: read it again next look
        if still:
            res = first
        else:
            bgr, gray = self._grab_both()
            res = find_setup(bgr)
            if not setups_agree(first, res):
                return None
        state["last"] = False
        try:
            draw_setup(bgr, res, AUTO_SHOT_PATH)
        except Exception:
            pass
        self._save_weapon_setup(
            gray, [res["random"], res["launcher"], res["slot"]], auto=True,
            in_run=True)
        self._ai_learn = False
        self._ai_learned_at = time.time()
        log(f"AI setup: learned the weapon picker - Random at "
            f"{res['random']}, Grenade Launcher at {res['launcher']}, "
            f"loadout slot at {res['slot']}")
        return True

    @staticmethod
    def _ai_still(first):
        """The second look, the quick way: a new screenshot still shows the
        Random picture where the first look read it (within AI_AGREE_PX).
        None: can't tell this way - a Random read by its name alone gets the
        full second look."""
        if not first.get("how", {}).get("random", "").startswith(
                ("name + picture", "picture only")):
            return None
        r, s = first["random"], first.get("scale", 1.0)
        score, pt, _ = match_random_ref(grab_gray(), r, s, 3 * AI_AGREE_PX)
        return (score >= 0.75 and pt is not None
                and max(abs(pt[0] - r[0]), abs(pt[1] - r[1])) <= AI_AGREE_PX)

    def _ai_fix_launcher(self, pos):
        """Mid-pick, the saved launcher picture is nowhere on the open
        picker: read it with the AI. The launcher's spot, with the setup saved
        again from this screen, or None. Random must be read where the saved
        picture found it, so it really is this picker on the weapons tab."""
        bgr, gray = self._grab_both()
        res = find_setup(bgr)
        r, g = res["random"], res["launcher"]
        if (r is None or g is None
                or max(abs(r[0] - pos[0]), abs(r[1] - pos[1]))
                > 2 * AI_AGREE_PX):
            return None
        try:
            draw_setup(bgr, res, AUTO_SHOT_PATH)
        except Exception:
            pass
        self._save_weapon_setup(gray, [r, g, res["slot"]], auto=True,
                                in_run=True)
        self._ai_learned_at = time.time()
        return g

    def _ai_recheck(self, pos, spot):
        """The launcher's spot on the open picker, read by the AI: `spot`
        when the setup still points at it (within 2 x AI_AGREE_PX), the read
        spot - with the setup saved again from this screen - when it moved,
        None when the AI can't read this picker. Random must be read where the
        saved picture found it, so it really is this picker."""
        bgr, gray = self._grab_both()
        res = find_setup(bgr)
        r, g = res["random"], res["launcher"]
        near = 2 * AI_AGREE_PX
        if (r is None or g is None
                or max(abs(r[0] - pos[0]), abs(r[1] - pos[1])) > near):
            return None
        if max(abs(g[0] - spot[0]), abs(g[1] - spot[1])) <= near:
            return spot
        try:
            draw_setup(bgr, res, AUTO_SHOT_PATH)
        except Exception:
            pass
        self._save_weapon_setup(gray, [r, g, res["slot"]], auto=True,
                                in_run=True)
        self._ai_learned_at = time.time()
        return g

    @staticmethod
    def _held_start():
        """A new check of what's in your hands, for a pick just made."""
        now = time.time()
        return {"due": now + HELD_FIRST, "end": now + HELD_FOR,
                "keyed": False, "seen": ""}

    def _held_check(self, held, log):
        """Run worker, picker closed: read the name over the hotbar. The
        Grenade Launcher: done. Something else: press 1 (the first weapon)
        and read again; still not it: say so and have the AI check the next
        picker. Nothing readable: try again shortly, until HELD_FOR is up.
        The check as it now stands, or None when it's finished."""
        now = time.time()
        what, name = read_held(grab_bgr())
        if what == "other" and find_join_button() is not None:
            # spectating: the name over the hotbar is the weapon of whoever
            # you're watching, not yours (seen on 2 real spectate shots)
            what = None
        if what == "launcher":
            self._held_wrong = 0
            if held["keyed"]:
                log(f"  AI check: you were holding {held['seen']} - pressed "
                    f"1, the Grenade Launcher is out now")
            else:
                log("  AI check: the Grenade Launcher is in your hands")
            return None
        if what == "other" and not held["keyed"]:
            # the launcher may be picked but not out: 1 takes it out
            if not (self.running and focused()):
                return None
            tap_key(SCAN_1)
            held.update(keyed=True, seen=name, due=now + HELD_AGAIN)
            return held
        if what == "other":
            self._held_wrong += 1
            shot = (save_event_shot("wrongweapon")
                    if self.sw_shots.get() else None)
            log(f"NOTE: AI check: holding {name}, not the Grenade Launcher - "
                f"the AI checks the weapon picker at the next pick"
                + (f" - saved {shot}" if shot else ""))
            if self._held_wrong >= HELD_GIVE_UP:
                log("AI check: it keeps reading another weapon - stopped "
                    "checking for this run")
            self._recheck_pick = True
            return None
        if now >= held["end"]:
            return None
        held["due"] = now + HELD_AGAIN
        return held

    def _ai_peek(self, log):
        """The saved setup hasn't matched a picker for a while: is one open
        that the AI can read? Then the saved pictures stopped matching (a
        Rivals update, a new look) and the AI reads the picker again."""
        bgr, gray = self._grab_both()
        if not picker_hint(bgr, gray):
            return False
        res = find_setup(bgr)
        if res["random"] is None or res["launcher"] is None:
            return False
        self._ai_learn = True
        log("AI setup: the saved setup missed an open weapon picker - the "
            "AI reads it again")
        return True

    def teach_ffa(self):
        """Learn the four spots that get from the lobby back into FFA.

        Reconnecting drops you in the lobby, not the match, so the macro has to
        walk the menu itself. Points are read from the CURSOR, so the menu can
        be navigated by hand between presses - a click would advance it before
        the position was recorded.
        """
        if self.calibrating or self.running:
            self.log("stop the macro first")
            return
        self.calibrating = True
        self._drop_pin()
        self._paint_run()
        self._show_page("wayback")
        self.btn_ffa.configure(text=f"Waiting for {self.keys['setup']}...",
                               state="disabled")
        self.log(f"from the LOBBY: hover PLAY and press {self.keys['setup']} "
                 "(then click it yourself and carry on)")
        threading.Thread(target=self._teach_ffa_worker, daemon=True).start()

    def _teach_ffa_worker(self):
        WANT = ("PLAY in the lobby",
                "FREE FOR ALL (scroll down to it first)",
                "PLAY on the Free For All screen")
        spots = []
        deadline = time.time() + 300
        try:
            while len(spots) < 3 and time.time() < deadline:
                ev = keyboard.read_event(suppress=False)
                if ev.event_type != "down":
                    continue
                if ev.name == "esc":
                    self._ui(lambda: self.log("cancelled"))
                    return
                if ev.name != self.keys["setup"].lower():
                    continue
                spots.append(cursor_pos())
                k = len(spots)
                self._ui(lambda k=k, p=spots[-1]: self.log(
                    f"  got {WANT[k - 1]} at {p}"))
                if k < len(WANT):
                    self._ui(lambda k=k: self.log(
                        f"now hover {WANT[k]}, {self.keys['setup']}"))
                # a held key repeats by itself: only a NEW press is the next spot
                wait_key_release(self.keys["setup"])
                time.sleep(0.1)

            if len(spots) < 3:
                self._ui(lambda: self.log("timed out - nothing saved"))
                return
            if self.cal is None:
                self._ui(lambda: self.log("calibrate the weapon picker first"))
                return
            self.cal["ffa_path"] = [list(p) for p in spots]
            self.cal["ffa_scroll_secs"] = self.ffa_scroll()
            save_cal(self.cal)
            self._ui(lambda: self.log("saved the way back into FFA"))
            self._ui(self._show_ffa)
        except Exception as exc:
            self._ui(lambda e=str(exc): self.log(f"failed: {e}"))
        finally:
            self.calibrating = False
            self._ui(lambda: self.btn_ffa.configure(
                text="Re-teach", state="normal"))
            self._ui(self._setup_over)

    def _setup_over(self):
        """Tk thread, after a setup or Live test ends: pin and Start back."""
        if self._way["step"]:            # the teach flow failed part-way
            self._way.update(step=0, done=set())
            self._paint_way()
        self._apply_topmost()
        self._paint_run()
        self._paint_pill()

    def _show_ffa(self):
        if not hasattr(self, "lbl_ffa"):
            return
        taught = bool((self.cal or {}).get("ffa_path"))
        self.lbl_ffa.configure(
            text="Taught on this PC" if taught else "Built in",
            text_color=TEXT)
        self.lbl_ffa_home.configure(
            text="Taught on this PC" if taught else
            "Built in · the owner's own route")

    # ---- Roblox closed or crashed. Worker thread only.
    def _roblox_closed_check(self, log):
        """If Roblox has been gone for ROBLOX_GONE_AFTER mid-run, reopen
        Rivals and walk back into Free For All. True if it reopened it.
        Alt-tabbing away is not "gone" - the window still exists then."""
        now = time.time()
        if roblox_hwnd():
            self._roblox_gone_since = 0.0
            self._roblox_windowless_since = 0.0
            return False
        if not self.sw_reconnect.get():
            return False
        if not getattr(self, "_roblox_gone_since", 0.0):
            self._roblox_gone_since = now
            return False
        if now - self._roblox_gone_since < ROBLOX_GONE_AFTER:
            return False
        if roblox_running():
            # Starting up shows the "Roblox" window within seconds. Running
            # with NO window for longer than that is stuck - a crash box, or
            # a client that closed but never exited (a common Roblox bug) -
            # and waiting on it would sit "Paused" all night.
            if not getattr(self, "_roblox_windowless_since", 0.0):
                self._roblox_windowless_since = self._roblox_gone_since
            if now - self._roblox_windowless_since < ROBLOX_STUCK_AFTER:
                self._roblox_gone_since = now
                return False
            log("Roblox is running with no window - restarting it")
        if not self._reopen_allowed(lambda: log(
                "Roblox keeps closing - not reopening it again this hour")):
            return False
        self._roblox_gone_since = 0.0
        self._roblox_windowless_since = 0.0
        log("Roblox closed - reopening Rivals")
        relaunch_roblox(self.place_id(), lambda m: log("  " + m))
        self._chat_after_join = True
        if self._wait_loaded(log, RELAUNCH_WAIT) and focused():
            self.rejoin_ffa(log)
        return True

    def _open_if_closed(self, log):
        """Start pressed with Roblox not open at all: open Rivals now (Start
        means "play Rivals") instead of sitting "Paused" until the closed-
        Roblox check reopens it 45 s later - which also needed Auto-reconnect
        on. Then the normal start joins FFA from the hub. A Roblox that is
        still starting up (running, no window yet) is left alone, and this
        never counts as one of the hour's reopens. True if it opened it."""
        if not self.running or roblox_hwnd() or roblox_running():
            return False
        log("Roblox isn't open - opening Rivals")
        if not launch_roblox(self.place_id(), lambda m: log("  " + m)):
            return False
        t0 = time.time()
        while (self.running and not roblox_hwnd()
               and time.time() - t0 < RELAUNCH_WAIT):
            time.sleep(1.0)
        if not (self.running and roblox_hwnd()):
            return True
        # In this order (7 Dec): Roblox detected -> in front -> F11 ->
        # wait for the hub -> the way into FFA (the normal start, after this).
        log("  Roblox is up")
        if self._front_for_start():
            self._make_fullscreen(log, wait=START_FULLSCREEN_WAIT)
            if self.running and roblox_fullscreen(roblox_hwnd()) is False:
                # pressed too early to take: hand the try back, so the F11
                # before the join still gets its full budget
                self._fs = self._fresh_fs()
                log("  still windowed - F11 again once Rivals has loaded")
        log("  waiting for Rivals to load")
        self._wait_loaded(log, RELAUNCH_WAIT, just_started=True)
        return True

    def _front_for_start(self):
        """The new Roblox window just showed up: put it in front, waiting at
        most START_FRONT_WAIT for that. You just pressed Start, so the first
        try is right away even while you're using the PC (the normal start
        does the same); the rest only once you leave the keys for
        START_FRONT_IDLE. True if Roblox is in front."""
        t0 = time.time()
        tried = 0
        while self.running and time.time() - t0 < START_FRONT_WAIT:
            if focused():
                return True
            if not tried or (time.time() - tried >= 1.0
                             and user_idle_seconds() >= START_FRONT_IDLE):
                tried = time.time()
                try:
                    bring_roblox_front()
                except Exception:
                    pass
            time.sleep(0.25)
        return self.running and focused()

    def _wait_loaded(self, log, most, just_started=False):
        """After Roblox restarts or reconnects: wait until the hub is on
        screen instead of a fixed time. A fixed 45 s walked the menu over a
        screen still loading (all three tries failed, 30 Sep), and a fast
        load sat idle. At most `most` seconds. True: go on and join. False:
        stopped, already in a match, or a connection dialog is up - the run
        deals with those itself.

        just_started: you pressed Start with Roblox closed, so you asked for
        Roblox - it goes in front once you leave the keys START_FRONT_IDLE,
        and the log says when it can't look (not in front) or can't see the
        hub yet, instead of waiting in silence."""
        t0 = time.time()
        fronted = float("-inf")
        front_idle = START_FRONT_IDLE if just_started else KEEP_FRONT_IDLE
        front_every = START_FRONT_EVERY if just_started else 15.0
        away_since = 0.0
        told_away = told_slow = False
        while self.running:
            waited = time.time() - t0
            if waited >= most:
                if most > 0:
                    log(f"  still loading after {most:.0f}s - trying the "
                        f"join anyway")
                return True
            # it restarted Roblox itself: put it in front if you're away (a
            # new Roblox doesn't always take the front, and the join waited
            # the whole time for it) - never while you're using the PC
            if (waited >= min(RELOAD_LEAST, most) and not focused()
                    and time.time() - fronted >= front_every
                    and user_idle_seconds() >= front_idle):
                fronted = time.time()
                try:
                    if bring_roblox_front():
                        log("  brought the new Roblox to the front")
                except Exception:
                    pass
            if waited >= min(RELOAD_LEAST, most) and focused():
                away_since = 0.0
                try:
                    if at_hub():
                        log(f"  loaded in {waited:.0f}s")
                        time.sleep(LOAD_SETTLE)
                        return True
                    if self._picker_up_now() or find_reconnect():
                        return False
                    if self._kick_check(log, NOTICE_EVERY):
                        return False
                except Exception:
                    pass
                if just_started and not told_slow and waited >= LOAD_SLOW:
                    told_slow = True
                    shot = None
                    try:
                        if self.sw_shots.get():
                            shot = save_event_shot("loading")
                    except Exception:
                        pass
                    log(f"  no hub on screen after {waited:.0f}s - still "
                        f"waiting" + (f" (saved {shot})" if shot else ""))
            elif just_started and waited >= min(RELOAD_LEAST, most):
                away_since = away_since or time.time()
                if (not told_away
                        and time.time() - away_since >= START_AWAY_TELL):
                    told_away = True
                    log("  Roblox isn't the window in front - click on "
                        "Roblox and it carries on")
            time.sleep(1.0)
        return False

    def _reopen_allowed(self, give_up):
        """Use up one of the ROBLOX_REOPENS_PER_HOUR restarts. Closed and
        frozen share them, so the two can never make a loop together. False,
        calling `give_up` once, when they are used up."""
        now = time.time()
        recent = [t for t in getattr(self, "_reopens", []) if now - t < 3600]
        if len(recent) >= ROBLOX_REOPENS_PER_HOUR:
            if not getattr(self, "_reopen_gave_up", False):
                self._reopen_gave_up = True
                give_up()
            return False
        self._reopens = recent + [now]
        self._reopen_gave_up = False
        return True

    def _reconnect_allowed(self, log):
        """Use up one of the hour's RECONNECTS_PER_HOUR presses of Reconnect.
        Before 1.3.2 nothing limited them. False (said once) when they're used
        up: the run waits, pressing nothing, until one is an hour old."""
        now = time.time()
        recent = [t for t in getattr(self, "_reconns", []) if now - t < 3600]
        if len(recent) >= RECONNECTS_PER_HOUR:
            if not getattr(self, "_reconn_gave_up", False):
                self._reconn_gave_up = True
                log("Roblox keeps disconnecting - not reconnecting again "
                    "for a while")
            return False
        self._reconns = recent + [now]
        self._reconn_gave_up = False
        return True

    def _end_run(self, log, notice):
        """Roblox's message isn't a lost connection: end the run for good.
        Nothing starts again until you press Start yourself."""
        kind, code, text = notice or ("unsure", None, "")
        said = f': "{text[:200]}"' if text else ""
        if kind == "kick":
            log(f"RUN ENDED - Roblox says you were kicked or banned{said}")
            head = "GlassMacro stopped: you were kicked or banned"
        elif text:
            log("RUN ENDED - this may be a kick, not a lost connection, so "
                f"it won't rejoin{said}")
            head = "GlassMacro stopped: this may be a kick"
        else:
            log("RUN ENDED - disconnected, and it couldn't read why, so it "
                "won't rejoin")
            head = "GlassMacro stopped: Roblox disconnected"
        try:
            shot = save_event_shot("kicked") if self.sw_shots.get() else None
        except Exception:
            shot = None
        if shot:
            log(f"  saved {shot}")
        self.running = False
        more = (f"Roblox said: {text[:300]}\n\n" if text else
                "It couldn't read Roblox's message.\n\n")
        self._ui(lambda: self._notify(
            head, more + "It won't rejoin by itself. Check what happened "
            "before you press Start again.",
            settings=False))

    def _kick_check(self, log, every=0.0):
        """Is Roblox's message for a kick, a ban or something it can't place
        on screen? Then the run ends: True. A plain lost connection is left
        to the reconnect code. every: at most this often."""
        now = time.time()
        if now - getattr(self, "_notice_at", 0.0) < every:
            return False
        self._notice_at = now
        try:
            got = read_notice()
        except Exception:
            got = None
        if not got or got[0] == "lost":
            return False
        if got[0] == "unsure" and got[1] is None:
            # a title but no code: maybe still fading in, look once more
            time.sleep(0.7)
            try:
                got = read_notice()
            except Exception:
                got = None
            if not got or got[0] == "lost":
                return False
        self._end_run(log, got)
        return True

    def _read_dialog(self, log):
        """The Reconnect / Retry box is up: read it before pressing anything.
        "lost": surely a lost connection, go on. "gone": the box went away by
        itself, nothing to press. "ended": anything else - the run is over."""
        got = None
        for i in range(4):                      # it fades in: a few looks
            if i:
                time.sleep(0.5)
            try:
                got = read_notice() or got
            except Exception:
                pass
            if got and got[1] is not None:
                break
        if got and got[0] == "lost":
            return "lost"
        if (got is None or got[1] is None) and not find_reconnect():
            return "gone"
        self._end_run(log, got)
        return "ended"

    def _frozen_check(self, log):
        """Restart Roblox if its picture hasn't moved for FROZEN_AFTER. True
        if it restarted it. Only called with Roblox in front, and the worker
        forgets the picture whenever it isn't, so paused time never counts."""
        now = time.time()
        if now - self._frame_at < FROZEN_CHECK_EVERY:
            return False
        self._frame_at = now
        thumb = frame_thumb()
        if thumb is None:
            return False
        if (self._frame is None or thumb.shape != self._frame.shape
                or int(np.abs(thumb - self._frame).max()) > FRAME_SAME):
            self._frame, self._frame_since = thumb, now
            return False
        if now - self._frame_since < FROZEN_AFTER or not self.sw_reconnect.get():
            return False
        if self._kick_check(log):
            return True                         # a message, not a freeze
        if not self._reopen_allowed(lambda: log(
                "Roblox keeps freezing - not restarting it again this hour")):
            return False
        mins = int((now - self._frame_since) / 60)
        self._frame = None
        shot = save_event_shot("frozen") if self.sw_shots.get() else None
        log(f"Roblox froze - the game picture hasn't moved for {mins} min, "
            f"restarting Roblox" + (f" - saved {shot}" if shot else ""))
        relaunch_roblox(self.place_id(), lambda m: log("  " + m))
        self._chat_after_join = True
        if self._wait_loaded(log, RELAUNCH_WAIT) and focused():
            self.rejoin_ffa(log)
        return True

    def _stuck_check(self, log, stalled, st):
        """Quiet for STALL_AFTER (nothing recognised): is the match even
        running? The AI reads the match clock every STUCK_LOOK_EVERY. The
        same time STUCK_SAME_READS reads running means a frozen match that
        never started (alone in a RUNNING match is fine - it stays); no
        clock at all for STUCK_NO_CLOCK means stuck
        on some other screen. Either way: restart Roblox and join a fresh
        FFA server, sharing the hourly restarts with closed and frozen.
        True if it restarted."""
        now = time.time()
        if stalled < STALL_AFTER:
            st["reads"], st["clock_at"] = [], now
            return False
        if now - st["at"] < STUCK_LOOK_EVERY or not self.sw_reconnect.get():
            return False
        if st["at"] and now - st["at"] > 3 * STUCK_LOOK_EVERY:
            # it hasn't looked for a while (paused while you were away, or
            # busy joining): that time proves nothing, so count afresh -
            # coming back used to restart Roblox on the very first read
            st["reads"], st["clock_at"] = [], now
        st["at"] = now
        try:
            clock = read_match_clock()
        except Exception:
            clock = None
        if clock:
            st["clock_at"] = now
        st["reads"] = (st["reads"] + [clock])[-STUCK_SAME_READS:]
        frozen = (clock and len(st["reads"]) == STUCK_SAME_READS
                  and len(set(st["reads"])) == 1)
        lost = not clock and now - st["clock_at"] >= STUCK_NO_CLOCK
        if not (frozen or lost):
            return False
        if self._kick_check(log):
            return True
        if not self._reopen_allowed(lambda: log(
                "stuck again - not restarting Roblox again this hour")):
            return False
        if frozen:
            why = (f"frozen match - the match clock has sat at {clock} for "
                   f"{STUCK_SAME_READS - 1} min, so it never started")
        else:
            why = (f"stuck - no match on screen for "
                   f"{int((now - st['clock_at']) / 60)} min")
        st["reads"], st["clock_at"] = [], now
        shot = save_event_shot("stuck") if self.sw_shots.get() else None
        log(f"{why} - restarting Roblox to join another server"
            + (f" - saved {shot}" if shot else ""))
        relaunch_roblox(self.place_id(), lambda m: log("  " + m))
        self._chat_after_join = True
        if self._wait_loaded(log, RELAUNCH_WAIT) and focused():
            self.rejoin_ffa(log)
        return True

    # ---- fullscreen. Worker thread only, like everything that sends input.
    def _fresh_fs(self):
        return {"hwnd": 0, "since": 0.0, "tries": 0, "pressed": False,
                "gave_up": False}

    def _fullscreen_tick(self, log):
        """Press F11 if Roblox has sat in a window a while. Never blocks.

        True when Roblox is fullscreen (always kept so), False while it
        is windowed, None when Roblox is not in front or cannot be read.
        """
        fs = self._fs
        h = roblox_hwnd()
        if not h or not focused():
            # the patience is 3s of watching it IN FRONT, so time spent
            # alt-tabbed away does not count towards it
            fs["since"] = 0.0
            return None
        if h != fs["hwnd"]:                  # a new Roblox gets a fresh budget
            fs.update(self._fresh_fs(), hwnd=h)
        full = roblox_fullscreen(h)
        if full is None:
            fs["since"] = 0.0
            return None
        if full:
            if fs["pressed"]:
                log("  fullscreen now")
                # F11 demonstrably works on this window, so if it ever drops
                # back to windowed it is safe to fix again
                # - and that includes waiting properly again, so a give-up
                # from earlier must not linger
                fs.update(pressed=False, tries=0, gave_up=False,
                          just_switched=True)
            fs["since"] = 0.0
            return True
        now = time.time()
        if not fs["since"]:
            fs["since"] = now
            return False
        if now - fs["since"] < FULLSCREEN_PATIENCE:
            return False
        if fs["tries"] >= FULLSCREEN_TRIES:
            if not fs["gave_up"]:
                fs["gave_up"] = True
                log("couldn't make Roblox fullscreen - press F11 in Roblox "
                    "yourself")
            return False
        fs["tries"] += 1
        fs["pressed"] = True
        fs["since"] = 0.0                    # patience starts over every press
        log("Roblox is windowed - pressing F11 for fullscreen")
        tap_key(SCAN_F11)
        return False

    def _make_fullscreen(self, log, wait=10.0):
        """Block until Roblox is fullscreen, it gave up, or `wait` runs out.

        For the places that are about to click by screen position - the join
        path above all - where a window would put every click off by the
        height of a title bar.
        """
        end = time.time() + wait
        while self.running and time.time() < end:
            state = self._fullscreen_tick(log)
            if state is True and self._fs.pop("just_switched", False):
                time.sleep(FULLSCREEN_SETTLE)    # menus re-lay out at the new size
            if state is not False or self._fs["gave_up"]:
                return
            time.sleep(0.5)

    def _join_prompt(self):
        """Where Join this game! is if we're in spectate, or None: by colour,
        and if that sees nothing the AI reads the words."""
        jb = find_join_button()
        if jb:
            return jb
        try:
            after = read_after_ffa()
        except Exception:
            after = None
        return after[1] if after and after[0] == "join" else None

    def _wait_for_match(self, log, wait, gone, spot=None):
        """Wait for the weapon picker, pressing Join this game! whenever it
        shows. spot: press it here first. True: in a match. False: it did not
        take. None: stopped, or Roblox isn't in front any more."""
        clicked, clicked_at, slips = None, float("-inf"), 0
        if spot:
            if gone():
                return None
            clicked = press_join(spot, settle=1.2)
            if clicked is None:
                return None
            clicked_at = time.time()
        log(f"  waiting {wait:.0f}s for the weapon picker")
        end = time.time() + wait
        longer = False
        read_at = time.time()
        # Join clicks give the picker more time - up to this, so a Join
        # button that never works can't keep the wait going for ever
        join_cap = end + 2 * JOIN_PICKER_WAIT
        while True:
            if time.time() >= end:
                # still on the loading screen: walking the menu again
                # would only click on it, so give the teleport more time
                if longer:
                    return False
                try:
                    still = read_after_ffa()
                except Exception:
                    still = None
                if not (still and still[0] == "teleport"):
                    return False
                longer = True
                log("  still teleporting - waiting a bit longer")
                end = time.time() + REJOIN_TELEPORT_EXTRA
                continue
            if not self.running or not focused():
                return None
            try:
                _p = self._picker_up_now()
            except Exception:
                _p = False
            if _p:
                log("  in a match")
                return True
            jb = find_join_button()
            if (not jb and time.time() - read_at >= JOIN_LOOK_EVERY
                    and time.time() - clicked_at >= JOIN_RECLICK_GAP):
                # nothing by colour (the map can be the same green): the AI
                # reads the whole screen for "Join this game!"
                jb = self._join_prompt()
                read_at = time.time()
            if jb:
                if gone():
                    return None
                since = time.time() - clicked_at
                slid = (clicked is not None and slips < 2
                        and max(abs(jb[0] - clicked[0]),
                                abs(jb[1] - clicked[1])) > JOIN_SLID)
                if since >= JOIN_RECLICK_GAP or slid:
                    if slid and since < JOIN_RECLICK_GAP:
                        slips += 1
                        log("  the button moved - clicking Join this game "
                            "again")
                    else:
                        log("  landed in spectate - clicking Join this game")
                    clicked = press_join(jb) or jb
                    clicked_at = time.time()
                    end = min(join_cap,
                              max(end, clicked_at + JOIN_PICKER_WAIT))
                else:
                    time.sleep(0.3)
                continue
            # jump only. At this point the loadout has not been chosen,
            # so there is no weapon to fire - and if the join did not take
            # we may still be on a menu, where a click presses something.
            tap_space()
            time.sleep(0.35)

    def rejoin_ffa(self, log):
        """Walk the lobby menu into a Free For All, and check it actually took.

        Walking the menu is not the same as being in a match - it can land in
        spectate, showing a "Join this game!" prompt and no weapon picker. So
        each attempt ends by watching for the picker, and walks the menu again
        if it never turns up.
        """
        path = (self.cal or {}).get("ffa_path") or default_ffa_path()
        # A way back taught on a screen of another SHAPE has its spots in the
        # wrong place across (the menus are centred). The shipped path is
        # stored as fractions of the screen, so it fits any shape.
        was = (self.cal or {}).get("layout")
        if (isinstance(was, list) and len(was) == 2 and was[0]
                and abs(was[0] - virt_size()[0]) > virt_size()[0] * 0.02):
            path = default_ffa_path()
        play, ffa, go = path

        def picker_up():
            """The match started - every remaining click would hit a weapon."""
            try:
                return self._picker_up_now()
            except Exception:
                return False

        def gone():
            """Stopped (F2), or Roblox isn't in front any more. Asked before
            EVERY click: Stop used to let the join finish its clicks - about
            ten seconds of clicking after the log said stopped."""
            return not self.running or not focused()

        for attempt in range(1, REJOIN_TRIES + 1):
            if gone():
                return False
            self._make_fullscreen(log)
            if gone() or self._kick_check(log):
                return False
            if attempt > 1:
                # the match clock showing = in a match (spectating, or the
                # picker about to open): the menu isn't there to walk, and
                # the run handles Join this game and the picker itself
                try:
                    clock = read_match_clock()
                except Exception:
                    clock = None
                if clock:
                    log(f"  already in a match (its clock says {clock}) - "
                        f"not walking the menu again")
                    return False
                log(f"  join did not take - trying again ({attempt}/{REJOIN_TRIES})")

            if picker_up():
                log("  match started - stopping the join")
                return True
            # in spectate there is no menu to walk: the clicks meant for it
            # land on the red Leave button. Press Join instead
            spot = None if find_play_button() else self._join_prompt()
            if spot:
                log("  already in spectate - pressing Join this game")
                took = self._wait_for_match(log, REJOIN_CONFIRM, gone, spot)
                if took is not False:
                    return bool(took)
                continue
            log("  clicking Play")
            # the main hub's Play is found by colour (a reward banner can sit
            # on the remembered spot); anywhere else, the remembered spot
            seen = find_play_button()
            px, py = (int(round(seen[0])), int(round(seen[1]))) if seen else play
            before = list_picture()
            if gone() or not click(px, py, settle=0.2):
                return False
            wait_menu_open(before, 1.4, stop=gone)
            if picker_up():
                log("  match started - stopping the join")
                return True
            if gone():
                return False
            secs = self.ffa_scroll()
            log("  scrolling to the bottom")
            # fast only when the AI can check it really got there
            fast = scroll_down_for(ffa[0], ffa[1], secs, stop=gone,
                                   watch=ai_available()) == "bottom"
            if gone():
                return False
            if not fast:
                time.sleep(0.8)
            if gone():
                return False
            if picker_up():
                log("  match started - stopping the join")
                return True
            # the AI reads the list; the remembered spot if it can't
            try:
                seen = find_ffa_title()
            except Exception:
                seen = None
            if fast and not seen:
                # stopped too early (a lag spike looks like the end of the
                # list), or a name it can't read: the slow way, then look again
                log("  Free For All isn't there yet - scrolling a bit more")
                scroll_down_for(ffa[0], ffa[1], secs, stop=gone)
                if gone():
                    return False
                time.sleep(0.8)
                try:
                    seen = find_ffa_title()
                except Exception:
                    seen = None
            if not seen:
                # never click the remembered spot in spectate: the red Leave
                # button is right there
                spot = self._join_prompt()
                if spot:
                    log("  landed in spectate - pressing Join this game")
                    took = self._wait_for_match(log, REJOIN_CONFIRM, gone,
                                                spot)
                    if took is not False:
                        return bool(took)
                    continue
            if seen:
                fx, fy = int(round(seen[0])), int(round(seen[1]))
                log(f"  choosing Free For All - the AI read it at ({fx}, {fy})")
            else:
                fx, fy = ffa[0], ffa[1] - FFA_CLICK_UP
                log(f"  choosing Free For All ({FFA_CLICK_UP}px higher)")
            if gone() or not click(fx, fy, settle=1.6):
                return False
            if picker_up():
                log("  match started - stopping the join")
                return True
            if gone():
                return False
            # the AI reads where Free For All led: the loading screen (no
            # Play to press - a blind click there did nothing), or spectate,
            # where the green Play sits under "Join this game!"
            try:
                after = read_after_ffa()
            except Exception:
                after = None
            wait = REJOIN_CONFIRM
            spot = None
            if after and after[0] == "teleport":
                log("  teleporting into the game - the AI saw it, "
                    "no Play to press")
                wait += REJOIN_TELEPORT_EXTRA
            else:
                jb = find_join_button()           # by colour, when it shows
                spot = jb or (after[1] if after else None)
                if spot:
                    log(f"  clicking Play to join - the AI found it under "
                        f"\"Join this game!\" at ({spot[0]:.0f}, "
                        f"{spot[1]:.0f})")
                else:
                    px, py = go[0], go[1] - GO_CLICK_UP
                    log(f"  clicking Play to join ({GO_CLICK_UP}px higher)")
                    if gone() or not click(px, py, settle=1.2):
                        return False

            # did it actually land in a match?
            took = self._wait_for_match(log, wait, gone, spot)
            if took is not False:
                return bool(took)

        log("  could not get into a match after "
            f"{REJOIN_TRIES} tries")
        return False

    def toggle_watch(self):
        if self.watching:
            self.watching = False
            self.btn_watch.configure(text="Live test")
            self._status("IDLE", SUBTLE)
            # deferred: when Start stops the test, running is set by then
            # and the pin is not re-raised over Rivals for an instant
            self.after_idle(self._apply_topmost)
            return
        if not self.cal:
            if ai_available():
                self.log("Live test shows the saved setup, and there isn't "
                         "one yet - press Start and the AI sets it up the "
                         "first time the weapon picker opens")
            else:
                self.log("calibrate first")
            return
        if self.running:
            self.log("stop the macro first")
            return
        self.watching = True
        self._drop_pin()             # the test reads the screen under us
        self.btn_watch.configure(text="Stop test")
        self._status("WATCHING", AMBER)
        threading.Thread(target=self._watch_worker, daemon=True).start()

    def _watch_worker(self):
        lo, hi = 1.0, 0.0
        while self.watching:
            try:
                score, pos = find_random(self.cal, self.tile, self.threshold())
            except Exception as exc:
                self._ui(lambda e=str(exc): self.log(f"watch failed: {e}"))
                break
            lo, hi = min(lo, score), max(hi, score)
            if pos:
                gx = pos[0] + self.cal["gl_offset"][0]
                gy = pos[1] + self.cal["gl_offset"][1]
                text = (f"picker OPEN    match {score:.2f}\n"
                        f"  Random ({pos[0]}, {pos[1]})\n"
                        f"  Launcher ({gx}, {gy})\n"
                        f"  seen {lo:.2f} - {hi:.2f}")
            else:
                text = (f"picker closed  best {score:.2f}\n"
                        f"  seen {lo:.2f} - {hi:.2f}")
            self._ui(lambda t=text: self.lbl_score.configure(text=t))
            time.sleep(0.5)
        self.watching = False
        self._ui(lambda: self.btn_watch.configure(text="Live test"))
        self._ui(self._apply_topmost)

    def toggle_run(self):
        if getattr(self, "_updating", False):
            self.log("updating - finish or close the update window first")
            return
        if self.running:
            self.running = False
            self._apply_topmost()    # _tick misses a run shorter than 1 s
            self._paint_run()
            self.session_start = None
            self._status("IDLE", MUTED)
            self.log("stopped")
            return
        # the AI is the default: with no usable setup the run reads the
        # weapon picker itself. Only a PC without text recognition still
        # needs the setup first.
        ai = ai_available()
        if not ai:
            if not self.cal:
                self.log("calibrate first")
                return
            if not self.cal.get("tab_offset"):
                self.log("recalibrate - it now needs the loadout slot too, so "
                         "it can get back to the weapons tab on its own")
                return
            dx, dy = self.cal["gl_offset"]
            if max(abs(dx), abs(dy)) < 40:
                self.log("calibration looks like the same tile twice - "
                         "recalibrate, Random first then Grenade Launcher.")
                return
        if not self._ready():
            learn = "none"
        elif ai and not same_layout(self.cal.get("layout"), layout_tag()):
            learn = "moved"
        else:
            learn = None
        self._ai_learn = learn is not None
        self._ai_learned_at = 0.0
        self._held_wrong = 0
        self._recheck_pick = False
        if self.watching:
            self.toggle_watch()
        if getattr(self, "_live_run", False):
            # restarted before _tick saw the last run end: close it while
            # its loadouts/rejoins are still counted
            try:
                self._run_ended(time.time())
            except Exception:
                pass
        self._fs = self._fresh_fs()
        self._warn_display()
        self.running = True
        self._drop_pin()             # the pin would catch the macro's clicks
        keep_awake(True)
        self._paint_run()
        self.session_start = time.time()
        self.n_picks = self.n_joins = 0
        self.n_recov = 0
        self._chat_after_join = False
        self.val_picks.configure(text="0")
        self.val_joins.configure(text="0")
        self.val_recov.configure(text="0")
        self._status("RUNNING", GREEN)
        self.log(f"started - {self.keys['stop']} stops it")
        if learn == "none":
            self.log("AI setup: no weapon setup yet - the AI reads the weapon "
                     "picker the first time it opens")
        self._worker = threading.Thread(target=self._run_worker, daemon=True)
        self._worker.start()
        try:
            self._run_started()
        except Exception:
            pass                      # stats and alerts never stop a run

    def _run_worker(self):
        picked_at = 0.0
        fails = 0
        warned = False
        beat = 0.0
        join_since = 0.0
        last_picker = 0.0
        last_known = time.time()    # last time ANY detector recognised the screen
        last_stall_shot = 0.0
        last_join_shot = 0.0
        run_t0 = time.time()
        ai_ok = ai_available()
        ai_state = {"at": 0.0, "told": 0.0, "peek": 0.0, "last": False}
        stuck_state = {"at": 0.0, "reads": [], "clock_at": time.time()}
        bad_picks = 0               # failed picks in a row, across pickers
        held = None                 # the check of what's in your hands
        self._frame, self._frame_since, self._frame_at = None, 0.0, 0.0
        self._open_if_closed(lambda m: self._ui(lambda mm=m: self.log(mm)))

        # Starting from the lobby is the normal case, so it joins by itself.
        # But "the picker is not up" does NOT mean "not in a match" - mid-round
        # it is not up either, and joining then would fire menu clicks into the
        # game. So WATCH for a while: in FFA you die often enough that the
        # picker shows up quickly, and if it never does, this is the lobby.
        for _ in range(6):                      # let the window settle
            if not self.running:
                return
            if focused():
                break
            time.sleep(0.5)
        if self.running and not focused() and bring_roblox_front():
            self._ui(lambda: self.log("brought Roblox to the front"))

        wlog = lambda m: self._ui(lambda mm=m: self.log(mm))
        if self.running and focused():
            self._make_fullscreen(wlog)
        if self.running and focused():
            self._chat("start", wlog)
        if self.running and focused():
            if at_hub():
                self._ui(lambda: self.log("in the hub - joining FFA"))
                self.rejoin_ffa(
                    lambda m: self._ui(lambda mm=m: self.log(mm)))
            else:
                self._ui(lambda: self.log(
                    "not in the hub - already in a match or an intermission, "
                    "just playing"))
        while self.running:
            if not focused():
                self._frame = None          # paused time never counts as frozen
                if self._roblox_closed_check(wlog):
                    picked_at = 0.0
                    fails = 0
                    warned = False
                    last_known = time.time()
                    continue
                if (user_idle_seconds() >= KEEP_FRONT_IDLE
                        and time.time() - getattr(self, "_front_tried", 0.0) >= KEEP_FRONT_EVERY):
                    self._front_tried = time.time()
                    if bring_roblox_front():
                        self._ui(lambda: self.log(
                            "brought Roblox back to the front (you were away)"))
                        continue
                if not warned:
                    self._ui(lambda: self.log(
                        "PAUSED - Roblox is not the focused window"))
                    warned = True
                    beat = time.time()
                elif time.time() - beat > HEARTBEAT:
                    beat = time.time()
                    self._ui(lambda: self.log("still paused - Roblox not in front"))
                time.sleep(0.5)
                continue
            if warned:
                self._ui(lambda: self.log("Roblox is back in front - resuming"))
            warned = False

            # Windowed, everything positional is off by a title bar - so hold
            # still for the few seconds it takes to fix. Once it has given up,
            # carry on anyway: a macro that stops dead helps nobody.
            if (self._fullscreen_tick(wlog) is False
                    and not self._fs["gave_up"]):
                time.sleep(0.5)
                continue
            if self._fs.pop("just_switched", False):
                time.sleep(FULLSCREEN_SETTLE)    # menus re-lay out at the new size
                continue

            # kicked or banned: the run ends here, whatever else is going on
            if self._kick_check(wlog, NOTICE_EVERY):
                break

            if self._frozen_check(wlog):
                picked_at = 0.0
                fails = 0
                last_known = time.time()
                continue

            if time.time() - beat > HEARTBEAT and self._using_ai():
                beat = time.time()
                self._ui(lambda: self.log(
                    "still running - the AI is waiting for the weapon picker"))
            elif time.time() - beat > HEARTBEAT:
                beat = time.time()
                try:
                    sc, _p = find_random(self.cal, self.tile, self.threshold())
                    where = "picker up" if _p else "in game / no picker"
                    self._ui(lambda s=sc, w=where: self.log(
                        f"still running - {w} (match {s:.2f})"))
                except Exception:
                    self._ui(lambda: self.log("still running"))

            # Checked before the quiet window: seeing the hub is a certain
            # answer, not a guess, so there is nothing to wait for. The quiet
            # window exists for the screens in between rounds, which this is
            # not.
            if at_hub():
                last_known = time.time()
                self._ui(lambda: self.log("in the hub - joining FFA"))
                self.rejoin_ffa(
                    lambda m: self._ui(lambda mm=m: self.log(mm)))
                picked_at = 0.0
                join_since = 0.0
                last_picker = 0.0
                continue

            # Quiet only suppresses the RISKY actions - clicking dialogs and
            # join prompts during the screens between rounds. It must not take
            # over the loop: it used to return early here, which meant that for
            # the whole minute after a loadout was picked - i.e. while actually
            # playing - the macro jumped but never fired.
            quiet = (last_picker and
                     time.time() - last_picker < POST_MATCH_QUIET)

            if not quiet and self.sw_reconnect.get():
                rc = find_reconnect()
                if rc:
                    # 1.3.2: read what it says BEFORE pressing anything
                    said = self._read_dialog(wlog)
                    if said == "ended":
                        break
                    if said == "gone":
                        continue
                    if not self._reconnect_allowed(wlog):
                        self._frame = None      # waiting isn't frozen
                        time.sleep(5.0)
                        continue
                    shot = (save_event_shot("dialog", rc)
                            if self.sw_shots.get() else None)
                    self._ui(lambda r=rc, f=shot: self.log(
                        f"connection dialog - clicking the right-hand button "
                        f"at ({r[0]:.0f}, {r[1]:.0f})"
                        + (f" - saved {f}" if f else "")))
                    click(rc[0], rc[1], settle=1.0)
                    self._chat_after_join = True

                    # Reconnect works; Retry does not. Rather than tell the two
                    # dialogs apart, see whether the click helped - if a dialog
                    # is still up, the click was never going to work.
                    time.sleep(6.0)
                    said = (self._read_dialog(wlog) if find_reconnect()
                            else "gone")
                    if said == "ended":
                        break
                    if said == "lost":
                        # shares the hour's restarts with closed and frozen
                        # (before 1.3.2 this one had no limit at all)
                        if not self._reopen_allowed(lambda: wlog(
                                "Roblox keeps disconnecting - not restarting "
                                "it again this hour")):
                            self._frame = None
                            time.sleep(5.0)
                            continue
                        shot = (save_event_shot("stuck")
                                if self.sw_shots.get() else None)
                        self._ui(lambda f=shot: self.log(
                            "  still stuck - restarting Roblox instead"
                            + (f" - saved {f}" if f else "")))
                        relaunch_roblox(
                            self.place_id(),
                            lambda m: self._ui(lambda mm=m: self.log("  " + mm)))
                        if self._wait_loaded(wlog, RELAUNCH_WAIT) \
                                and focused():
                            self.rejoin_ffa(wlog)
                        picked_at = 0.0
                        fails = 0
                        continue
                    # reconnecting lands in the LOBBY, not the match: wait
                    # until it shows, then join
                    self._ui(lambda: self.log("  rejoining - waiting for the "
                                              "hub to load"))
                    if self._wait_loaded(wlog, RECONNECT_WAIT) and focused():
                        self.rejoin_ffa(wlog)
                    picked_at = 0.0
                    fails = 0
                    continue

            jb = None if quiet else find_join_button()
            if jb:
                last_known = time.time()
                if not join_since:
                    join_since = time.time()
                    shot = None
                    if (self.sw_shots.get()
                            and time.time() - last_join_shot > 120):
                        last_join_shot = time.time()
                        shot = save_event_shot("join", jb)
                    self._ui(lambda f=shot: self.log(
                        "Join prompt showing - waiting to see if the next "
                        "round starts on its own"
                        + (f" - saved {f}" if f else "")))
                elif time.time() - join_since > JOIN_BUTTON_PATIENCE:
                    shot = (save_event_shot("joinclick", jb)
                            if self.sw_shots.get() else None)
                    self._ui(lambda j=jb, f=shot: self.log(
                        f"still spectating - clicking Join this game at "
                        f"({j[0]:.0f}, {j[1]:.0f})"
                        + (f" - saved {f}" if f else "")))
                    click(jb[0], jb[1], settle=1.5)
                    join_since = 0.0
                    picked_at = 0.0
                    continue
                tap_space()
                time.sleep(0.35)
                continue
            join_since = 0.0

            stalled = time.time() - last_known
            if (stalled > STALL_AFTER
                    and time.time() - last_stall_shot > STALL_EVERY):
                last_stall_shot = time.time()
                try:
                    os.makedirs(STALL_DIR, exist_ok=True)
                    img = grab_bgr()
                    nm = time.strftime("%m%d_%H%M%S") + "_stall.png"
                    write_png(os.path.join(STALL_DIR, nm), img)
                    trim_folder(STALL_DIR, KEEP_STALLS)
                    self._ui(lambda m=int(stalled / 60), f=nm: self.log(
                        f"quiet for {m} min (not died, nothing to do - "
                        f"still playing) - saved {f}"))
                except Exception as exc:
                    self._ui(lambda e=str(exc): self.log(
                        f"could not save a stall shot: {e}"))
            if ai_ok and self._stuck_check(wlog, stalled, stuck_state):
                picked_at = 0.0
                fails = 0
                last_known = time.time()
                continue

            if self._using_ai():
                # no setup it trusts: the AI looks for the picker itself
                try:
                    got = self._ai_look(ai_state, wlog)
                except Exception as exc:
                    got = False
                    if time.time() - ai_state["told"] > 60:
                        ai_state["told"] = time.time()
                        self._ui(lambda e=str(exc): self.log(
                            f"AI setup: couldn't look at the screen ({e})"))
                if got:
                    last_picker = last_known = time.time()
                    picked_at = 0.0
                    fails = bad_picks = 0
                    continue                # picks straight away, next look
                if got is None:
                    # a picker it couldn't read yet: hands off - no jump, no
                    # click, either could land on a weapon
                    last_picker = last_known = time.time()
                    time.sleep(0.3)
                    continue
                # no picker: jump, so it respawns. No firing - no loadout
                # has been chosen yet, and a click could hit a menu.
                tap_space()
                time.sleep(0.2)
                continue

            try:
                score, pos = find_random(self.cal, self.tile, self.threshold())
            except Exception as exc:
                self._ui(lambda e=str(exc): self.log(f"stopped on an error: {e}"))
                break

            if pos:
                last_picker = last_known = time.time()
                # Only pick once per appearance - re-picking every loop would
                # fight the menu while it animates away.
                if time.time() - picked_at > REPICK_LOCKOUT:
                    # a new pick, a new check. Not before: the menu still
                    # sliding away after a pick would cancel that pick's check
                    held = None
                    self._ui(lambda s=score: self.log(
                        f"picker up (match {s:.2f}) - choosing loadout"))
                    if self._pick(pos):
                        picked_at = time.time()
                        fails = bad_picks = 0
                        self._ui(lambda: self.log("  done, back to jumping"))
                        # a few seconds on, the AI reads what's in your hands
                        held = (self._held_start() if ai_ok
                                and self._held_wrong < HELD_GIVE_UP else None)
                        if self._chat_after_join:
                            # back in Free For All after a disconnect
                            self._chat_after_join = False
                            time.sleep(CHAT_AFTER_PICK)
                            if self.running and focused():
                                self._chat("rejoin", wlog)
                    else:
                        # back off rather than retrying flat out. The old code
                        # logged hundreds of identical failures a minute and
                        # hammered the screen grab for nothing.
                        fails += 1
                        bad_picks += 1
                        if (ai_ok and bad_picks >= AI_RELEARN_FAILS
                                and time.time() - self._ai_learned_at
                                > AI_RELEARN_GAP):
                            # the setup keeps missing: read the picker again
                            # rather than keep failing the same way
                            self._ai_learn = True
                            bad_picks = fails = 0
                            self._ui(lambda n=AI_RELEARN_FAILS: self.log(
                                f"AI setup: {n} picks in a row failed - the AI "
                                "reads the weapon picker again"))
                            continue
                        wait = min(30.0, 2.0 * fails)
                        if fails in (1, 3, 6) or fails % 15 == 0:
                            self._ui(lambda f=fails, w=wait: self.log(
                                f"  failed {f}x - waiting {w:.0f}s before trying again"))
                        time.sleep(wait)
                else:
                    time.sleep(0.4)
            else:
                # The picker is gone, so whatever was chosen is locked in. Clear
                # the lockout: if it opens again - respawn, new round, or dying
                # mid-choice - that is a fresh loadout and should be picked at
                # once rather than waiting out a timer from the last one.
                picked_at = 0.0
                fails = 0
                if held and time.time() >= held["due"]:
                    try:
                        held = self._held_check(held, wlog)
                    except Exception:
                        held = None       # a check never stops the run
                since = time.time() - max(last_picker, run_t0)
                peek = (ai_ok and since > AI_PEEK_AFTER
                        and time.time() - ai_state["peek"] > AI_PEEK_EVERY)
                glanced = False
                if (ai_ok and not peek and since > AI_GLANCE_AFTER
                        and time.time() >= ai_state.get("glance", 0.0)):
                    # a quick glance (0.15 s) with the built-in Random
                    # picture: a picker the saved one no longer matches gets
                    # the full AI look within seconds, not minutes - and no
                    # shots fired into it meanwhile. A real event picker
                    # scored 0.66 on the saved picture, 0.90 on this one.
                    ai_state["glance"] = time.time() + AI_GLANCE_EVERY
                    try:
                        peek = glanced = (random_ref_quick(grab_gray())
                                          >= PICKER_HINT_REF)
                    except Exception:
                        peek = False
                if peek:
                    # no picker matched for a while - is one open that the
                    # saved pictures no longer recognise?
                    ai_state["peek"] = time.time()
                    try:
                        if self._ai_peek(wlog):
                            continue
                    except Exception:
                        pass
                    if glanced:
                        # the glance was wrong: don't pay for a full look
                        # every 2 s on a screen that only looks like one
                        ai_state["glance"] = time.time() + AI_GLANCE_BACKOFF
                tap_space()
                # only ever fires with the picker CLOSED, so a stray click can
                # never land in the weapon menu
                # firing while jumping is always on now - it is what makes
                # the launcher do anything, and there was no reason to turn it
                # off. Only ever fires with the picker CLOSED.
                click_here()
                time.sleep(0.35)

        self.running = False
        self._ui(self._paint_run)
        self.session_start = None
        self._ui(lambda: self._status("IDLE", SUBTLE))

    def _snap(self, pos, gx, gy, tag, img=None):
        """Save what the screen looked like, with the click marked. The
        picture is taken right here; drawing on it and writing the file happen
        on the side, so a pick never waits for the disk."""
        try:
            img = (grab_bgr() if img is None else img).copy()
        except Exception as exc:
            self._ui(lambda e=str(exc): self.log(f"  could not save shot: {e}"))
            return
        threading.Thread(target=self._snap_save, args=(img, pos, gx, gy, tag),
                         daemon=True).start()

    def _snap_save(self, img, pos, gx, gy, tag):
        try:
            os.makedirs(SHOT_DIR, exist_ok=True)
            # where Random was matched
            cv2.circle(img, (int(pos[0]), int(pos[1])), 26, (0, 255, 0), 3)
            cv2.putText(img, "RANDOM", (int(pos[0]) - 40, int(pos[1]) - 34),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
            # where it is about to click
            cv2.circle(img, (int(gx), int(gy)), 26, (0, 0, 255), 3)
            cv2.line(img, (int(gx) - 34, int(gy)), (int(gx) + 34, int(gy)),
                     (0, 0, 255), 2)
            cv2.line(img, (int(gx), int(gy) - 34), (int(gx), int(gy) + 34),
                     (0, 0, 255), 2)
            cv2.putText(img, "CLICK", (int(gx) - 34, int(gy) + 54),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
            name = time.strftime("%H%M%S") + "_" + tag + ".png"
            write_png(os.path.join(SHOT_DIR, name), img)
            trim_folder(SHOT_DIR, KEEP_PICKS)
            self._ui(lambda nm=name: self.log(f"  saved {nm}"))
        except Exception as exc:
            self._ui(lambda e=str(exc): self.log(f"  could not save shot: {e}"))

    def _pick_still(self, pos):
        """Wait until the picker has stopped moving, SETTLE at most."""
        end = time.time() + SETTLE
        was = menu_look(pos)
        while time.time() < end:
            time.sleep(min(PICK_LOOK_GAP, max(0.0, end - time.time())))
            now = menu_look(pos)
            if (was is not None and now is not None
                    and menu_changed(was, now) < PICK_STILL):
                return
            was = now

    def _pick_moved(self, pos, was):
        """After a click: wait until the menu shows something else (the next
        tab, or the game once it closes). False if nothing changed within
        BETWEEN_CLICKS. When the screen can't be read it waits that long, like
        every version before 1.3.3 did, and says True."""
        if was is None:
            time.sleep(BETWEEN_CLICKS)
            return True
        end = time.time() + BETWEEN_CLICKS
        while self.running:
            if menu_changed(was, menu_look(pos)) >= PICK_CHANGED:
                time.sleep(PICK_READY)
                return True
            if time.time() >= end:
                return False
            time.sleep(PICK_LOOK_GAP)
        return True

    def _pick_click(self, x, y, pos, move_settle, still):
        """One click in the picker, then on as soon as the menu moves on. If
        nothing changed and still() says the tile is there, the click got lost:
        once more. False if the cursor would not move."""
        for again in (False, True):
            seen = {}
            if not click(x, y, settle=0.0, move_settle=move_settle, fast=True,
                         look=lambda: seen.update(was=menu_look(pos))):
                return False
            if self._pick_moved(pos, seen.get("was")) or again:
                return True
            if not self.running or not focused() or not still():
                return True
            self._ui(lambda: self.log("  that click did nothing - once more"))
        return True

    def _picked(self, before, pos, spot):
        """Right after the launcher's click: what is in the loadout slot?
        "launcher", "other", or None when it can't tell (that changes nothing)."""
        if not self.cal.get("tab_offset") or not self.running:
            return None
        try:
            what, like = picked_weapon(before, grab_bgr(), pos, spot,
                                       self.cal["tab_offset"])
        except Exception:
            what, like = None, 0.0
        if what == "launcher":
            self._ui(lambda: self.log(
                f"  checked: it's the Grenade Launcher (match {like:.2f})"))
        elif what == "other":
            self._ui(lambda: self.log(
                f"NOTE: that picked another weapon, not the Grenade Launcher "
                f"(match {like:.2f}) - going back for it"))
        else:
            self._ui(lambda: self.log(
                f"  couldn't check what it picked (match {like:.2f})"))
        return what

    def _pick_again(self, before, pos, spot):
        """The click picked another weapon: back to the weapons tab and click
        the launcher, once. When that doesn't work either, the rest of the
        loadout is still picked, and the AI reads the next picker first.
        before: the picker from before the first click, its slot still empty."""
        self._recheck_pick = True
        if not self.running or not focused():
            return
        click(pos[0] + self.cal["tab_offset"][0],
              pos[1] + self.cal["tab_offset"][1], settle=0.7)
        real = verify_launcher(self.cal, spot, self.threshold())[1]
        if real is not None and ai_available():
            # its picture may be on the wrong weapon: the name decides
            try:
                real = self._ai_recheck(pos, real) or real
            except Exception:
                pass
        if real is None or not self.running or not focused():
            self._ui(lambda: self.log(
                "  couldn't go back - the next pick gets checked first"))
            return
        nx, ny = self.gl_nudge()
        if self._pick_click(real[0] + nx, real[1] + ny, pos, None,
                            lambda: verify_launcher(self.cal, real,
                                                    self.threshold())[1]):
            self._recheck_pick = self._picked(before, pos, real) == "other"

    def _pick(self, pos):
        gx = pos[0] + self.cal["gl_offset"][0]
        gy = pos[1] + self.cal["gl_offset"][1]
        self._pick_still(pos)

        if self._recheck_pick and ai_available():
            # the last pick left another weapon in your hands: the AI reads
            # this picker before anything is clicked
            self._recheck_pick = False
            try:
                spot = self._ai_recheck(pos, (gx, gy))
            except Exception:
                spot = None
            if spot is None:
                self._ui(lambda: self.log(
                    "  AI check: couldn't read this picker - kept the setup"))
            elif spot != (gx, gy):
                self._ui(lambda a=spot, b=(gx, gy): self.log(
                    f"AI check: the Grenade Launcher is at {a}, the setup "
                    f"said {b} - setup fixed"))
                gx, gy = spot
            else:
                # the pick was right, so the name read in your hands was the
                # launcher's after all (a skin's own name, say) or misread.
                # More checks this run could only warn about it again
                self._held_wrong = HELD_GIVE_UP
                self._ui(lambda: self.log(
                    "  AI check: the setup still points at the Grenade "
                    "Launcher - the name in your hands may be a skin's, so "
                    "it stopped checking for this run"))

        if self.cal.get("_gl_tile") is None:
            self._ui(lambda: self.log(
                "  cannot check the launcher - recalibrate to enable that"))
        else:
            score, real = verify_launcher(self.cal, (gx, gy), self.threshold())
            if real is None and self.cal.get("tab_offset"):
                # not where it was taught. FIRST make sure the weapons tab is
                # showing: Random looks identical in all four tabs, so click
                # the primary slot and look again. Hunting the grid before
                # this let a look-alike on ANOTHER tab pass for the launcher -
                # a player got stuck clicking Subspace Tripmine (a utility,
                # banned in FFA) over and over (GitHub issue #3).
                tx = pos[0] + self.cal["tab_offset"][0]
                ty = pos[1] + self.cal["tab_offset"][1]
                self._ui(lambda s=score: self.log(
                    f"  launcher not in its spot (match {s:.2f}) - "
                    f"switching to the weapons tab"))
                if not self.running or not focused():
                    return False
                click(tx, ty, settle=0.7)
                score, real = verify_launcher(self.cal, (gx, gy),
                                              self.threshold())
            if real is None:
                # on the weapons tab and still not there: the roster may have
                # changed, so look across the whole grid - with a firmer
                # match than one spot needs
                gscore, greal = find_launcher_in_grid(
                    self.cal, pos, max(self.threshold(), GRID_MIN))
                if greal:
                    self._ui(lambda g=greal, s=gscore: self.log(
                        f"  launcher has MOVED - found at {g} (match {s:.2f})"))
                    score, real = gscore, greal
            if real is None and ai_available():
                # its picture is nowhere on the grid - a new skin, or an
                # event moved the weapons. The AI reads the names instead, so
                # this pick still goes through and the setup is fixed now,
                # not after three failed picks.
                try:
                    fixed = self._ai_fix_launcher(pos)
                except Exception:
                    fixed = None
                if fixed:
                    real = fixed
                    gx, gy = fixed
                    self._ui(lambda g=fixed: self.log(
                        f"AI setup: the launcher's picture changed - read its "
                        f"name at {g} and updated the setup"))
            if real is None:
                self._ui(lambda s=score: self.log(
                    f"  NOT the launcher there (match {s:.2f}) - not clicking"))
                return False
            if real != (gx, gy):
                self._ui(lambda r=real, s=score: self.log(
                    f"  launcher confirmed, corrected to {r} (match {s:.2f})"))
            gx, gy = real

        nx, ny = self.gl_nudge()
        gx, gy = gx + nx, gy + ny
        try:
            before = grab_bgr().copy()
        except Exception:
            before = None
        if self.sw_shots.get():
            self._snap(pos, gx, gy, "launcher", before)
        self._ui(lambda: self.log(
            f"  grenade launcher ({gx}, {gy})"
            + (f"  [nudged {nx:+d},{ny:+d}]" if (nx or ny) else "")))
        if not self.running or not focused():
            self._ui(lambda: self.log("  stopped - nothing clicked"))
            return False
        spot = (gx - nx, gy - ny)        # where its picture is
        if not self._pick_click(
                gx, gy, pos, None,
                lambda: self.cal.get("_gl_tile") is not None and
                verify_launcher(self.cal, spot, self.threshold())[1]):
            self._ui(lambda: self.log("  CURSOR WOULD NOT MOVE - nothing clicked"))
            return False
        n = self.randoms()
        if n and self._picked(before, pos, spot) == "other":
            self._pick_again(before, pos, spot)
        prev = None                      # where the last Random click went
        for i in range(n):
            if not self.running or not focused():
                self._ui(lambda: self.log("  interrupted part way through"))
                return False
            # the third tab's Random does not line up with the others, so
            # that one click gets nudged up by a measured amount
            dy = -self.nudge3() if i == 2 else 0
            self._ui(lambda i=i, n=n, dy=dy: self.log(
                f"  random {i + 1}/{n}" + (f"  (up {-dy}px)" if dy else "")))
            # a Random on the very spot the last one was (the 2nd) has no
            # move to wait out
            spot = (pos[0], pos[1] + dy)
            if not self._pick_click(
                    spot[0], spot[1], pos,
                    0.03 if spot == prev else PICK_MOVE_SETTLE,
                    # Random sits in the same place on every tab, so once
                    # more is always right (the mouse on top of it hides it
                    # from find_random)
                    lambda: True):
                self._ui(lambda: self.log("  cursor would not move"))
                return False
            prev = spot
        return True

    def _close(self):
        was_running = self.running
        self.running = self.watching = False
        if getattr(self, "_live_run", False):
            # closing mid-run is a clean end: final stats and the alert
            try:
                now = time.time()
                self._run_ended(now, "closed" if was_running else "stop",
                                ran=now - self.session_start
                                if self.session_start else None)
            except Exception:
                pass
            try:
                if self._sender:
                    self._sender.flush(2)
            except Exception:
                pass
        # remember a tuned threshold, so it does not have to be set every run
        if self.cal:
            try:
                self.cal["threshold"] = self.threshold()
                self.cal["randoms"] = self.randoms()
                self.cal["nudge3"] = self.nudge3()
                self.cal["gl_nudge"] = list(self.gl_nudge())
                self.cal["ffa_scroll_secs"] = self.ffa_scroll()
                self.cal["place_id"] = self.place_id()
                save_cal(self.cal)
            except Exception:
                pass
        # a page / size / position change from the last second is still
        # waiting on its timer: save it now (no-op when withdrawn/iconic)
        if getattr(self, "_win_save", None):
            try:
                self.after_cancel(self._win_save)
            except Exception:
                pass
            self._save_window()
        self.destroy()


def main():
    """What the exe (run.py) and `python glassmacro.py` do."""
    if len(sys.argv) >= 3 and sys.argv[1] == "--exe":
        os.environ["GLASSMACRO_EXE"] = sys.argv[2]      # own_exe()
        del sys.argv[1:3]
    if len(sys.argv) >= 5 and sys.argv[1] == "--finish-update":
        finish_update(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        if len(sys.argv) >= 3 and sys.argv[1] == "--after":
            # restarted from the Misc page: the old copy still holds the
            # one-copy lock until it has closed
            try:
                _wait_for_exit(int(sys.argv[2]))
            except (ValueError, OSError):
                pass
        if claim_single_instance():
            rotate_log()
            GlassMacro().mainloop()
            if _reopen:
                sys.exit(REOPEN_CODE)


if __name__ == "__main__":
    main()
