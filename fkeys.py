"""GlassMacro's hotkeys.

It asks Windows about the keys GlassMacro uses, and only those: the F keys
picked for Start, Stop and setup, and Esc while a setup is waiting. Until
1.3.2 this was the 'keyboard' library, which sees every key pressed on the PC
to find those few. No other key is ever looked at here.

A key still reaches Roblox too, and one press counts once however long it is
held.
"""
import ctypes
import threading
import time
from collections import namedtuple

POLL = 0.012                      # seconds between looks; a quick tap is ~50 ms
READ_WAIT = 0.5                   # read_event gives its caller a look at the
#                                   clock this often when nothing is pressed
VK = {f"f{n}": 0x6F + n for n in range(1, 25)}
VK["esc"] = 0x1B
VK_ALT = 0x12

Event = namedtuple("Event", "event_type name")

_lock = threading.Lock()
_hotkeys = {}                     # handle -> [name, callback, was it down]
_next = 1
_thread = None


def _down(name):
    """Is it held now, or was it pressed since the last look? (The low bit
    catches a tap that fell between two looks.)"""
    return bool(ctypes.windll.user32.GetAsyncKeyState(VK[name]) & 0x8001)


def _alt():
    return bool(ctypes.windll.user32.GetAsyncKeyState(VK_ALT) & 0x8000)


def _look():
    """One look at every armed key; the callbacks of the ones just pressed."""
    with _lock:
        names = {h[0] for h in _hotkeys.values()}
    now = {n: _down(n) for n in names}         # one look per key: looking
    #                                            clears Windows' "was tapped"
    due = []
    with _lock:
        for h in _hotkeys.values():
            is_down = now.get(h[0], h[2])
            if is_down and not h[2] and not (h[0] == "f4" and _alt()):
                due.append(h[1])               # (Alt+F4 closes a window)
            h[2] = is_down
    return due


def _run():
    while True:
        try:
            for call in _look():
                call()
        except Exception:
            pass                  # one bad press must never end the hotkeys
        time.sleep(POLL)


def add_hotkey(name, callback):
    """Call `callback` on each press of the F key `name`. Returns a handle."""
    global _next, _thread
    name = str(name).lower()
    if name not in VK:
        raise ValueError(f"{name!r} can't be a hotkey")
    held = _down(name)            # already held: that isn't a new press
    with _lock:
        handle, _next = _next, _next + 1
        _hotkeys[handle] = [name, callback, held]
        if _thread is None:
            _thread = threading.Thread(target=_run, daemon=True, name="hotkeys")
            _thread.start()
    return handle


def remove_hotkey(handle):
    with _lock:
        del _hotkeys[handle]


def read_event(suppress=False, wait=READ_WAIT):
    """The next press of an F key or Esc, as Event("down", name). With none
    within `wait` seconds: Event("none", ""), so a caller can check its
    own time limit."""
    end = time.monotonic() + wait
    was = {n: _down(n) for n in VK}
    while time.monotonic() < end:
        time.sleep(POLL)
        for n in VK:
            is_down = _down(n)
            if is_down and not was[n]:
                return Event("down", n)
            was[n] = is_down
    return Event("none", "")
