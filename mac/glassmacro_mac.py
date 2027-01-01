"""GlassMacro on a Mac - TEST BUILD.

glassmacro.py is the Windows app, unchanged. This file runs it on macOS by
putting stand-ins in place of the Windows parts BEFORE it is imported:

- ctypes.windll / WinDLL: a fake user32 / kernel32 that answers the calls
  GlassMacro makes (cursor, screen size, the Roblox window, key and mouse
  input...) with Apple's own APIs (Quartz, AppKit). Anything not covered
  answers 0 and is written to the test log once, so a tester's log says what
  is still missing.
- the 'keyboard' library (needs root on a Mac): a small stand-in on pynput.
- Windows' text reader (the AI): Apple Vision, returning the same words list.
- screenshots: the main display in real pixels (Retina = 2x), like Windows.

Everything is logged to mac-test-log.txt. When GlassMacro is closed, the logs
and a few screenshots are zipped onto the Desktop for the tester to send back.

GLASSMAC_SIM=1 runs the same wiring on Windows against a pretend Mac (no Apple
APIs), so the stand-ins can be checked before anyone tries a real Mac.
"""
import atexit
import ctypes
import datetime
import glob
import importlib
import json
import math
import os
import platform
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
IS_MAC = sys.platform == "darwin"
SIM = os.environ.get("GLASSMAC_SIM") == "1"
# GitHub's build Mac: open everything, close after this many seconds, never ask anything
CLOSE_AFTER = float(os.environ.get("GLASSMAC_CLOSE_AFTER") or 0)
# ...or play mac/pretend_rivals.py for this many seconds first
PLAY = float(os.environ.get("GLASSMAC_PLAY") or 0)
QUIET = SIM or CLOSE_AFTER > 0 or PLAY > 0 or os.environ.get("GLASSMAC_CHECK_ONLY") == "1"
FROZEN = bool(getattr(sys, "frozen", False))             # GlassMacro.app
MAC_TEST_VER = "mac-beta-5"

# ---- where everything goes (set before glassmacro reads LOCALAPPDATA) -------
if SIM:
    os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glassmac-sim-")   # never the real data
elif IS_MAC:
    os.environ["LOCALAPPDATA"] = os.path.expanduser("~/Library/Application Support")
DATA = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "GlassMacro")
TEST_DIR = os.path.join(DATA, "mac-test")
os.makedirs(TEST_DIR, exist_ok=True)
MAC_LOG = os.path.join(TEST_DIR, "mac-test-log.txt")
_log_lock = threading.Lock()
_said = set()


def mlog(msg, once=None):
    """One line in mac-test-log.txt (and the Terminal). once=key: only the first time."""
    if once is not None:
        if once in _said:
            return
        _said.add(once)
    line = f"{datetime.datetime.now():%H:%M:%S.%f}"[:12] + f"  {msg}"
    with _log_lock:
        try:
            with open(MAC_LOG, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
    try:
        print(line, flush=True)
    except Exception:
        pass


def mlog_exc(where):
    mlog(f"ERROR in {where}:\n" + traceback.format_exc().rstrip())


# ---- key codes: Windows scancodes / VKs -> Mac virtual key codes -------------
SCAN_TO_MAC = {
    0x01: 53, 0x0E: 51, 0x0F: 48, 0x1C: 36, 0x1D: 59, 0x2A: 56, 0x36: 60, 0x38: 58, 0x39: 49,
    0x35: 44, 0x33: 43, 0x34: 47, 0x27: 41, 0x28: 39, 0x1A: 33, 0x1B: 30, 0x29: 50, 0x0C: 27,
    0x0D: 24, 0x2B: 42,
    0x02: 18, 0x03: 19, 0x04: 20, 0x05: 21, 0x06: 23, 0x07: 22, 0x08: 26, 0x09: 28, 0x0A: 25,
    0x0B: 29,
    0x10: 12, 0x11: 13, 0x12: 14, 0x13: 15, 0x14: 17, 0x15: 16, 0x16: 32, 0x17: 34, 0x18: 31,
    0x19: 35, 0x1E: 0, 0x1F: 1, 0x20: 2, 0x21: 3, 0x22: 5, 0x23: 4, 0x24: 38, 0x25: 40,
    0x26: 37, 0x2C: 6, 0x2D: 7, 0x2E: 8, 0x2F: 9, 0x30: 11, 0x31: 45, 0x32: 46,
    0x3B: 122, 0x3C: 120, 0x3D: 99, 0x3E: 118, 0x3F: 96, 0x40: 97, 0x41: 98, 0x42: 100,
    0x43: 101, 0x44: 109, 0x57: 103, 0x58: 111,
}
SCAN_F11 = 0x57          # on a Mac F11 is Show Desktop: never sent
_VK_SCAN = {0x0D: 0x1C, 0x1B: 0x01, 0x20: 0x39, 0x09: 0x0F, 0x08: 0x0E, 0x10: 0x2A,
            0xA0: 0x2A, 0x11: 0x1D, 0xA2: 0x1D, 0x12: 0x38, 0xA4: 0x38, 0xBF: 0x35}
_VK_SCAN.update({0x30 + i: s for i, s in enumerate((0x0B, 0x02, 0x03, 0x04, 0x05, 0x06,
                                                     0x07, 0x08, 0x09, 0x0A))})
_VK_SCAN.update({ord(c): s for c, s in zip(
    "QWERTYUIOPASDFGHJKLZXCVBNM",
    (0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1E, 0x1F, 0x20, 0x21,
     0x22, 0x23, 0x24, 0x25, 0x26, 0x2C, 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x32))})
_VK_SCAN.update({0x70 + i: s for i, s in enumerate((0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x41,
                                                     0x42, 0x43, 0x44, 0x57, 0x58))})


def vk_to_mac(vk):
    scan = _VK_SCAN.get(int(vk))
    return SCAN_TO_MAC.get(scan) if scan is not None else None


# ---- the Mac itself ----------------------------------------------------------
class MacBackend:
    """Everything the stand-ins need from macOS. Coordinates in and out are
    REAL PIXELS of the main display (points x Retina scale), like Windows."""

    def __init__(self):
        import Quartz
        import AppKit
        self.Q, self.AK = Quartz, AppKit
        self._frac = [0.0, 0.0]
        self._went = (0.0, 0.0, -9.0)       # where the last move went, and when
        self._buttons = set()
        self._mods = set()
        self._grab_way = None
        self._roblox_pid = None
        self._wins = (-9.0, [])
        self._away = (-9.0, [])
        self.loop_running = False           # True once GlassMacro's window runs

    # display (asked of macOS at most every 2 seconds)
    def _cached(self, key, fn):
        now = time.monotonic()
        got = getattr(self, "_c_" + key, None)
        if got is None or now - got[0] > 2.0:
            got = (now, fn())
            setattr(self, "_c_" + key, got)
        return got[1]

    def scale(self):
        def ask():
            try:
                return float(self.AK.NSScreen.mainScreen().backingScaleFactor()) or 1.0
            except Exception:
                return 2.0
        return self._cached("scale", ask)

    def points(self):
        def ask():
            b = self.Q.CGDisplayBounds(self.Q.CGMainDisplayID())
            return int(b.size.width), int(b.size.height)
        return self._cached("points", ask)

    def pixels(self):
        w, h = self.points()
        s = self.scale()
        return int(round(w * s)), int(round(h * s))

    def notch_top(self):
        """Points hidden by the camera notch at the top (0 on Macs without one)."""
        def ask():
            try:
                return float(self.AK.NSScreen.mainScreen().safeAreaInsets().top)
            except Exception:
                return 0.0
        return self._cached("notch", ask)

    def work_area_points(self):
        """(left, top, right, bottom) of the main screen minus menu bar and Dock, Tk coords."""
        scr = self.AK.NSScreen.mainScreen()
        full, vis = scr.frame(), scr.visibleFrame()
        top = full.size.height - (vis.origin.y + vis.size.height)
        return (int(vis.origin.x), int(top), int(vis.origin.x + vis.size.width),
                int(top + vis.size.height))

    # keys and the mouse
    def input_level(self):
        """Where presses and moves go in. macOS 27.3 only takes them at the top
        (the HID level) from apps that may control the whole Mac, and drops the
        rest without a word. One level lower, at the session, they arrive in the
        apps you picked - so being allowed to control only Roblox is enough."""
        def ask():
            Q = self.Q
            try:
                if os.environ.get("GLASSMAC_LEVEL") == "session" or not Q.CGPreflightPostEventAccess():
                    mlog("input goes in at the session level (allowed for the picked apps only)", once="level-s")
                    return Q.kCGSessionEventTap
            except Exception:
                mlog_exc("asking how input may go in")
            mlog("input goes in at the HID level", once="level-h")
            return Q.kCGHIDEventTap
        return self._cached("level", ask)

    def _post(self, ev):
        self.Q.CGEventPost(self.input_level(), ev)

    # mouse
    def cursor_points(self):
        p = self.Q.CGEventGetLocation(self.Q.CGEventCreate(None))
        return float(p.x), float(p.y)

    def cursor_pixels(self):
        x, y = self.cursor_points()
        s = self.scale()
        return int(round(x * s)), int(round(y * s))

    def _mouse_type(self, moved=True):
        Q = self.Q
        if "left" in self._buttons:
            return Q.kCGEventLeftMouseDragged
        if "right" in self._buttons:
            return Q.kCGEventRightMouseDragged
        return Q.kCGEventMouseMoved

    def move_rel_pixels(self, dx, dy):
        Q, s = self.Q, self.scale()
        # half a point (one Retina pixel) can go unnoticed: move a whole one
        dx, dy = (((1 if d > 0 else -1) * s if 0 < abs(d) < s else d) for d in (dx, dy))
        self._frac[0] += dx / s
        self._frac[1] += dy / s
        mx, my = int(self._frac[0]), int(self._frac[1])
        self._frac[0] -= mx
        self._frac[1] -= my
        x, y = self.cursor_points()
        if time.monotonic() - self._went[2] < 0.008:
            x, y = self._went[:2]           # macOS hasn't moved it yet
        w, h = self.points()
        nx, ny = min(max(x + dx / s, 0), w - 1), min(max(y + dy / s, 0), h - 1)
        self._went = (nx, ny, time.monotonic())
        ev = Q.CGEventCreateMouseEvent(None, self._mouse_type(), (nx, ny), Q.kCGMouseButtonLeft)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaX, mx)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaY, my)
        self._post(ev)

    def move_abs_pixels(self, px, py):
        Q, s = self.Q, self.scale()
        ev = Q.CGEventCreateMouseEvent(None, self._mouse_type(), (px / s, py / s),
                                       Q.kCGMouseButtonLeft)
        self._post(ev)

    def button(self, which, down):
        Q = self.Q
        kinds = {("left", True): Q.kCGEventLeftMouseDown, ("left", False): Q.kCGEventLeftMouseUp,
                 ("right", True): Q.kCGEventRightMouseDown, ("right", False): Q.kCGEventRightMouseUp}
        btn = Q.kCGMouseButtonLeft if which == "left" else Q.kCGMouseButtonRight
        ev = Q.CGEventCreateMouseEvent(None, kinds[(which, down)], self.cursor_points(), btn)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, 1)
        self._post(ev)
        (self._buttons.add if down else self._buttons.discard)(which)

    def wheel(self, notches):
        """One wheel notch is 3 lines, like on Windows."""
        Q = self.Q
        ev = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 1, int(notches) * 3)
        self._post(ev)

    # keyboard
    MOD_FLAGS = {56: "Shift", 60: "Shift", 59: "Control", 62: "Control", 58: "Alternate",
                 61: "Alternate", 55: "Command", 54: "Command"}

    def _flags(self):
        f = 0
        for code in self._mods:
            f |= getattr(self.Q, "kCGEventFlagMask" + self.MOD_FLAGS[code])
        return f

    def key(self, code, down, extra_flags=0):
        Q, code = self.Q, int(code)
        if code in self.MOD_FLAGS:
            (self._mods.add if down else self._mods.discard)(code)
        ev = Q.CGEventCreateKeyboardEvent(None, code, bool(down))
        Q.CGEventSetFlags(ev, self._flags() | extra_flags)
        self._post(ev)

    def fullscreen(self):
        """Roblox into macOS full screen (what F11 does on Windows): through
        Accessibility, else the usual Control-Command-F."""
        pid = self.roblox_pid()
        try:
            import ApplicationServices as AS
            app = AS.AXUIElementCreateApplicationWithPID(pid) if hasattr(
                AS, "AXUIElementCreateApplicationWithPID") else AS.AXUIElementCreateApplication(pid)
            err, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
            if not err and wins:
                err = AS.AXUIElementSetAttributeValue(wins[0], "AXFullScreen", True)
                mlog(f"full screen through Accessibility: {'ok' if not err else f'error {err}'}")
                if not err:
                    return True
            else:
                mlog(f"full screen: Accessibility gave no Roblox window (error {err})")
        except Exception:
            mlog_exc("full screen through Accessibility")
        self.activate_roblox()
        Q = self.Q
        for down in (True, False):
            self.key(3, down, Q.kCGEventFlagMaskCommand | Q.kCGEventFlagMaskControl)
        mlog("full screen: pressed Control-Command-F")
        return True

    def type_unicode(self, text):
        Q = self.Q
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(None, 0, down)
            Q.CGEventKeyboardSetUnicodeString(ev, len(text), text)
            self._post(ev)

    def key_down_now(self, code):
        """Is this key physically held? (keys this app presses don't count)"""
        Q = self.Q
        return bool(Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, int(code)))

    def caps_lock(self):
        Q = self.Q
        flags = Q.CGEventSourceFlagsState(Q.kCGEventSourceStateCombinedSessionState)
        return bool(flags & Q.kCGEventFlagMaskAlphaShift)

    def idle_seconds(self):
        Q = self.Q
        return float(Q.CGEventSourceSecondsSinceLastEventType(
            Q.kCGEventSourceStateHIDSystemState, Q.kCGAnyInputEventType))

    # windows
    def roblox_windows(self):
        """[(window number, pid, (x, y, w, h) points)] of Roblox's on-screen
        windows, biggest first. Asked of macOS at most 4 times a second."""
        now = time.monotonic()
        if now - self._wins[0] < 0.25:
            return self._wins[1]
        out = self._roblox_windows()
        out.sort(key=lambda w: -w[2][2] * w[2][3])
        if out:
            self._roblox_pid = out[0][1]
        self._wins = (now, out)
        return out

    def roblox_away(self):
        """Roblox's windows that are open but not on screen: full screen has
        its own Space, so looking at another one (or minimising Roblox) hides
        it. Without this that looked like "running with no window", and
        GlassMacro restarted Roblox. Same shape as roblox_windows()."""
        now = time.monotonic()
        if now - self._away[0] >= 0.5:
            out = self._roblox_windows(everywhere=True)
            out.sort(key=lambda w: -w[2][2] * w[2][3])
            if out:
                self._roblox_pid = out[0][1]
                mlog(f"Roblox is open on another Space or minimised: {out[0][2]}", once="away")
            self._away = (now, out)
        return self._away[1]

    def _roblox_windows(self, everywhere=False):
        Q = self.Q
        out = []
        infos = Q.CGWindowListCopyWindowInfo(
            (Q.kCGWindowListOptionAll if everywhere else Q.kCGWindowListOptionOnScreenOnly)
            | Q.kCGWindowListExcludeDesktopElements, Q.kCGNullWindowID) or []
        for w in infos:
            owner = str(w.get("kCGWindowOwnerName") or "")
            if not owner.lower().startswith("roblox") or "studio" in owner.lower():
                continue
            if int(w.get("kCGWindowLayer", 1)) != 0:
                continue
            if float(w.get("kCGWindowAlpha", 1)) <= 0:
                continue
            b = w.get("kCGWindowBounds") or {}
            box = (int(b.get("X", 0)), int(b.get("Y", 0)), int(b.get("Width", 0)),
                   int(b.get("Height", 0)))
            if box[2] < (640 if everywhere else 200) or box[3] < (400 if everywhere else 150):
                continue                    # apps keep small windows nobody ever sees
            mlog(f"Roblox window: owner '{owner}', pid {w.get('kCGWindowOwnerPID')}, "
                 f"bounds {box} points", once=f"win{owner}{box}")
            out.append((int(w.get("kCGWindowNumber")), int(w.get("kCGWindowOwnerPID")), box))
        return out

    def _turn(self, secs=0.0):
        """Wait, and let macOS tell us what changed. NSWorkspace only hears which
        app is in front when the main loop turns. During the start check nobody
        turns it yet, so Roblox came to the front and the answer stayed "no"."""
        end = time.monotonic() + secs
        if not self.loop_running and threading.current_thread() is threading.main_thread():
            try:
                from Foundation import NSDate, NSRunLoop
                NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(max(secs, 0.001)))
            except Exception:
                mlog_exc("turning the main loop")
        time.sleep(max(0.0, end - time.monotonic()))

    def front_pid(self):
        if not self.loop_running:
            self._turn()
        app = self.AK.NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app is not None else 0

    def roblox_pid(self):
        if self._roblox_pid is None:
            self.roblox_windows()
        return self._roblox_pid

    def activate_roblox(self):
        pid = self.roblox_pid()
        if not pid:
            return False
        app = self.AK.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return False
        try:
            if app.isHidden():
                app.unhide()
            app.activateWithOptions_(self.AK.NSApplicationActivateIgnoringOtherApps)
        except Exception:
            mlog_exc("activate Roblox")
        for _ in range(25):
            if self.front_pid() == pid:
                mlog("brought Roblox to the front (NSRunningApplication)", once="act1")
                return True
            self._turn(0.02)
        bid = str(app.bundleIdentifier() or "com.roblox.RobloxPlayer")
        subprocess.run(["open", "-b", bid], capture_output=True, timeout=10)
        for _ in range(75):           # a full-screen app slides in, that takes a second
            if self.front_pid() == pid:
                mlog(f"brought Roblox to the front (open -b {bid})", once="act2")
                return True
            self._turn(0.02)
        mlog("could NOT bring Roblox to the front", once="act3")
        return False

    # screen
    def grab_pixels(self):
        """The whole main display as a PIL RGB image, in real pixels."""
        from PIL import Image
        if self._grab_way != "screencapture":
            try:
                Q = self.Q
                img = Q.CGDisplayCreateImage(Q.CGMainDisplayID())
                if img is None:
                    raise RuntimeError("CGDisplayCreateImage gave nothing")
                w, h = Q.CGImageGetWidth(img), Q.CGImageGetHeight(img)
                bpr = Q.CGImageGetBytesPerRow(img)
                data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(img))
                pic = Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", bpr, 1)
                if self._grab_way is None:
                    mlog(f"screenshots: Quartz CGDisplayCreateImage works ({w}x{h})")
                self._grab_way = "quartz"
                return self._sized(pic.convert("RGB"))
            except Exception as exc:
                mlog(f"screenshots: Quartz failed ({exc!r}), using screencapture", once="grabq")
                self._grab_way = "screencapture"
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            subprocess.run(["screencapture", "-x", "-m", "-t", "png", path],
                           capture_output=True, timeout=15)
            pic = Image.open(path)
            pic.load()
            mlog(f"screenshots: screencapture works ({pic.size[0]}x{pic.size[1]})", once="grabs")
            return self._sized(pic.convert("RGB"))
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def grab_part(self, x, y, w, h):
        """A small piece of the 1080-tall picture, grey, and where it really
        starts: (picture, x, y). Much quicker than the whole Retina screen."""
        import cv2
        import numpy as np
        from fractions import Fraction
        Q = self.Q
        tall = self.points()[1]
        k = tall / 1080.0                         # points per pixel of the 1080-tall picture
        d = Fraction(1080, int(tall)).denominator
        d = d if d <= 40 else 1                   # start where both grids meet: no half pixels
        x0, y0 = int(x * k // d) * d, int(y * k // d) * d
        x1, y1 = int(-(-(x + w) * k // d)) * d, int(-(-(y + h) * k // d)) * d
        img = Q.CGDisplayCreateImageForRect(Q.CGMainDisplayID(), Q.CGRectMake(x0, y0, x1 - x0, y1 - y0))
        if img is None:
            raise RuntimeError("CGDisplayCreateImageForRect gave nothing")
        pw, ph, bpr = Q.CGImageGetWidth(img), Q.CGImageGetHeight(img), Q.CGImageGetBytesPerRow(img)
        data = bytes(Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(img)))
        pic = np.frombuffer(data, np.uint8)[:ph * bpr].reshape(ph, bpr)[:, :pw * 4].reshape(ph, pw, 4)
        size = (max(1, round((x1 - x0) / k)), max(1, round((y1 - y0) / k)))
        if size != (pw, ph):
            pic = cv2.resize(pic, size, interpolation=cv2.INTER_AREA if ph > size[1] else cv2.INTER_LINEAR)
        return cv2.cvtColor(pic, cv2.COLOR_BGRA2GRAY), round(x0 / k), round(y0 / k)

    def _sized(self, pic):
        want = self.pixels()
        if pic.size != want:
            mlog(f"screenshot is {pic.size}, screen is {want} px: resized", once=f"sz{pic.size}")
            from PIL import Image
            pic = pic.resize(want, Image.BILINEAR)
        return pic

    # permissions
    def permissions(self):
        out = {}
        try:
            out["screen_recording"] = bool(self.Q.CGPreflightScreenCaptureAccess())
        except Exception as exc:
            out["screen_recording"] = f"unknown ({exc!r})"
        try:
            from ApplicationServices import AXIsProcessTrusted
            out["accessibility"] = bool(AXIsProcessTrusted())
            if out["accessibility"] and new_control_page() and not self.Q.CGPreflightPostEventAccess() \
                    and self.control_details().get("Roblox allowed") is False:
                out["accessibility"] = False        # 27.3: allowed, but for other apps than Roblox
        except Exception as exc:
            out["accessibility"] = f"unknown ({exc!r})"
        try:
            out["input_monitoring"] = bool(self.Q.CGPreflightListenEventAccess())
        except Exception as exc:
            out["input_monitoring"] = f"unknown ({exc!r})"
        return out

    def control_details(self):
        """For the log: macOS 27.3 allows controlling app by app, so "allowed"
        can be true while Roblox itself isn't."""
        out = {}
        try:
            out["may control the whole Mac"] = bool(self.Q.CGPreflightPostEventAccess())
        except Exception as exc:
            out["may control the whole Mac"] = f"unknown ({exc!r})"
        if new_control_page():
            try:
                import ApplicationServices as AS
                key = getattr(AS, "kAXTrustedCheckOptionTargetBundleIdentifier",
                              "AXTrustedCheckOptionTargetBundleIdentifier")
                out["Roblox allowed"] = bool(AS.AXIsProcessTrustedWithOptions({key: "com.roblox.RobloxPlayer"}))
            except Exception as exc:
                out["Roblox allowed"] = f"unknown ({exc!r})"
        return out

    def ask_permissions(self):
        try:
            if not self.Q.CGPreflightScreenCaptureAccess():
                self.Q.CGRequestScreenCaptureAccess()
        except Exception:
            mlog_exc("asking for Screen Recording")
        try:
            from ApplicationServices import (AXIsProcessTrustedWithOptions,
                                             kAXTrustedCheckOptionPrompt)
            AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
        except Exception:
            mlog_exc("asking for Accessibility")
        try:                       # 27.3: this is what puts GlassMacro in the new page's list
            if new_control_page() and not self.Q.CGPreflightPostEventAccess():
                self.Q.CGRequestPostEventAccess()
        except Exception:
            mlog_exc("asking to press keys and click")
        try:
            if not self.Q.CGPreflightListenEventAccess():
                self.Q.CGRequestListenEventAccess()
        except Exception:
            mlog_exc("asking for Input Monitoring")

    # text reading (Apple Vision)
    def vision_languages(self):
        import Vision
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(self._levels()[self.read_way])
        try:
            langs, _err = req.supportedRecognitionLanguagesAndReturnError_(None)
            return [str(x) for x in (langs or [])]
        except Exception:
            return ["en-US"]

    def my_languages(self):
        """The languages in System Settings, best first."""
        try:
            from Foundation import NSLocale
            return [str(x) for x in NSLocale.preferredLanguages()]
        except Exception:
            return ["en-US"]

    # Apple has two readers. On GitHub's macOS 27 the accurate one fails on
    # every picture and the fast one works, so: accurate, and fast when it fails.
    # GLASSMAC_READER=fast tries the fast one on a Mac where both work.
    read_way, read_fails = os.environ.get("GLASSMAC_READER") or "accurate", 0

    @staticmethod
    def _levels():
        import Vision
        return {"accurate": Vision.VNRequestTextRecognitionLevelAccurate,
                "fast": Vision.VNRequestTextRecognitionLevelFast}

    def _read(self, data, lang, way):
        """(it worked, what it found, the error)"""
        import Vision
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(self._levels()[way])
        req.setUsesLanguageCorrection_(False)
        req.setRecognitionLanguages_([lang])
        ok, err = handler.performRequests_error_([req], None)
        return bool(ok), list(req.results() or []), err

    # The fast one misses a name here and there, but not the same ones at every
    # size: these three together read Random and Grenade Launcher on a 1080p and
    # on a MacBook Air screen, every time (GitHub's Mac, 2026-12-31).
    FAST_SIZES = (1.0, 0.85, 1.25)

    def read_words(self, gray, lang="en-US"):
        """[(text, x, y, w, h, line)] like Windows' reader, from a greyscale numpy picture."""
        if self.read_way == "accurate":
            words = self._read_picture(gray, lang, "accurate")
            if words is not None:
                self.read_fails = 0
                return words
            self.read_fails += 1
            if self.read_fails >= 3:                 # not just once: stop trying it
                self.read_way = "fast"
        import cv2
        out, lines = [], 0
        for k in self.FAST_SIZES:
            pic = gray if k == 1.0 else cv2.resize(gray, None, fx=k, fy=k, interpolation=(
                cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC))
            for t, x, y, ww, hh, line in self._read_picture(pic, lang, "fast") or []:
                out.append((t, int(round(x / k)), int(round(y / k)), int(round(ww / k)), int(round(hh / k)),
                            lines + line))
            lines = max([q[5] for q in out] or [-1]) + 1
        return out

    @staticmethod
    def _split(text, way):
        """[(word, where it starts, how long)]. The fast reader writes
        "Gr.enade.Launcher": a dot before a capital is a space, others go."""
        if way != "fast":
            return [(m.group(), m.start(), len(m.group())) for m in re.finditer(r"\S+", text)]
        return [(re.sub(r"(?<=[^\W\d_])[.\u2022*:-]+(?=[^\W\d_])", "", m.group()), m.start(), len(m.group()))
                for m in re.finditer(r"(?:(?![.\u2022*]+[A-Z])\S)+", text)]

    def _read_picture(self, gray, lang, way):
        """One read. None: the reader itself failed."""
        from Foundation import NSData
        import cv2
        h, w = gray.shape[:2]
        ok, png = cv2.imencode(".png", gray)
        raw = png.tobytes()
        data = NSData.dataWithBytes_length_(raw, len(raw))
        ok, found, err = self._read(data, lang, way)
        if not ok:
            mlog(f"Apple's {way} reader failed ({lang}): {err}", once=f"noread{way}{lang}")
            return None
        lines = []
        for obs in found:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            cand = cands[0]
            text = str(cand.string())
            lb = obs.boundingBox()
            words = []
            for word, start, size in self._split(text, way):
                bb = lb
                try:
                    box, _err = cand.boundingBoxForRange_error_((start, size), None)
                    if box is not None:
                        bb = box.boundingBox()
                except Exception:
                    pass
                x = bb.origin.x * w
                y = (1.0 - bb.origin.y - bb.size.height) * h
                words.append((word, x, y, bb.size.width * w, bb.size.height * h))
            if words:
                top = (1.0 - lb.origin.y - lb.size.height) * h
                lines.append((top, lb.origin.x * w, words))
        lines.sort(key=lambda t: (round(t[0] / max(1.0, h * 0.015)), t[1]))
        out = []
        for i, (_top, _left, words) in enumerate(lines):
            for word, x, y, ww, hh in words:
                out.append((word, int(round(x)), int(round(y)), int(round(ww)), int(round(hh)), i))
        return out


class SimBackend:
    """A pretend Mac for checking the wiring on Windows: a 1440x900 Retina
    screen, Roblox in front and full screen, every action recorded."""

    def __init__(self):
        self.calls = []
        self.cur = [720.0, 450.0]
        self.caps = False
        self.screen = None
        self.notch = 0.0                     # 32 = a MacBook with a notch
        self.win = (0, 0, 1440, 900)         # Roblox's window, points

    def scale(self):
        return 2.0

    def points(self):
        return 1440, 900

    def pixels(self):
        return 2880, 1800

    def work_area_points(self):
        return (0, 25, 1440, 820)

    def cursor_points(self):
        return tuple(self.cur)

    def cursor_pixels(self):
        return int(self.cur[0] * 2), int(self.cur[1] * 2)

    def move_rel_pixels(self, dx, dy):
        self.cur = [min(max(self.cur[0] + dx / 2, 0), 1439), min(max(self.cur[1] + dy / 2, 0), 899)]
        self.calls.append(("move", dx, dy))

    def move_abs_pixels(self, px, py):
        self.cur = [px / 2, py / 2]
        self.calls.append(("move_abs", px, py))

    def button(self, which, down):
        self.calls.append(("button", which, down))

    def wheel(self, notches):
        self.calls.append(("wheel", notches))

    def notch_top(self):
        return self.notch

    def key(self, code, down, extra_flags=0):
        self.calls.append(("key", code, down))

    def fullscreen(self):
        self.calls.append(("fullscreen",))
        self.win = (0, int(self.notch), 1440, 900 - int(self.notch))
        return True

    def type_unicode(self, text):
        self.calls.append(("type", text))

    def key_down_now(self, code):
        return False

    def caps_lock(self):
        return self.caps

    def idle_seconds(self):
        return 3.0

    def roblox_windows(self):
        return [(4242, 777, self.win)] if self.win else []

    def roblox_away(self):
        return []

    def front_pid(self):
        return 777

    def roblox_pid(self):
        return 777

    def activate_roblox(self):
        self.calls.append(("activate",))
        return True

    def grab_pixels(self):
        from PIL import Image
        return (self.screen or Image.new("RGB", (2880, 1800), (20, 30, 40))).copy()

    def permissions(self):
        return {"screen_recording": True, "accessibility": True}

    def ask_permissions(self):
        pass

    def vision_languages(self):
        return ["en-US", "ru-RU", "ja-JP", "ko-KR", "zh-Hans", "zh-Hant", "yue-Hans"]

    def my_languages(self):
        return ["en-US"]

    def read_words(self, gray, lang="en-US"):
        self.calls.append(("ocr", gray.shape, lang))
        return [("Random", 10, 20, 80, 22, 0), ("Launcher", 100, 20, 90, 22, 0)]


B = None            # the backend in use


# ---- the fake Windows DLLs -----------------------------------------------------
class _Fn:
    """A fake DLL function: callable, and takes restype / argtypes like a real one."""

    def __init__(self, dll, name, impl):
        self.dll, self.name, self.impl = dll, name, impl
        self.restype = None
        self.argtypes = None
        self.errcheck = None

    def __call__(self, *a):
        try:
            return self.impl(*a)
        except Exception:
            mlog_exc(f"{self.dll}.{self.name}")
            return 0


def _missing(dll, name):
    def impl(*a):
        mlog(f"not on Mac yet: {dll}.{name} (answered 0)", once=f"miss:{dll}.{name}")
        return 0
    return impl


def _obj(p):
    """The value behind ctypes.byref(x) / pointer(x). Not `or`: a c_uint
    holding 0 counts as false."""
    for attr in ("_obj", "contents"):
        try:
            got = getattr(p, attr)
        except (AttributeError, ValueError):
            continue
        if got is not None:
            return got
    return p


_TICK0 = time.monotonic()


def _tick_ms():
    return int((time.monotonic() - _TICK0) * 1000 + 10_000_000) & 0xFFFFFFFF


_surrogate = [None]
_held = {"keys": set(), "buttons": set()}   # what this app is holding down right now


def release_all(why="quit"):
    """Let go of every key and mouse button GlassMacro is holding, so nothing
    stays stuck in Roblox after Cmd+Q, a crash or the window closing."""
    keys, buttons = sorted(_held["keys"]), sorted(_held["buttons"])
    for code in keys:
        try:
            B.key(code, False)
        except Exception:
            pass
    for b in buttons:
        try:
            B.button(b, False)
        except Exception:
            pass
    _held["keys"].clear()
    _held["buttons"].clear()
    if keys or buttons:
        mlog(f"{why}: let go of keys {keys} and buttons {buttons}")


_sent = {"keys": 0, "moves": 0, "clicks": 0, "wheel": 0, "typed": 0}


def _send_input(n, pinp, size):
    inp = _obj(pinp)
    try:
        if int(inp.type) == 1:
            _key_input(inp.u.ki)
        elif int(inp.type) == 0:
            _mouse_input(inp.u.mi)
    except Exception:
        mlog_exc("SendInput")
        return 0
    return 1


def _key_input(ki):
    flags, up = int(ki.dwFlags), bool(int(ki.dwFlags) & 0x0002)
    if flags & 0x0004:                                    # KEYEVENTF_UNICODE
        if up:
            return
        unit = int(ki.wScan)
        if 0xD800 <= unit <= 0xDBFF:
            _surrogate[0] = unit
            return
        if 0xDC00 <= unit <= 0xDFFF and _surrogate[0] is not None:
            text = (bytes([_surrogate[0] & 0xFF, _surrogate[0] >> 8, unit & 0xFF, unit >> 8])
                    .decode("utf-16-le", "replace"))
            _surrogate[0] = None
        else:
            text = chr(unit)
        B.type_unicode(text)
        _sent["typed"] += 1
        return
    if flags & 0x0008:                                    # KEYEVENTF_SCANCODE
        scan = int(ki.wScan)
        if scan == SCAN_F11:                  # on a Mac F11 is Show Desktop
            if not up:
                mlog("F11 wanted (Roblox full screen): using macOS full screen instead")
                B.fullscreen()
            return
        code = SCAN_TO_MAC.get(scan)
        what = f"scancode 0x{scan:02X}"
    else:
        code = vk_to_mac(int(ki.wVk))
        what = f"VK 0x{int(ki.wVk):02X}"
    if code is None:
        mlog(f"no Mac key for {what}: not sent", once=f"nokey{what}")
        return
    B.key(code, not up)
    (_held["keys"].discard if up else _held["keys"].add)(code)
    if not up:
        _sent["keys"] += 1
        if _sent["keys"] <= 20:
            mlog(f"key {what} -> Mac key {code}")


def _mouse_input(mi):
    f = int(mi.dwFlags)
    if f & 0x0001:                                        # MOVE
        if f & 0x8000:                                    # ABSOLUTE (0..65535)
            x0, y0, w, h = view()
            B.move_abs_pixels(x0 + int(mi.dx) * w / 65535.0, y0 + int(mi.dy) * h / 65535.0)
        else:
            B.move_rel_pixels(int(mi.dx), int(mi.dy))
        _sent["moves"] += 1
    for bit, which, down in ((0x0002, "left", True), (0x0004, "left", False),
                             (0x0008, "right", True), (0x0010, "right", False)):
        if f & bit:
            B.button(which, down)
            (_held["buttons"].add if down else _held["buttons"].discard)(which)
            if down:
                _sent["clicks"] += 1
                if _sent["clicks"] <= 20:
                    mlog(f"{which} click at {_cursor_view()} px")
    if f & 0x0800:                                        # WHEEL
        data = int(mi.mouseData) & 0xFFFFFFFF
        if data > 0x7FFFFFFF:
            data -= 1 << 32
        B.wheel(int(round(data / 120.0)) or (1 if data > 0 else -1))
        _sent["wheel"] += 1


_VIEW = {"t": -9.0, "v": None}


def view():
    """(x, y, w, h), in pixels of the whole display, of what GlassMacro takes
    for "the screen". The whole display - except when Roblox is in full screen
    on a MacBook with a camera notch: macOS puts it BELOW the notch, so the
    screen is Roblox's window, and screenshots don't get a black band on top
    that would throw every position off."""
    now = time.monotonic()
    if _VIEW["v"] is not None and now - _VIEW["t"] < 0.5:
        return _VIEW["v"]
    W, H = B.pixels()
    v = (0, 0, W, H)
    top = B.notch_top()
    wins = B.roblox_windows()
    if top > 0 and wins:
        Wp, Hp = B.points()
        x, y, w, h = wins[0][2]
        if abs(x) <= 1 and abs(y - top) <= 2 and abs(w - Wp) <= 1 and abs(h - (Hp - top)) <= 2:
            s = B.scale()
            v = (0, int(round(y * s)), W, H - int(round(y * s)))
    if v != _VIEW["v"]:
        mlog(f"the screen GlassMacro sees: {v[2]}x{v[3]} px at ({v[0]}, {v[1]})"
             + (" - Roblox full screen under the notch" if v[1] else ""))
    _VIEW.update(t=now, v=v)
    return v


def _cursor_view():
    x0, y0, _w, _h = view()
    x, y = B.cursor_pixels()
    return x - x0, y - y0


def _roblox_ids():
    return [w[0] for w in B.roblox_windows() or B.roblox_away()]


def _get_cursor(pp):
    p = _obj(pp)
    p.x, p.y = _cursor_view()
    return 1


def _metrics(i):
    _x, _y, w, h = view()
    return {0: w, 1: h, 78: w, 79: h}.get(int(i), 0)


def _async_key(vk):
    code = vk_to_mac(int(vk))
    return 0x8000 if code is not None and B.key_down_now(code) else 0


def _key_state(vk):
    return 1 if int(vk) == 0x14 and B.caps_lock() else 0


def _enum_windows(cb, lp):
    for wid in _roblox_ids():
        if not cb(wid, lp):
            break
    return 1


def _window_text(h, buf, n):
    if int(h or 0) in _roblox_ids():
        buf.value = "Roblox"
        return 6
    return 0


def _foreground():
    wins = B.roblox_windows()
    if wins and B.front_pid() == wins[0][1]:
        return wins[0][0]
    return 1                                    # some other window


def _is_iconic(h):
    return 0 if int(h or 0) in [w[0] for w in B.roblox_windows()] else 1


def _window_rect(h, pr):
    """Roblox's window in real pixels, measured from the screen's corner
    (so full screen reads (0, 0, screen width, screen height), like Windows)."""
    for wid, _pid, (x, y, w, hh) in B.roblox_windows():
        if wid == int(h or 0):
            s = B.scale()
            x0, y0, _vw, _vh = view()
            r = _obj(pr)
            r.left, r.top = int(round(x * s)) - x0, int(round(y * s)) - y0
            r.right = int(round((x + w) * s)) - x0
            r.bottom = int(round((y + hh) * s)) - y0
            return 1
    return 0


def _last_input(pli):
    li = _obj(pli)
    li.dwTime = (_tick_ms() - int(B.idle_seconds() * 1000)) & 0xFFFFFFFF
    return 1


def _spi(action, param, pv, winini):
    if int(action) == 0x30:                     # SPI_GETWORKAREA, in Tk's units (points)
        r = _obj(pv)
        r.left, r.top, r.right, r.bottom = B.work_area_points()
        return 1
    return 0


def _monitor_info(mon, pmi):
    """The main screen, in Tk's units: GlassMacro's window opens where it was last time."""
    mi = _obj(pmi)
    left, top, right, bottom = B.work_area_points()
    w, h = B.points()
    for name, box in (("mon", (0, 0, w, h)), ("work", (left, top, right, bottom))):
        r = getattr(mi, name)
        r.left, r.top, r.right, r.bottom = box
    return 1


USER32 = {
    "SendInput": _send_input, "GetCursorPos": _get_cursor, "GetSystemMetrics": _metrics,
    "GetAsyncKeyState": _async_key, "GetKeyState": _key_state,
    "VkKeyScanW": lambda ch: -1, "MapVirtualKeyW": lambda *a: 0,
    "EnumWindows": _enum_windows, "GetWindowTextW": _window_text,
    "IsWindowVisible": lambda h: 1 if int(h or 0) in _roblox_ids() else 0,
    "GetForegroundWindow": _foreground, "IsIconic": _is_iconic,
    "ShowWindow": lambda h, c: 1 if B.activate_roblox() else 0,
    "SetForegroundWindow": lambda h: 1 if B.activate_roblox() else 0,
    "BringWindowToTop": lambda h: 1 if B.activate_roblox() else 0,
    "keybd_event": lambda *a: 0,                # (the Alt tap: nothing on a Mac)
    "GetWindowThreadProcessId": lambda *a: 0, "AttachThreadInput": lambda *a: 0,
    "GetWindowRect": _window_rect, "GetLastInputInfo": _last_input,
    "GetDpiForSystem": lambda: int(round(96 * B.scale())),
    "SystemParametersInfoW": _spi, "FindWindowW": lambda *a: 0, "LoadIconW": lambda *a: 0,
    "GetParent": lambda *a: 0, "MonitorFromPoint": lambda *a: 1,
    "MonitorFromWindow": lambda *a: 1, "MonitorFromRect": lambda *a: 1, "GetMonitorInfoW": _monitor_info,
}


def _dpi_for_monitor(mon, kind, px, py):
    dpi = int(round(96 * B.scale()))        # Retina = 200%, the way Windows would put it
    _obj(px).value = dpi
    _obj(py).value = dpi
    return 0


SHCORE = {"GetDpiForMonitor": _dpi_for_monitor, "GetScaleFactorForDevice": lambda *a: 100}
KERNEL32 = {
    "GetTickCount": _tick_ms, "GetCurrentThreadId": lambda: threading.get_ident() & 0xFFFFFFFF,
    "SetThreadExecutionState": lambda f: 1, "CreateMutexW": lambda *a: 1,
}
SILENT = {"SetCurrentProcessExplicitAppUserModelID", "DwmSetWindowAttribute",
          "SetProcessDpiAwareness", "SetProcessDpiAwarenessContext", "SetProcessDPIAware"}
IMPLS = {"user32": USER32, "kernel32": KERNEL32, "shcore": SHCORE}


class FakeDLL:
    def __init__(self, name):
        self._name = str(name).lower().replace(".dll", "")

    def __getattr__(self, attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        impl = IMPLS.get(self._name, {}).get(attr)
        if impl is None:
            impl = (lambda *a: 0) if attr in SILENT else _missing(self._name, attr)
        fn = _Fn(self._name, attr, impl)
        setattr(self, attr, fn)
        return fn


class FakeWindll:
    def __init__(self):
        self._dlls = {}

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        key = name.lower()
        if key not in self._dlls:
            self._dlls[key] = FakeDLL(key)
        return self._dlls[key]


def _fake_wintypes():
    """ctypes.wintypes for a Python that can't import the real one."""
    c = ctypes
    m = types.ModuleType("ctypes.wintypes")
    names = dict(BYTE=c.c_byte, WORD=c.c_ushort, DWORD=c.c_ulong, LONG=c.c_long,
                 ULONG=c.c_ulong, SHORT=c.c_short, USHORT=c.c_ushort, INT=c.c_int,
                 UINT=c.c_uint, BOOL=c.c_long, BOOLEAN=c.c_byte, FLOAT=c.c_float,
                 DOUBLE=c.c_double, CHAR=c.c_char, WCHAR=c.c_wchar, LPCWSTR=c.c_wchar_p,
                 LPWSTR=c.c_wchar_p, LPCSTR=c.c_char_p, LPSTR=c.c_char_p, LPVOID=c.c_void_p,
                 LPCVOID=c.c_void_p, HANDLE=c.c_void_p, HWND=c.c_void_p, HINSTANCE=c.c_void_p,
                 HMODULE=c.c_void_p, HICON=c.c_void_p, HMONITOR=c.c_void_p, HDC=c.c_void_p,
                 HKEY=c.c_void_p, WPARAM=c.c_size_t, LPARAM=c.c_ssize_t, ATOM=c.c_ushort,
                 COLORREF=c.c_ulong, LCID=c.c_ulong, LANGID=c.c_ushort)
    for k, v in names.items():
        setattr(m, k, v)

    class POINT(c.Structure):
        _fields_ = [("x", c.c_long), ("y", c.c_long)]

    class RECT(c.Structure):
        _fields_ = [("left", c.c_long), ("top", c.c_long), ("right", c.c_long),
                    ("bottom", c.c_long)]

    class SIZE(c.Structure):
        _fields_ = [("cx", c.c_long), ("cy", c.c_long)]

    class MSG(c.Structure):
        _fields_ = [("hWnd", c.c_void_p), ("message", c.c_uint), ("wParam", c.c_size_t),
                    ("lParam", c.c_ssize_t), ("time", c.c_ulong), ("pt", POINT)]
    m.POINT, m.RECT, m.SIZE, m.MSG = POINT, RECT, SIZE, MSG
    m.LPPOINT, m.LPRECT = c.POINTER(POINT), c.POINTER(RECT)
    return m


# ---- the 'keyboard' library, on pynput ---------------------------------------------
class _KeyEvent:
    def __init__(self, event_type, name):
        self.event_type, self.name, self.scan_code, self.time = event_type, name, 0, time.time()


# Mac key codes of the keys GlassMacro listens for: its hotkeys are F keys,
# and Esc cancels a setup step.
POLL_KEYS = {53: "esc", 122: "f1", 120: "f2", 99: "f3", 118: "f4", 96: "f5", 97: "f6",
             98: "f7", 100: "f8", 101: "f9", 109: "f10", 103: "f11", 111: "f12",
             105: "f13", 107: "f14", 113: "f15", 106: "f16", 64: "f17", 79: "f18",
             80: "f19", 90: "f20"}
POLL_EVERY = 0.025


class FakeKeyboard(types.ModuleType):
    """add_hotkey / remove_hotkey / read_event / is_pressed: all GlassMacro
    uses. It asks macOS 40 times a second whether those keys are held, which
    needs no listener (pynput's can crash a window app on newer macOS)."""

    def __init__(self):
        super().__init__("keyboard")
        self._hot = {}
        self._next = 1
        self._q = queue.Queue(maxsize=200)
        self._down = set()
        self._thread = None
        self._lock = threading.Lock()

    def _start(self):
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._poll, daemon=True)
            self._thread.start()
        mlog("keys: watching F1-F20 and Esc (on a MacBook hold fn for an F key)")

    def _put(self, ev):
        try:
            self._q.put_nowait(ev)
        except queue.Full:
            try:
                self._q.get_nowait()
            except queue.Empty:
                pass
            self._q.put_nowait(ev)

    def _poll(self):
        errors = 0
        while True:
            for code, name in POLL_KEYS.items():
                try:
                    held = B.key_down_now(code)
                except Exception:
                    errors += 1
                    if errors == 1:
                        mlog_exc("reading keys")
                    held = False
                if held and name not in self._down:
                    self._down.add(name)
                    self._put(_KeyEvent("down", name))
                    mlog(f"key pressed: {name}", once=f"kp{name}")
                    for key, cb in list(self._hot.values()):
                        if key == name:
                            threading.Thread(target=cb, daemon=True).start()
                elif not held and name in self._down:
                    self._down.discard(name)
                    self._put(_KeyEvent("up", name))
            time.sleep(POLL_EVERY)

    def add_hotkey(self, hotkey, callback, *a, **k):
        self._start()
        h = self._next
        self._next += 1
        self._hot[h] = (str(hotkey).lower(), callback)
        mlog(f"hotkey {hotkey} set (on a MacBook press fn + {str(hotkey).upper()})",
             once=f"hk{hotkey}")
        return h

    def remove_hotkey(self, h):
        self._hot.pop(h, None)

    def read_event(self, suppress=False):
        """The next key event from now on (like the real one: older ones don't count)."""
        self._start()
        since = time.time()
        while True:
            ev = self._q.get()
            if ev.time >= since:
                return ev

    def is_pressed(self, name):
        return str(name).lower() in self._down

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _missing("keyboard", name)


# ---- install the stand-ins, then load GlassMacro -------------------------------------
def install():
    global B
    B = SimBackend() if (SIM or not IS_MAC) else MacBackend()
    ctypes.windll = FakeWindll()
    ctypes.WinDLL = lambda name, *a, **k: FakeDLL(name)
    ctypes.oledll = ctypes.windll
    if not hasattr(ctypes, "WINFUNCTYPE") or SIM:
        ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
    if not hasattr(ctypes, "get_last_error") or SIM:
        ctypes.get_last_error = lambda: 0
        ctypes.set_last_error = lambda v: 0
    if os.environ.get("GLASSMAC_FAKE_WINTYPES") == "1":
        sys.modules["ctypes.wintypes"] = ctypes.wintypes = _fake_wintypes()
    else:
        try:
            importlib.import_module("ctypes.wintypes")
        except Exception as exc:
            mlog(f"ctypes.wintypes didn't import ({exc!r}): using a stand-in")
            sys.modules["ctypes.wintypes"] = ctypes.wintypes = _fake_wintypes()
    sys.modules["keyboard"] = sys.modules["fkeys"] = FakeKeyboard()
    if not hasattr(os, "startfile") or SIM:
        os.startfile = _startfile
    from PIL import ImageGrab
    ImageGrab.grab = _grab


MAC_SETTINGS = {"ms-settings:display": "x-apple.systempreferences:com.apple.preference.displays"}


def _startfile(path, *a, **k):
    path = str(path)
    if path.startswith("http"):
        path = path.replace("Ctrl%2BV", "Cmd%2BV")
    if path.startswith("ms-settings:"):                  # Windows Settings -> System Settings
        path = MAC_SETTINGS.get(path, "x-apple.systempreferences:")
    mlog(f"open: {path}")
    if SIM:
        return
    subprocess.Popen(["open", path])


_shots = {"n": 0, "secs": 0.0}


def _grab(bbox=None, *a, **k):
    t = time.monotonic()
    pic = B.grab_pixels()
    _shots["secs"] += time.monotonic() - t
    _shots["n"] += 1
    x0, y0, w, h = view()
    if (x0, y0, w, h) != (0, 0) + pic.size:
        pic = pic.crop((x0, y0, x0 + w, y0 + h))
    if _shots["n"] == 1:
        mlog(f"first screenshot: {pic.size[0]}x{pic.size[1]} px, bbox={bbox}, "
             f"{_shots['secs']:.2f}s")
    return pic.crop(tuple(int(v) for v in bbox)) if bbox else pic


class VisionEngine:
    def __init__(self, tag):
        self.tag = tag
        self.recognizer_language = types.SimpleNamespace(language_tag=tag)


MAC_WORDS = [               # what the app says on Windows -> what fits a Mac
    (r"Windows is at (\d+)%, too much for this screen\. Lower it in Settings › System › Display › Scale",
     r"Everything on this screen is too big for Rivals. Pick More Space in System Settings › Displays"),
    (r"Lower Windows scaling", "Pick More Space"),
    (r"Too much Windows scaling", "Everything is too big for this screen"),
    (r"lower it in Windows display settings", "pick More Space in System Settings › Displays"),
    (r"Windows scaling is (\d+)%", r"Display scaling is \1%"),
    (r"Windows scaling", "display scaling"),
    (r"Waiting for Windows", "Waiting for macOS"),
    (r"F11 is Roblox's fullscreen key - the macro presses it", "F11 is Show Desktop on a Mac"),
    (r"pressing F11 for fullscreen", "making it full screen"),
    (r"(?i)pressed F11", "made it full screen"),
    (r"([Pp])ress F11 in Roblox( yourself)?", r"\1ress the green button on Roblox's window\2"),
    (r"F11 again", "full screen again"),
    (r"Ctrl\+V", "Cmd+V"),
    (r"Update checks are off\.|Checks at start-up and every 12 hours\.|Couldn't reach GitHub · it'll try again later\."
     r"|Turn on Check for updates first\.", "Beta: new Mac versions get posted in the Discord."),
    (r"\b(this|your) PC\b", r"\1 Mac"),
    (r"\bPC name\b", "Mac's name"),
]


def mac_text(text):
    if not isinstance(text, str) or len(text) < 6:
        return text
    for a, b in MAC_WORDS:
        text = re.sub(a, b, text)
    return text


def mac_words(gm):
    """Every label and button says the Mac thing. The log keeps its own words:
    the app reads them back, and bug reports stay the same everywhere."""
    for cls in (gm.ctk.CTkLabel, gm.ctk.CTkButton, gm.ctk.CTkCheckBox, gm.ctk.CTkSwitch):
        if getattr(cls, "_glassmac", False):
            continue
        real_init, real_cfg = cls.__init__, cls.configure

        def init(self, *a, _real=real_init, **kw):
            if "text" in kw:
                kw["text"] = mac_text(kw["text"])
            return _real(self, *a, **kw)

        def configure(self, require_redraw=False, _real=real_cfg, **kw):
            if "text" in kw:
                kw["text"] = mac_text(kw["text"])
            return _real(self, require_redraw=require_redraw, **kw)
        cls.__init__, cls.configure, cls._glassmac = init, configure, True
    import tkinter
    real_text = tkinter.Canvas.create_text

    def create_text(self, *a, **kw):
        if "text" in kw:
            kw["text"] = mac_text(kw["text"])
        return real_text(self, *a, **kw)
    if not getattr(tkinter.Canvas, "_glassmac", False):
        tkinter.Canvas.create_text, tkinter.Canvas._glassmac = create_text, True


MONO = {"Consolas": "Menlo", "Cascadia Mono": "Menlo", "Cascadia Code": "Menlo",
        "Lucida Console": "Menlo", "Courier New": "Menlo"}
LOADED = set()          # GlassMacro fonts this run loaded (mac/fonts)


def font_dir():
    for d in (os.path.join(HERE, "fonts"), os.path.join(getattr(sys, "_MEIPASS", HERE), "fonts")):
        if os.path.isdir(d):
            return d
    return None


def register_fonts():
    """Load mac/fonts for this app only: Windows-look twins of Segoe UI,
    Consolas and the Windows 11 icons (Selawik, Inconsolata, Fluent Icons)."""
    d = font_dir()
    if not d:
        mlog("fonts: mac/fonts not found, using the Mac's own")
        return
    names = {"GlassMacroText-Regular.ttf": "GlassMacro Text",
             "GlassMacroTextSemibold-Regular.ttf": "GlassMacro Text Semibold",
             "GlassMacroMono-Regular.ttf": "GlassMacro Mono",
             "GlassMacroIcons-Regular.ttf": "GlassMacro Icons"}
    files = sorted(f for f in os.listdir(d) if f.endswith(".ttf"))
    if SIM or not IS_MAC:
        mlog(f"fonts: {len(files)} in {d} (only loaded on a Mac)")
        return
    try:
        import CoreText
        from Foundation import NSURL
    except Exception:
        mlog_exc("fonts: CoreText")
        return
    for f in files:
        url = NSURL.fileURLWithPath_(os.path.join(d, f))
        try:
            ok, err = CoreText.CTFontManagerRegisterFontsForURL(url, CoreText.kCTFontManagerScopeProcess, None)
        except Exception:
            mlog_exc(f"fonts: {f}")
            continue
        if ok or "already" in str(err).lower() or "105" in str(err):
            if f in names:
                LOADED.add(names[f])
        else:
            mlog(f"fonts: could not load {f}: {err}")
    mlog(f"fonts: loaded {sorted(LOADED)}")
    if "GlassMacro Mono" in LOADED:
        for k in MONO:
            MONO[k] = "GlassMacro Mono"


def mac_fonts():
    """Windows-only font names -> the Mac ones (the log page is Consolas on Windows)."""
    import tkinter.font as tkf
    if getattr(tkf.Font, "_glassmac", False):
        return

    def fix(kw):
        fam = kw.get("family")
        if fam in MONO:
            kw["family"] = MONO[fam]
        return kw
    real_init, real_cfg = tkf.Font.__init__, tkf.Font.configure

    def init(self, *a, **kw):
        return real_init(self, *a, **fix(kw))

    def configure(self, **kw):
        return real_cfg(self, **fix(kw))
    tkf.Font.__init__, tkf.Font.configure, tkf.Font.config = init, configure, configure
    tkf.Font._glassmac = True


def glass_fonts(app, fams):
    """Use the Windows-look twins when they loaded: same text, same icons."""
    if "GlassMacro Text" not in fams:
        return False
    if app._fam.startswith("Segoe"):
        app._fam = "GlassMacro Text"
    if app._fam_semi.startswith("Segoe"):
        app._fam_semi = ("GlassMacro Text Semibold" if "GlassMacro Text Semibold" in fams
                         else "GlassMacro Text")
    if app._fam_sym.startswith("Segoe"):
        app._fam_sym = "GlassMacro Text"
    if app._fam_icon is None and "GlassMacro Icons" in fams:
        app._fam_icon = "GlassMacro Icons"
    mlog(f"font: GlassMacro Text, icons: {app._fam_icon}", once="font")
    return True


def play_sound():
    """The Mac's own "Glass" sound where Windows plays its Foreground sound."""
    mlog("sound: Glass", once="sound")
    if SIM:
        return
    try:
        subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        mlog_exc("sound")


APPLE_EMOJI = "/System/Library/Fonts/Apple Color Emoji.ttc"


def mac_emoji(ch, size):
    """A colour emoji from Apple Color Emoji (a picture font: drawn at 160, then sized)."""
    if not os.path.exists(APPLE_EMOJI):
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
        font = ImageFont.truetype(APPLE_EMOJI, 160)
        img = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((40, 40), ch, font=font, embedded_color=True)
        box = img.getbbox()
        if not box:
            return None
        pic = img.crop(box)
        k = size / 160.0
        return pic.resize((max(1, round(pic.width * k)), max(1, round(pic.height * k))), Image.LANCZOS)
    except Exception:
        mlog_exc("emoji")
        return None


def set_icon(self, gm):
    """The gem in the Dock (Python's rocket otherwise, when run from Terminal)."""
    try:
        from PIL import Image, ImageTk
        img = Image.open(gm.resource("glassmacro.ico"))
        img.size = max(img.info.get("sizes") or [img.size])
        self._mac_icon = ImageTk.PhotoImage(img.convert("RGBA"), master=self)
        self.iconphoto(True, self._mac_icon)
    except Exception:
        mlog_exc("dock icon")


def same_language(tag, mine):
    """Is Apple Vision's "zh-Hans" the Mac's "zh-Hans-US"? (Simplified and
    traditional Chinese are two different readers.)"""
    a, b = tag.lower().split("-"), mine.lower().split("-")
    script = lambda p: next((x for x in p if x in ("hans", "hant")),
                            "hant" if {"tw", "hk", "mo"} & set(p) else "hans")
    return a[0] == b[0] and (a[0] != "zh" or script(a) == script(b))


def patch(gm):
    if SIM:            # a Mac's window size: macOS does Retina itself, so the UI library uses 1x
        gm.ctk.ScalingTracker.get_window_dpi_scaling = classmethod(lambda cls, window: 1)
    """Mac versions of the few GlassMacro functions that can't run through the fake DLLs."""
    eng_main = VisionEngine("en-US")
    gm.ocr_engine = lambda: eng_main

    # Mac wording: the screen check and bug reports talk about the Mac, not Windows
    _detect = gm.detect_preset

    def detect_preset(*a, **k):
        return [(key, ok, "Display scaling" if title == "Windows scaling" else title, note)
                for key, ok, title, note in _detect(*a, **k)]
    gm.detect_preset = detect_preset
    gm.GlassMacro.DETECT_IDLE = gm.GlassMacro.DETECT_IDLE.replace("Windows scaling", "display scaling")
    gm.windows_name = lambda: f"macOS {platform.mac_ver()[0] or '?'} ({platform.machine()})"

    def more():
        if "more" not in gm._AUTO:
            try:
                # Windows lists the readers that came with your languages. Apple
                # Vision lists all 30+, and every extra one is a whole read more:
                # the check after a pick took 8 s and missed the next picker.
                langs, mine = B.vision_languages(), B.my_languages()
                gm._AUTO["more"] = [(t, VisionEngine(t)) for t in langs
                                    if t.split("-")[0].lower() in gm.SCRIPT_LANGS
                                    and any(same_language(t, m) for m in mine)]
                mlog(f"this Mac's languages: {', '.join(mine)}; extra readers: "
                     f"{', '.join(t for t, _e in gm._AUTO['more']) or 'none'}; Apple Vision has {len(langs)}",
                     once="langs")
            except Exception:
                mlog_exc("Vision languages")
                gm._AUTO["more"] = []
        return gm._AUTO["more"]
    gm.ocr_engines_more = more

    # reading takes longer here than on Windows, so a picker can open in the
    # middle of a look. The saved setup gets a second try before the AI reads
    # the whole screen again (4 to 7 s).
    _peek = gm.GlassMacro._ai_peek

    def _ai_peek(self, log):
        if gm.find_random(self.cal, self.tile, self.threshold())[1] is not None:
            return True
        return _peek(self, log)
    gm.GlassMacro._ai_peek = _ai_peek

    # it looks, jumps, then shoots. When the picker opened in between, the shot
    # landed on Random (2 of 5 rounds on GitHub's Mac). So: one more look at the
    # spot where Random was last seen, right before every shot.
    _find, _shoot, seen = gm.find_random, gm.click_here, {}

    def find_random(cal, tile, threshold, shot=None):
        score, pos = _find(cal, tile, threshold, shot)
        if pos is not None:
            seen.update(cal=cal, tile=tile, threshold=threshold, pos=pos)
        return score, pos
    gm.find_random = find_random

    def picker_open():
        if not seen:
            return False
        try:
            th, tw = seen["tile"].shape[:2]
            ax, ay = seen["cal"]["anchor_offset"]
            x, y = int(seen["pos"][0] - ax), int(seen["pos"][1] - ay)
            part = None
            if hasattr(B, "grab_part") and not seen.get("slow"):             # only that spot: the picker has less time to open
                try:
                    t = time.time()
                    part = B.grab_part(max(0, x - 20), max(0, y - 20), tw + 40, th + 40)[0]
                    mlog(f"the look before a shot takes {(time.time() - t) * 1000:.0f} ms", once="partlook")
                except Exception:
                    seen["slow"] = True             # said once, then the whole screen like before
                    mlog_exc("a quick look at one spot")
            if part is None:
                part = gm.grab_gray()[max(0, y - 40):y + th + 40, max(0, x - 40):x + tw + 40]
            if part.shape[0] < th or part.shape[1] < tw:
                return False
            return _find(seen["cal"], seen["tile"], seen["threshold"], part)[1] is not None
        except Exception:
            mlog_exc("the look before a shot")
            return False

    def click_here():
        if picker_open():
            mlog("the picker just opened - no shot")
        else:
            _shoot()
    gm.click_here = click_here

    stats = {"n": 0, "secs": 0.0}

    def ocr_words(gray, eng=None):
        if gray is None or not getattr(gray, "size", 0):
            return []
        t = time.time()
        try:
            out = B.read_words(gray, (eng or eng_main).tag)
        except Exception:
            mlog_exc("Apple Vision")
            return []
        stats["n"] += 1
        stats["secs"] += time.time() - t
        if stats["n"] <= 15 or stats["n"] % 50 == 0:
            mlog(f"AI read #{stats['n']} ({(eng or eng_main).tag}, {gray.shape[1]}x{gray.shape[0]}, "
                 f"{time.time() - t:.2f}s): {' '.join(w[0] for w in out)[:200]}")
        return out
    gm.ocr_words = ocr_words

    def claim_single_instance():
        return True
    gm.claim_single_instance = claim_single_instance

    def roblox_running():
        if SIM:
            return True
        r = subprocess.run(["pgrep", "-if", "RobloxPlayer"], capture_output=True, text=True)
        return bool(r.stdout.strip())
    gm.roblox_running = roblox_running

    def relaunch_roblox(place_id, log=None):
        log = log or (lambda m: None)
        log("closing Roblox")
        mlog("closing Roblox to rejoin (pkill RobloxPlayer)")
        if not SIM:
            subprocess.run(["pkill", "-if", "RobloxPlayer"], capture_output=True)
        time.sleep(4.0)
        return gm.launch_roblox(place_id, log)
    gm.relaunch_roblox = relaunch_roblox

    awake = {"p": None}

    def keep_awake(on):
        try:
            if on and awake["p"] is None and not SIM:
                awake["p"] = subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())])
                mlog("keeping the Mac awake while it runs (caffeinate)")
            elif not on and awake["p"] is not None:
                awake["p"].terminate()
                awake["p"] = None
        except Exception:
            mlog_exc("caffeinate")
        return True
    gm.keep_awake = keep_awake
    gm.play_foreground_sound = lambda *a, **k: None

    def dialog(text, buttons):
        """A Mac pop-up from any thread; the button pressed, or None."""
        text = mac_text(text)
        mlog(f"pop-up: {text[:300]!r} {buttons}")
        if SIM:
            return buttons[-1]
        script = ('display dialog ' + json.dumps(text[:1800]) + ' with title "GlassMacro" '
                  'buttons {' + ", ".join(json.dumps(b) for b in buttons) + '} '
                  'default button ' + json.dumps(buttons[-1]))
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        out = r.stdout.strip()
        return out.split(":", 1)[1] if out.startswith("button returned:") else None

    def warning_show(self, title, headline, details, settings_button=True, yes_no=False):
        self.open, self.last = True, time.time()
        try:
            got = dialog(f"{headline}\n\n{details}", ["No", "Yes"] if yes_no else ["OK"])
            if yes_no:
                return "yes" if got == "Yes" else "no"
            return "ok" if got else None
        finally:
            self.open = False
    gm.WarningPopup.show = warning_show

    def gem_box(text, notes="", page=None, yes_no=True, on_shown=None):
        body = text + (f"\n\nWhat's new:\n{notes}" if notes else "")
        got = dialog(body, ["No", "Yes"] if yes_no else ["OK"])
        if yes_no:
            return "yes" if got == "Yes" else "no"
        return "ok" if got else None
    gm._gem_box = gem_box
    gm._task_dialog_function = lambda: None

    # no updates on a Mac: the update is the Windows exe
    gm.release_info = lambda *a, **k: None
    gm.GlassMacro._check_updates_once = lambda self: False
    gm.GlassMacro._set_icon = lambda self: set_icon(self, gm)
    gm.play_foreground_sound = play_sound
    real_emoji = gm.emoji_image
    gm.emoji_image = lambda ch, size: mac_emoji(ch, size) or real_emoji(ch, size)
    register_fonts()
    mac_fonts()
    mac_words(gm)

    me = os.path.abspath(__file__)
    gm.restart_command = lambda pid: ([sys.executable, "--after", str(pid)] if FROZEN
                                      else [sys.executable, me, "--after", str(pid)])
    real_restart = gm.restart_self

    def restart_self(pid, popen=None):
        def mac_popen(cmd, **kw):
            kw.pop("creationflags", None)
            return subprocess.Popen(cmd, **kw)
        return real_restart(pid, popen=popen or mac_popen)
    gm.restart_self = restart_self

    real_fonts = gm.GlassMacro._init_fonts

    def init_fonts(self):
        real_fonts(self)
        try:
            fams = set(gm.tkfont.families(self))
        except Exception:
            fams = set()
        if glass_fonts(self, fams):
            return
        for fam in ("SF Pro Text", "Helvetica Neue", "Helvetica"):
            if fam in fams:
                if self._fam == "Segoe UI":
                    self._fam = fam
                if self._fam_semi in ("Segoe UI", "Segoe UI Semibold"):
                    self._fam_semi = fam
                if self._fam_sym == "Segoe UI":
                    self._fam_sym = fam
                mlog(f"font: {fam}", once="font")
                break
    gm.GlassMacro._init_fonts = init_fonts

    def report(self, exc, val, tb):
        mlog("ERROR in the window:\n" + "".join(traceback.format_exception(exc, val, tb)).rstrip())
    gm.GlassMacro.report_callback_exception = report


# ---- the test: a check at the start, pictures while it runs, a zip at the end ---------
def self_check(gm):
    mlog(f"GlassMacro {gm.APP_VER} {MAC_TEST_VER} on {platform.platform()} "
         f"({platform.machine()}), Python {platform.python_version()}")
    try:
        mlog(f"main display: {B.points()} points, x{B.scale():g} = {B.pixels()} px; "
             f"GlassMacro sees screen_size={gm.screen_size()}, scaling={gm.display_scaling()}%, "
             f"layout {gm.layout_tag()}, supported={gm.screen_supported(*gm.screen_size())}")
        perms = B.permissions()
        mlog(f"permissions: {perms}")
        if hasattr(B, "control_details"):
            mlog(f"control: {B.control_details()}")
        missing = [k for k, v in perms.items() if v is False]
        if QUIET and IS_MAC:
            mlog(f"a new copy gets this answer: {allowed_now()}")
        if not QUIET and missing and "--no-ask" not in sys.argv:
            clear_old_switches(missing)
            B.ask_permissions()
            who = "GlassMacro" if FROZEN else "Terminal"
            mlog(f"ASKED for permissions ({', '.join(missing)}). Allow {who} in System Settings > "
                 f"Privacy & Security > Screen Recording, {control_page()} and Input Monitoring.")
            if permission_guide(missing, who):
                return "again"
        h = gm.roblox_hwnd()
        mlog(f"Roblox window: {h or 'not found'}; in front: {gm.focused()}; "
             f"full screen: {gm.roblox_fullscreen(h) if h else None}; running: {gm.roblox_running()}")
        mlog(f"cursor at {gm.cursor_pos()} (1080-tall picture); idle {gm.user_idle_seconds():.1f}s")
        shot = gm.grab_bgr()
        mlog(f"grab_bgr: {shot.shape[1]}x{shot.shape[0]}, average brightness {float(shot.mean()):.0f} "
             "(near 0 = black = Screen Recording is blocked)")
        save_shot(shot[:, :, ::-1], "start")
        if hasattr(B, "grab_part"):
            try:
                part, px, py = B.grab_part(600, 440, 160, 160)
                whole = gm.grab_gray()[py:py + part.shape[0], px:px + part.shape[1]]
                off = abs(part.astype(int) - whole.astype(int)).mean() if part.shape == whole.shape else "wrong size"
                mlog(f"a quick look at one spot: {part.shape[1]}x{part.shape[0]} at ({px}, {py}), "
                     f"difference to the whole picture {off} (should be under 5)")
            except Exception:
                mlog_exc("the quick look")
        t = time.time()
        import numpy as np
        from PIL import Image, ImageDraw
        pic = Image.new("L", (520, 90), 255)
        ImageDraw.Draw(pic).text((12, 30), "Random  Launcher  1234", fill=0)
        pic = pic.resize((1560, 270))
        words = gm.ocr_words(np.array(pic))
        mlog(f"AI test read ({time.time() - t:.2f}s): {[w[0] for w in words]} "
             "(should say Random Launcher 1234)")
        if getattr(B, "read_way", "") == "accurate" and "Launcher" not in [w[0] for w in words]:
            B.read_way = "fast"
            words = gm.ocr_words(np.array(pic))
            mlog(f"AI test read, fast: {[w[0] for w in words]}")
            if "Launcher" not in [w[0] for w in words]:
                B.read_way = "accurate"
        mlog(f"AI: Apple's {getattr(B, 'read_way', 'pretend')} reader"
             + (f", the accurate one failed {B.read_fails}x" if getattr(B, "read_fails", 0) else ""))
        words = gm.ocr_words(gm.grab_gray())
        mlog(f"AI read of the screen: {len(words)} words: {' '.join(w[0] for w in words)[:300]}")
    except Exception:
        mlog_exc("the start check")
    try:
        if not QUIET or PLAY:
            input_check(gm)
    except Exception:
        mlog_exc("the input check")


def stay_awake_ourselves():
    """No App Nap: GlassMacro's window is hidden behind full-screen Roblox the
    whole time, and macOS slows hidden apps down."""
    if SIM or not IS_MAC:
        return
    try:
        from Foundation import NSProcessInfo
        user_started, latency_critical = 0x00FFFFFF, 0xFF00000000
        no_nap = user_started & ~(1 << 20)              # the Mac itself may still sleep (caffeinate's job)
        stay_awake_ourselves.token = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            no_nap | latency_critical, "GlassMacro is playing")
        t = time.perf_counter()
        for _ in range(20):
            time.sleep(0.010)
        mlog(f"App Nap off; a 10 ms wait takes {(time.perf_counter() - t) * 50:.0f} ms")
    except Exception:
        mlog_exc("App Nap")


def input_blocked():
    """Neither the mouse nor one key arrived: say what to check, instead of
    failing pick after pick."""
    mlog("INPUT BLOCKED: macOS lets nothing through to Roblox")
    if QUIET:
        return
    ask("macOS doesn't let GlassMacro move the mouse or press keys in Roblox, so it can't play.\n\n"
        f"Open System Settings > Privacy & Security > {control_page()} and click GlassMacro. "
        + ("Roblox has to be in its list, set to At Any Time." if new_control_page()
           else "Its switch has to be on.")
        + "\n\nThen quit GlassMacro and open it again. If it says this again, send the zip on your Desktop.",
        ["OK"])


def mouse_blocked():
    """Tries the mouse for real, over Roblox: True when it doesn't follow."""
    x, y, w, h = B.roblox_windows()[0][2]
    s = B.scale()
    for dx in (0, 60):                       # two spots: it could already be on the first one
        want = x + w / 2 + dx, y + h / 2
        B.move_abs_pixels(want[0] * s, want[1] * s)
        time.sleep(0.3)
        got = B.cursor_points()
        if abs(got[0] - want[0]) > 4 or abs(got[1] - want[1]) > 4:
            mlog(f"the mouse stays at {got}, not {want}: Roblox holds it (in a match), or macOS blocks it")
            return True
    mlog("the mouse moves")
    return False


def input_check(gm):
    """Does Roblox react to this Mac's keys and mouse? Each step: a picture of
    the middle of the screen before and after; a change well above the
    standing-still noise = Roblox reacted. About 15 seconds."""
    import numpy as np
    if not gm.roblox_hwnd():
        mlog("INPUT CHECK skipped: Roblox isn't open (open Rivals before starting to get it)")
        return
    if not gm.bring_roblox_front():
        mlog("INPUT CHECK skipped: couldn't bring Roblox to the front")
        return
    mlog("INPUT CHECK: pressing W, S, Space and turning the camera in Roblox (15 s)...")
    time.sleep(1.5)
    stuck, reacted = False, 0
    try:                       # the mouse over the game, not over the menu bar or another window
        stuck = mouse_blocked()
    except Exception:
        mlog_exc("moving the mouse over Roblox")

    def frame(tag):
        img = gm.grab_bgr()
        save_shot(img[:, :, ::-1], "check-" + tag)
        h, w = img.shape[:2]
        return img[h // 4:3 * h // 4, w // 4:3 * w // 4].mean(axis=2)[::4, ::4].astype(np.float32)

    def key(scan, secs):
        gm._key_event(0, scan, gm.KEYEVENTF_SCANCODE)
        time.sleep(secs)
        gm._key_event(0, scan, gm.KEYEVENTF_SCANCODE | gm.KEYEVENTF_KEYUP)

    def mouse(flags):
        gm._send(gm.INPUT(type=gm.INPUT_MOUSE, u=gm._UNION(mi=gm.MOUSEINPUT(
            dx=0, dy=0, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=None))))

    def turn(px, right_button=False):
        if right_button:
            mouse(0x0008)
        try:
            for _ in range(20):
                gm._move_rel(px // 20, 0)
                time.sleep(0.012)
        finally:
            if right_button:
                mouse(0x0010)

    steps = [("W (walk) 0.6 s", lambda: key(0x11, 0.6), lambda: key(0x1F, 0.6)),
             ("Space (jump)", lambda: key(0x39, 0.15), None),
             ("mouse move right", lambda: turn(400), lambda: turn(-400)),
             ("right-drag camera", lambda: turn(400, True), lambda: turn(-400, True))]
    a = frame("0")
    time.sleep(0.8)
    noise = float(np.abs(a - frame("still")).mean())
    mlog(f"INPUT CHECK: standing-still change {noise:.1f}")
    for name, do, undo in steps:
        if not gm.focused():
            mlog("INPUT CHECK stopped: Roblox isn't in front any more")
            return
        before = frame(name.split()[0].lower() + "-before")
        do()
        time.sleep(0.25 if name.startswith("Space") else 0.8)
        change = float(np.abs(before - frame(name.split()[0].lower() + "-after")).mean())
        said = "REACTED" if change > max(3 * noise, 2.0) else "no reaction"
        reacted += said == "REACTED"
        mlog(f"INPUT CHECK {name}: change {change:.1f} -> {said}")
        if undo:
            undo()
        time.sleep(0.6)
    mlog(f"INPUT CHECK done; cursor now {gm.cursor_pos()}")
    if stuck and not reacted:
        input_blocked()


def save_shot(rgb_array_or_img, tag):
    try:
        from PIL import Image
        img = rgb_array_or_img if isinstance(rgb_array_or_img, Image.Image) else \
            Image.fromarray(rgb_array_or_img)
        img = img.convert("RGB")
        img.thumbnail((1280, 1280))
        img.save(os.path.join(TEST_DIR, f"shot-{datetime.datetime.now():%H%M%S}-{tag}.jpg"),
                 quality=70)
        shots = sorted(glob.glob(os.path.join(TEST_DIR, "shot-*.jpg")))
        for old in shots[:-40]:
            os.remove(old)
    except Exception:
        mlog_exc("saving a screenshot")


def watcher(stop):
    """A screenshot every minute and a status line, while the test runs."""
    n = 0
    while not stop.wait(8 if PLAY else 60):
        n += 1
        try:
            avg = _shots["secs"] / max(1, _shots["n"])
            mlog(f"minute {n}: sent so far {_sent}; screenshots {_shots['n']} "
                 f"(avg {avg:.2f}s); Roblox in front: {B.front_pid() == B.roblox_pid()}")
            if B.front_pid() == B.roblox_pid():             # never a picture of anything else
                save_shot(B.grab_pixels(), f"min{n:02d}")
        except Exception:
            mlog_exc("the minute check")


def make_zip(gm=None):
    """Logs, settings (webhook hidden) and the screenshots -> a zip on the Desktop."""
    stamp = f"{datetime.datetime.now():%Y%m%d-%H%M}"
    desk = os.path.expanduser("~/Desktop")
    out = os.path.join(desk if os.path.isdir(desk) and IS_MAC and not SIM else TEST_DIR,
                       f"GlassMacro-Mac-test-{stamp}.zip")
    mlog(f"zipping the test for sending: {os.path.basename(out)}")
    home = os.path.expanduser("~")
    who = os.path.basename(home)

    def clean(text):
        text = re.sub(r"https://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/[^\"\s]+", "<webhook hidden>", text)
        text = text.replace(home, "~")
        return re.sub(r"(/Users/)" + re.escape(who) + r"\b", r"\1me", text) if who else text

    def add(z, path, name):
        if path.lower().endswith((".txt", ".json")):
            with open(path, encoding="utf-8", errors="replace") as fh:
                z.writestr(name, clean(fh.read()))
        else:
            z.write(path, name)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in glob.glob(os.path.join(TEST_DIR, "*")):
            if not path.endswith(".zip"):
                add(z, path, "mac-test/" + os.path.basename(path))
        for name in ("log.txt", "log.old.txt", "log.1.txt"):
            p = os.path.join(DATA, name)
            if os.path.exists(p):
                add(z, p, name)
        for p in glob.glob(os.path.join(DATA, "*.png")):
            z.write(p, os.path.basename(p))
        for p in glob.glob(os.path.join(DATA, "*.json")):
            try:
                add(z, p, os.path.basename(p))
            except Exception:
                pass
    return out


def page_tour(app, start=3.0, each=1.6):
    """Show every page and save a picture of the window. Seconds it takes."""
    keys = list(getattr(app, "_pages", {}))

    def snap(key):
        try:
            app.update_idletasks()
            s = B.scale()
            x, y = app.winfo_rootx() * s, app.winfo_rooty() * s
            w, h = app.winfo_width() * s, app.winfo_height() * s
            pic = B.grab_pixels().crop((int(x), int(y), int(x + w), int(y + h)))
            save_shot(pic, "page-" + key)
            mlog(f"page picture: {key}")
        except Exception:
            mlog_exc(f"picture of the {key} page")

    def show(i):
        if i >= len(keys):
            return
        try:
            app.lift()
            app._show_page(keys[i], remember=False)
        except Exception:
            mlog_exc(f"opening the {keys[i]} page")
        app.after(int(each * 1000) - 400, lambda: (snap(keys[i]), show(i + 1)))
    app.after(int(start * 1000), lambda: show(0))
    return start + each * len(keys)


PRIVACY = {"screen_recording": ("Screen Recording", "Privacy_ScreenCapture"),
           "accessibility": ("Accessibility", "Privacy_Accessibility"),
           "input_monitoring": ("Input Monitoring", "Privacy_ListenEvent")}


def mac_version():
    """(27, 3) on macOS 27.3.1; (0,) when it isn't a Mac."""
    try:
        return tuple(int(x) for x in platform.mac_ver()[0].split(".")[:2]) or (0,)
    except ValueError:
        return (0,)


def new_control_page():
    """macOS 27.3 moved apps like GlassMacro from Accessibility to a new page,
    where you also pick which apps it may control."""
    return mac_version() >= (27, 3)


def control_page():
    """What macOS calls the page where an app may press keys and click."""
    if new_control_page():
        return "System & App Protection Override"
    return "Device Control and Data Access" if mac_version() >= (27,) else "Accessibility"


def _dialog(text, buttons):
    return ["osascript", "-e", "display dialog " + json.dumps(text, ensure_ascii=False)
            + ' with title "GlassMacro" buttons {' + ", ".join(json.dumps(b) for b in buttons)
            + "} default button " + json.dumps(buttons[-1])]


def _pressed(out):
    return (out or "").strip().partition(":")[2].split(",")[0]


def ask(text, buttons):
    """A small Mac pop-up. The button pressed, or ""."""
    return _pressed(subprocess.run(_dialog(text, buttons), capture_output=True, text=True).stdout)


def _itself():
    return [sys.executable] + ([] if FROZEN else [os.path.abspath(__file__)])


def _corner(text, buttons):
    return _itself() + ["--say", json.dumps([text, buttons])]


def say(text, buttons):
    """--say: one permission step in a small window at the left edge. Apple's own
    pop-up always opens in the middle, on top of the switches it talks about."""
    import AppKit as A
    from Foundation import NSMakeRect, NSObject

    class GlassMacroStep(NSObject):
        def press_(self, sender):
            print("button returned:" + str(sender.title()), flush=True)
            os._exit(0)

    def alone():                                # GlassMacro is gone: so is this
        while os.getppid() != 1:
            time.sleep(1)
        os._exit(0)
    threading.Thread(target=alone, daemon=True).start()

    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)     # no second icon in the Dock
    pad, wide, hand = 18, 300, GlassMacroStep.alloc().init()
    views, y = [], pad
    x = pad + wide
    for title in reversed(buttons):
        b = A.NSButton.buttonWithTitle_target_action_(title, hand, "press:")
        b.sizeToFit()
        size = b.frame().size
        x -= size.width
        b.setFrame_(NSMakeRect(x, y, size.width, size.height))
        x -= 8
        views.append(b)
    views[0].setKeyEquivalent_("\r")            # the last one is the blue one
    y += size.height + 14
    head, _, rest = text.partition("\n\n")
    for words, font in ((rest, A.NSFont.systemFontOfSize_(12)), (head, A.NSFont.boldSystemFontOfSize_(13))):
        if words:
            t = A.NSTextField.wrappingLabelWithString_(words)
            t.setFont_(font)
            t.setSelectable_(False)
            high = math.ceil(t.cell().cellSizeForBounds_(NSMakeRect(0, 0, wide, 10000)).height)
            t.setFrame_(NSMakeRect(pad, y, wide, high))
            y += high + 10
            views.append(t)
    win = A.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, wide + 2 * pad, y + 4),
        A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskNonactivatingPanel, A.NSBackingStoreBuffered, False)
    win.setTitle_("GlassMacro")
    win.setLevel_(A.NSFloatingWindowLevel)
    win.setHidesOnDeactivate_(False)
    win.setCollectionBehavior_(A.NSWindowCollectionBehaviorCanJoinAllSpaces
                               | A.NSWindowCollectionBehaviorFullScreenAuxiliary)
    for v in views:
        win.contentView().addSubview_(v)
    room = A.NSScreen.screens()[0].visibleFrame()
    win.setFrameTopLeftPoint_((room.origin.x + 14, room.origin.y + room.size.height - 60))
    win.orderFrontRegardless()
    app.run()


def ask_until(text, buttons, done, every=1.5):
    """A pop-up that closes by itself as soon as done() says yes: "on". Else the
    button pressed, or ""."""
    for kind in (_corner, _dialog):             # the small window, or Apple's own if that one fails
        pop = subprocess.Popen(kind(text, buttons), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        while pop.poll() is None:
            if done():
                pop.terminate()
                pop.wait()
                return "on"
            time.sleep(every)
        said, wrong = pop.communicate()
        if _pressed(said) or kind is _dialog:
            return _pressed(said)
        mlog(f"the small window didn't work, using Apple's pop-up: {wrong.strip()[-300:]}")


def allowed_now():
    """What macOS allows right now. An app that's already open keeps getting the
    old answer for Screen Recording and Input Monitoring, so a new copy of this
    one asks (--allowed: it prints the answer and closes). None: no answer."""
    try:
        out = subprocess.run(_itself() + ["--allowed"], capture_output=True, text=True, timeout=25).stdout
        return json.loads(out.strip().splitlines()[-1])
    except Exception:
        mlog_exc("asking macOS again")
        return None


BUNDLE = "io.github.ariliux.glassmacro"
TCC = {"screen_recording": "ScreenCapture", "accessibility": "Accessibility", "input_monitoring": "ListenEvent"}


def clear_old_switches(missing):
    """After an update macOS still shows GlassMacro's switches as on, but they
    belong to the version before: on and blocked at the same time. Once per
    version, take out our own old entries, so what the page shows is true."""
    if not FROZEN or not IS_MAC:
        return                                  # from Terminal they're Terminal's switches: never touch those
    mark = os.path.join(DATA, "mac-switches.json")
    try:
        with open(mark, encoding="utf-8") as fh:
            if json.load(fh).get("cleared_for") == MAC_TEST_VER:
                return
    except Exception:
        pass
    try:
        from Foundation import NSBundle
        if str(NSBundle.mainBundle().bundleIdentifier() or "") != BUNDLE:
            return
        for key in missing:
            if key in TCC:
                got = subprocess.run(["/usr/bin/tccutil", "reset", TCC[key], BUNDLE],
                                     capture_output=True, text=True, timeout=15)
                mlog(f"old switch taken out ({key}): {(got.stdout + got.stderr).strip()[:160] or got.returncode}")
        with open(mark, "w", encoding="utf-8") as fh:
            json.dump({"cleared_for": MAC_TEST_VER}, fh)
    except Exception:
        mlog_exc("taking out the old switches")


def open_again(*extra):
    app = sys.executable.split("/Contents/")[0]
    subprocess.Popen(["/bin/sh", "-c", 'sleep 1.5; open -n "$0" --args "$@"', app, *extra], start_new_session=True)


def permission_guide(missing, who):
    """The switches to turn on, one at a time. Each step looks by itself if the
    switch is really on and goes to the next one, and after the last one
    GlassMacro opens again. True: it's opening again, so this one has to close."""
    todo = [k for k in missing if k in PRIVACY]
    turned_on = 0
    for i, key in enumerate(todo):
        name, pane = PRIVACY[key]
        if key == "accessibility":
            name = control_page()
        how = (f"turn on {who} under {name}.\n\n"
               f"Not in the list? Press + and pick {who}. If macOS asks to quit it, choose Later.")
        still = (f"click {who} under {name}, press -, then press + and pick {who} again. "
                 "If macOS asks to quit it, choose Later.")
        if key == "accessibility" and new_control_page():
            how = (f"let {who} control Roblox.\n\n"
                   f"1. In Privacy & Security, open {name} and pick {who}. Not in the list? Press + and pick it.\n"
                   "2. Click Choose Apps and pick Roblox.\n"
                   "3. In the menu next to Roblox, choose At Any Time.\n\n"
                   f"Don't click Override System Protections: {who} only needs Roblox. "
                   "If macOS asks to quit it, choose Later.")
            still = (f"open {name}, click {who} and check that Roblox is in its list and set to At Any Time. "
                     "If it is, take Roblox out of the list and add it again.")

        def on():
            return (allowed_now() or {}).get(key) is True
        text, buttons, asked = f"Step {i + 1} of {len(todo)}: {how}", ["Not now", "It's on"], 0
        while True:
            subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?" + pane])
            got = ask_until(text + "\n\nThis closes by itself when it's on.", buttons, on)
            good = got == "on" or got == "It's on" and on()
            mlog(f"permission step {i + 1}/{len(todo)} ({name}): {got or 'closed'}, {'on' if good else 'still off'}")
            if good:
                turned_on += 1
                break
            if got == "Go on anyway":
                break
            if got != "It's on":                  # Not now, or the pop-up was closed
                if turned_on and FROZEN:          # what is on now only counts after opening again
                    open_again("--no-ask")
                    return True
                return False
            asked += 1
            text = f"Step {i + 1} of {len(todo)}: macOS says it's still off.\n\nDoes the switch look on? Then {still}"
            if asked > 1:
                buttons = ["Not now", "Go on anyway", "It's on"]
    if not todo:
        return False
    if FROZEN:
        open_again(*([] if turned_on == len(todo) else ["--no-ask"]))
    else:
        ask("Now quit Terminal (Cmd + Q), open it again and start GlassMacro the same way.", ["OK"])
    return True


def mac_name():
    """Run from Terminal, the menu bar would say "Python": make it say GlassMacro."""
    if not IS_MAC or FROZEN or SIM:
        return
    try:
        from Foundation import NSBundle
        b = NSBundle.mainBundle()
        info = b.localizedInfoDictionary() or b.infoDictionary()
        if info is not None:
            info["CFBundleName"] = "GlassMacro"
    except Exception:
        mlog_exc("menu bar name")


def mac_window(app):
    """Feel like a Mac app: dark title bar, Cmd+Q closes the safe way (stops,
    saves, lets go of keys), Cmd+, opens Settings, a Dock click brings it back."""
    def quit_():
        release_all("Cmd+Q")
        try:
            app._close()
        except Exception:
            mlog_exc("closing on Cmd+Q")
            app.destroy()

    def settings():
        try:
            app.deiconify(); app.lift(); app._show_page("settings")
        except Exception:
            mlog_exc("Cmd+,")

    def reopen(*_):
        try:
            app.deiconify(); app.lift()
        except Exception:
            pass
    for cmd, fn in (("::tk::mac::Quit", quit_), ("::tk::mac::ShowPreferences", settings),
                    ("::tk::mac::ReopenApplication", reopen)):
        try:
            app.createcommand(cmd, fn)
        except Exception:
            mlog_exc(cmd)
    if IS_MAC and not SIM:
        try:
            import AppKit
            AppKit.NSApplication.sharedApplication().setAppearance_(
                AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        except Exception:
            mlog_exc("dark title bar")


def main():
    if "--allowed" in sys.argv:             # only asked what macOS allows right now (allowed_now)
        print(json.dumps(MacBackend().permissions() if IS_MAC else {}), flush=True)
        return
    if "--say" in sys.argv:                 # one permission step, in its own small window (ask_until)
        say(*json.loads(sys.argv[sys.argv.index("--say") + 1]))
        return
    install()
    mac_name()
    atexit.register(release_all, "exit")
    sys.path.insert(0, HERE)
    gm_dir = HERE if os.path.exists(os.path.join(HERE, "glassmacro.py")) else os.path.dirname(HERE)
    sys.path.insert(0, gm_dir)
    if not FROZEN:
        os.chdir(gm_dir)
    mlog(f"---- GlassMacro Mac test start ({MAC_TEST_VER}) ----")
    stay_awake_ourselves()
    try:
        import glassmacro as gm
    except Exception:
        mlog_exc("loading GlassMacro")
        return finish(None)
    patch(gm)
    if self_check(gm) == "again":
        mlog("closing: GlassMacro opens again with its permissions")
        return
    if os.environ.get("GLASSMAC_CHECK_ONLY") == "1":
        return finish(gm)
    stop = threading.Event()
    threading.Thread(target=watcher, args=(stop,), daemon=True).start()
    try:
        if len(sys.argv) >= 3 and sys.argv[1] == "--after":
            time.sleep(2.0)
        gm.rotate_log()
        app = gm.GlassMacro()
        mac_window(app)
        if SIM:                                   # the pretend run never shows a window
            app.withdraw()
            app.attributes("-alpha", 0.0)
        close = CLOSE_AFTER or float(os.environ.get("GLASSMAC_SIM_CLOSE") or 0)
        if PLAY:                                      # GitHub's Mac: a run in the pretend Rivals
            app.after(4000, app.toggle_run)
            app.after(int(4000 + PLAY * 1000), app.toggle_run)
            close = PLAY + 9
        elif CLOSE_AFTER and not SIM:                 # GitHub's Mac: a picture of every page
            close = max(close, page_tour(app) + 2)
        if close:
            app.after(int(close * 1000), app.destroy)
        B.loop_running = True
        app.mainloop()
    except Exception:
        mlog_exc("running GlassMacro")
    stop.set()
    release_all("window closed")
    return finish(gm)


def finish(gm):
    mlog(f"---- test end; sent {_sent} ----")
    try:
        z = make_zip(gm)
        if IS_MAC and not QUIET:
            subprocess.run(["open", "-R", z])
            subprocess.run(["osascript", "-e",
                            'display dialog "Thanks for testing! Send the zip on your Desktop '
                            '(GlassMacro-Mac-test-...zip) back on Discord." with title "GlassMacro" '
                            'buttons {"OK"} default button "OK"'], capture_output=True)
        print(f"\nSend this file back:\n  {z}\n", flush=True)
    except Exception:
        mlog_exc("making the zip")


if __name__ == "__main__":
    main()
