"""A pretend Rivals, to try GlassMacro on a Mac that has no Roblox.

GitHub's build Mac opens this (packed as RobloxPlayer.app, so macOS lists its
window under that name), then the real GlassMacro.app plays it: it has to read
the weapon picker, click the right tiles and check them, with real Mac clicks
and screenshots. The weapons are made up. Everything it notices goes to a log
that mac/check_play.py reads.

    python mac/pretend_rivals.py log.txt [seconds between pickers] [seconds until the first]
"""
import json
import os
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = getattr(sys, "_MEIPASS", None)
W, H = 1920, 1080
RANDOM, PITCH, SLOT = (637, 480), 158, (795, 334)
COUNT = (16, 11, 11, 11)
NAMES = ["Copper", "Beacon", "Lantern", "Grenade Launcher", "Harpoon", "Comet", "Drill", "Mortar",
         "Pepper", "Whistle", "Anvil", "Kettle", "Puzzle", "Magnet", "Tornado"]
LAUNCHER = 4                                    # tile 4 of the first tab: top right
TABS = ["Primary", "Secondary", "Melee", "Utility"]


def res(*tries):
    for t in tries:
        for root in (BASE, HERE, os.path.dirname(HERE)):
            if root and os.path.exists(os.path.join(root, t)):
                return os.path.join(root, t)
    raise FileNotFoundError(tries)


def font(size):
    return ImageFont.truetype(res("fonts/GlassMacroText-Bold.ttf"), size)


def at(n):
    return RANDOM[0] + PITCH * (n % 5), RANDOM[1] + PITCH * (n // 5)


def fit(text, wide, most):
    size = most
    while size > 8 and font(size).getlength(text) > wide:
        size -= 1
    return font(size)


class Game:
    def __init__(self, every, first=None):
        self.every, self.tab, self.slots = every, None, [None] * 4
        self.cam, self.next, self.menus = [0, 0], time.time() + (every if first is None else first), {}
        rng = np.random.default_rng(5)
        self.world = Image.fromarray(rng.integers(20, 95, (14, 24, 3)).astype(np.uint8)).resize(
            (W + 800, H + 400), Image.BICUBIC)
        self.art = {(t, n): self.weapon(rng) for t in range(4) for n in range(1, COUNT[t])}
        self.rnd = Image.open(res("auto_random.png")).convert("RGB")

    @staticmethod
    def weapon(rng):
        """A made-up weapon: a few thick strokes in its own colours."""
        im = Image.new("RGBA", (112, 112), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for _ in range(5):
            a, b = rng.integers(14, 98, 2), rng.integers(14, 98, 2)
            d.line([tuple(map(int, a)), tuple(map(int, b))], width=int(rng.integers(14, 28)),
                   fill=tuple(int(v) for v in rng.integers(60, 256, 3)) + (255,))
        return im

    def view(self):
        x, y = (min(max(v, 0), m) for v, m in zip((400 + self.cam[0], 200 + self.cam[1]), (800, 400)))
        return self.world.crop((x, y, x + W, y + H))

    def words(self, d, xy, text, f):
        d.text(xy, text, font=f, fill="white", anchor="mm", stroke_width=2, stroke_fill="black")

    def menu(self, tab):
        """One tab of the picker, drawn once."""
        if tab in self.menus:
            return self.menus[tab]
        im = self.view().point(lambda v: v // 2)
        d = ImageDraw.Draw(im)
        self.words(d, (960, 128), "Map: Test", font(28))
        for i, t in enumerate(TABS):
            x = RANDOM[0] + 13 + 207 * i
            d.rounded_rectangle((x - 96, 180, x + 96, 226), 8, fill="white" if i == tab else (25, 25, 28))
            d.text((x, 203), t, font=font(26), fill="black" if i == tab else "white", anchor="mm")
        for n in range(COUNT[tab]):
            x, y = at(n)
            if n == 0:
                d.rectangle((x - 60, y - 60, x + 60, y + 60), fill="black")
                im.paste(self.rnd.crop((0, 0, 110, 96)), (x - 55, y - 55))      # its picture, without the name
                d.text((x, y + 54), "Random", font=fit("Random", 106, 40), fill="white", anchor="mm")
                continue
            back = [(214, 176, 30), (104, 62, 190), (88, 90, 96)][n % 3]
            d.rounded_rectangle((x - 62, y - 66, x + 62, y + 58), 8, fill=back, outline=(230, 230, 230), width=2)
            im.paste(self.art[tab, n], (x - 56, y - 68), self.art[tab, n])
            self.words(d, (x, y + 52), NAMES[(n - 1 + 5 * tab) % 15] if tab else NAMES[n - 1],
                       fit(NAMES[(n - 1 + 5 * tab) % 15] if tab else NAMES[n - 1], 128, 30))
        self.menus[tab] = im
        return im

    def picture(self):
        if self.tab is None:
            return self.view()
        im = self.menu(self.tab).copy()
        d = ImageDraw.Draw(im)
        for i, n in enumerate(self.slots):
            x, y = SLOT[0] + 106 * i, SLOT[1]
            d.rectangle((x - 40, y - 40, x + 40, y + 40), fill=(12, 12, 14))
            if n:
                small = self.art[i, n].resize((90, 90), Image.LANCZOS)
                im.paste(small, (x - 45, y - 47), small)
            if i == self.tab:
                d.rectangle((x - 47, y - 47, x + 47, y + 47), outline="white", width=6)
        return im

    def press(self, x, y):
        """A left click at x, y of the 1080-tall picture. What it hit."""
        if self.tab is None:
            return "game"
        if abs(x - SLOT[0]) < 45 and abs(y - SLOT[1]) < 45:
            self.tab, self.slots = 0, [None] * 4
            return "first slot"
        for n in range(COUNT[self.tab]):
            tx, ty = at(n)
            if abs(x - tx) < 62 and abs(y - ty) < 62:
                what = "Random" if n == 0 else NAMES[n - 1] if self.tab == 0 else f"weapon {n}"
                off = [round(x - tx, 1), round(y - ty, 1)]
                self.slots[self.tab] = n or 7
                self.tab = self.tab + 1 if self.tab < 3 else None
                if self.tab is None:
                    self.next = time.time() + self.every
                return {"tile": what, "off": off, "done": self.tab is None}
        return "nothing"


def main():
    import tkinter as tk
    from PIL import ImageTk
    path = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("PRETEND_LOG", "pretend.txt")
    game = Game(*(float(v) for v in (sys.argv[2:4] or ["12"])))
    t0 = time.time()

    def say(kind, **more):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": round(time.time() - t0, 3), "kind": kind, **more}) + "\n")
    root = tk.Tk()
    root.title("Roblox")
    root.geometry("1280x720+60+60")             # a window first: GlassMacro has to make it full screen
    cv = tk.Canvas(root, highlightthickness=0, bg="black")
    cv.pack(fill="both", expand=True)
    pic, last = cv.create_image(0, 0, anchor="nw"), {"size": None, "x": None}

    def place():
        w, h = max(2, cv.winfo_width()), max(2, cv.winfo_height())
        # Smaller layouts draw the menu a bit bigger, from the middle (measured in the real Rivals)
        k = h / H * (1 + 0.18 * (H / h - 1) if h >= 720 else 1)
        return w, h, k, (w - W * k) / 2, (h - H * k) / 2

    def draw(*_):
        w, h, k, x0, y0 = place()
        t, im, full = time.time(), Image.new("RGB", (w, h)), game.picture()
        im.paste(full if h == H else full.resize((round(W * k), round(H * k)), Image.BILINEAR), (round(x0), round(y0)))
        root.photo = ImageTk.PhotoImage(im)
        cv.itemconfigure(pic, image=root.photo)
        root.update_idletasks()
        last["draw"] = round(time.time() - t, 3)
        if last["size"] != (w, h):
            last["size"] = (w, h)
            say("size", w=w, h=h, screen=[root.winfo_screenwidth(), root.winfo_screenheight()])

    def press(e):
        _w, _h, k, x0, y0 = place()
        # clicked while the picker was still being drawn: the player couldn't see it yet
        hit = "game" if last.get("opening") else game.press((e.x - x0) / k, (e.y - y0) / k)
        say("click", hit=hit, at=[e.x, e.y])
        if hit != "game":
            draw()
            say("drawn", secs=last["draw"])

    def turn(e):
        if last["x"] is not None and game.tab is None:
            game.cam[0] = max(-400, min(400, game.cam[0] + (e.x - last["x"])))
            draw()
        last["x"] = e.x

    def key(e):
        say("key", key=e.keysym)
        if game.tab is None:
            game.cam[1] += {"w": -60, "s": 60}.get(e.keysym.lower(), 0)
            if e.keysym == "space":
                game.cam[1] -= 80
                root.after(600, lambda: (game.cam.__setitem__(1, game.cam[1] + 80), draw()))
            game.cam[1] = max(-200, min(200, game.cam[1]))
            draw()

    def tick():
        if game.tab is None and time.time() >= game.next:
            game.tab, game.slots = 0, [None] * 4
            say("picker")
            draw()
            last["opening"] = True
            root.update()
            last["opening"] = False
        root.after(50, tick)
    cv.bind("<ButtonPress-1>", press)
    cv.bind("<ButtonPress-2>", lambda e: say("right"))
    cv.bind("<ButtonPress-3>", lambda e: say("right"))
    for ev in ("<Motion>", "<B1-Motion>", "<B2-Motion>", "<B3-Motion>"):
        cv.bind(ev, turn)
    cv.bind("<MouseWheel>", lambda e: say("wheel", d=e.delta))
    root.bind("<KeyPress>", key)
    root.bind("<Configure>", lambda e: root.after(30, draw) if e.widget is cv else None)
    say("start")
    root.after(100, lambda: (root.lift(), root.focus_force(), draw(), tick()))
    root.mainloop()


if __name__ == "__main__":
    main()
