"""Check fkeys.py: the hotkeys look only at the keys GlassMacro uses, and a
press counts once. Offline; Windows' answer is faked, no real key is read.

    python test_fkeys.py
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fkeys as K                                             # noqa: E402

fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


held, tapped, asked = set(), set(), set()


class FakeUser32:
    @staticmethod
    def GetAsyncKeyState(vk):
        asked.add(vk)
        low = vk in tapped
        tapped.discard(vk)
        return (0x8000 if vk in held else 0) | (1 if low else 0)


K.ctypes = type("C", (), {"windll": type("W", (), {"user32": FakeUser32})})
K._thread = threading.current_thread()          # no real loop: look by hand
got = []


def look():
    for call in K._look():
        call()


F1, F2, F4 = K.VK["f1"], K.VK["f2"], K.VK["f4"]
check((F1, K.VK["f12"], K.VK["f24"]) == (0x70, 0x7B, 0x87), "F1, F12 and F24 are the right keys")
one = K.add_hotkey("f1", lambda: got.append("start"))
two = K.add_hotkey("F2", lambda: got.append("stop"))
for _ in range(3):
    look()
check(not got, "nothing pressed, nothing happens")
check(asked == {F1, F2}, "it only ever looks at the two keys it was given")
held.add(F1)
for _ in range(20):
    look()
check(got == ["start"], "a held key counts once, not again and again")
held.clear()
look()
held.add(F1)
look()
check(got == ["start", "start"], "letting go and pressing again counts again")
held.add(F2)
look()
check(got[-1] == "stop", "F2 works while another key is held")
held.clear()
look()
got.clear()
tapped.add(F2)
look()
look()
check(got == ["stop"], "a tap between two looks still counts, once")
K.remove_hotkey(one)
held.add(F1)
look()
check(got == ["stop"], "a removed key does nothing")
again = K.add_hotkey("f1", lambda: got.append("again"))
look()
check(got == ["stop"], "a key already held when it is set isn't a press")
held.clear()
K.add_hotkey("f4", lambda: got.append("f4"))
held.update({K.VK_ALT, F4})
look()
check("f4" not in got, "Alt+F4 closes the window, it isn't the F4 hotkey")
held.clear()
look()
held.add(F4)
look()
check(got[-1] == "f4", "F4 alone is")
held.clear()
for bad in ("a", "space", "f25", ""):
    try:
        K.add_hotkey(bad, print)
        check(False, f"{bad!r} is refused")
    except ValueError:
        check(True, f"{bad!r} is refused")

# ---- read_event: the setups wait for F8 or Esc
start = time.monotonic()
ev = K.read_event(wait=0.1)
check(ev.event_type == "none" and time.monotonic() - start < 1,
      "nothing pressed: it comes back, so a setup's time limit works")
threading.Timer(0.1, lambda: held.add(K.VK["f8"])).start()
ev = K.read_event(suppress=False, wait=3)
check(ev == ("down", "f8"), "a press of F8 is reported")
ev = K.read_event(wait=0.1)
check(ev.event_type == "none", "still held: not a second press")
held.clear()
threading.Timer(0.05, lambda: tapped.add(K.VK["esc"])).start()
check(K.read_event(wait=3).name == "esc", "a quick tap of Esc is reported")

# ---- the real loop
K._thread, held = None, held
held.clear()
hits = []
K._hotkeys.clear()
K.add_hotkey("f1", lambda: hits.append(1) or 1 / 0)            # a callback that breaks
time.sleep(0.05)
for _ in range(2):
    held.add(F1)
    time.sleep(0.08)
    held.clear()
    time.sleep(0.08)
check(len(hits) == 2, "the loop reports presses, and survives a callback that fails")

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
