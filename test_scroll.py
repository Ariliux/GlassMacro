"""Check the fast scroll to the bottom of the mode list.

    .venv-build\\Scripts\\python.exe test_scroll.py

A pretend list scrolls the way the real one does, at different frame rates.
No real input and no real screen: the wheel and the screen grab are replaced.
"""
import os
import sys
import tempfile
import time

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_scr_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np                                           # noqa: E402
from PIL import Image                                        # noqa: E402
import glassmacro as G                                       # noqa: E402

TALL, fails = 4200, 0
PAGE = np.repeat(np.repeat(np.random.default_rng(1).integers(
    0, 255, (TALL // 60, 24), dtype=np.uint8), 60, 0), 80, 1)
G.move_to = lambda *a, **k: True


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


class Game:
    def __init__(self, fps=60, px=110, freeze=None):
        self.fps, self.px, self.freeze = fps, px, freeze
        self.pos = self.want = 0.0
        self.t = self.t0 = time.time()
        self.wheel = self.notches = self.pic = 0

    def send(self, *a):
        self.wheel += 1
        self.notches += 1

    def grab(self, *a, **k):
        now = time.time()
        if not (self.freeze and self.freeze[0] < now - self.t0 < self.freeze[1]):
            while now - self.t >= 1 / self.fps:
                self.t += 1 / self.fps
                self.want = min(TALL - 1080, self.want + self.wheel * self.px)
                self.wheel = 0
                self.pos += (self.want - self.pos) * min(1, 14 / self.fps)
                self.pic = int(round(self.pos))
        time.sleep(0.03)
        return Image.fromarray(PAGE[self.pic:self.pic + 1080]).convert("RGB")


def run(secs=4.0, stop=None, watch=True, **k):
    g = Game(**k)
    G._send, G.ImageGrab.grab = g.send, g.grab
    t0 = time.time()
    r = G.scroll_down_for(960, 700, secs, stop=stop, watch=watch)
    return r, time.time() - t0, g.pic >= TALL - 1080 - 3


for fps in (240, 60, 30, 15, 8, 5):
    r, took, there = run(fps=fps)
    check(r == "bottom" and there and took < 2.5,
          f"{fps} FPS: stops at the bottom by itself ({took:.1f}s)")
r, took, there = run(freeze=(0.35, 0.60))
check(r == "bottom" and there, f"a short freeze doesn't fool it ({took:.1f}s)")
r, took, _ = run(px=0, secs=1.5)
check(r is True and took >= 1.5, "a list that never moves gets the whole time")
r, took, _ = run(secs=1.0, watch=False)
check(r is True and took >= 1.0, "without watching it is the old scroll")
r, took, _ = run(stop=lambda: True)
check(r is False and took < 0.5, "Stop ends it at once")
sys.exit(1 if fails else 0)
