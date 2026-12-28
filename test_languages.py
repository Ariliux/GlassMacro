"""Check the AI with Rivals in a language not written in Latin letters
(1.3.1): Russian, Japanese, Korean, Chinese, Thai and Arabic.

    python test_languages.py

This PC may only have Windows' English reader, so the readers for those
languages are played by lists of the words they would give: one word per
name, one per character (Chinese and Japanese have no spaces), Arabic laid
out right to left, a long-vowel mark read as 一. The weapon picker is the
built-in Random picture on a noisy screen. Offline; nothing is clicked.
"""
import os
import sys
import tempfile
import time

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_lang_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cv2                                                   # noqa: E402
import numpy as np                                           # noqa: E402
import glassmacro as G                                       # noqa: E402

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


PITCH, UP = G.AUTO_PITCH, G.AUTO_LABEL_UP


def screen(rx, ry, s=1.0, seed=1):
    """A 1920x1080 grey screen with the Random picture's middle at rx, ry."""
    rng = np.random.default_rng(seed)
    gray = rng.integers(20, 70, (1080, 1920), dtype=np.uint8)
    ref = G._random_ref()
    if s != 1.0:
        ref = cv2.resize(ref, None, fx=s, fy=s, interpolation=cv2.INTER_LINEAR)
    h, w = ref.shape
    y0, x0 = int(round(ry - h / 2)), int(round(rx - w / 2))
    gray[y0:y0 + h, x0:x0 + w] = ref
    return gray


def word(t, cx, cy, w, h=20, key=(140, 0)):
    return (t, cx - w / 2, cy - h / 2, w, h, key)


def per_char(t, cx, cy, cw=16, h=20, key=(140, 0)):
    """One word per character, as Windows reads Chinese and Japanese."""
    x = cx - len(t) * cw / 2
    return [(c, x + i * cw, cy - h / 2, cw, h, key) for i, c in enumerate(t)]


RX, RY = 400, 500
GRAY = screen(RX, RY)
# the launcher two tiles right and one down from Random: its click spot, and
# its name 52px under it (the picture alone found Random: no name to go by)
GX, GY = RX + 2 * PITCH, RY + PITCH
NX, NY = GX, GY + UP


def launcher_at(words, gray=GRAY, want=(GX, GY), what=""):
    res = G._find_in(gray, words)
    pt = res["launcher"]
    ok = pt is not None and abs(pt[0] - want[0]) <= 6 and abs(pt[1] - want[1]) <= 6
    check(ok, f"{what}: launcher at {pt}, want {tuple(int(v) for v in want)}"
              f" ({res['how'].get('launcher')})")
    return res


# ---- the Grenade Launcher, read in each language --------------------------
launcher_at([word("Гранатомёт", NX, NY, 150)], what="Russian, one word")
launcher_at([word("ГРАНАТОМЕТ", NX, NY, 150)], what="Russian, capitals, no ё")
launcher_at(per_char("グレネードランチャー", NX, NY),
            what="Japanese, one word per character")
launcher_at([word("グレネードランチャー", NX, NY, 160)],
            what="Japanese, one word")
launcher_at(per_char("グレネ一ドランチャー", NX, NY),
            what="Japanese with ー read as 一")
launcher_at(per_char("グレネードランチャ", NX - 8, NY),
            what="Japanese with the last character missed")
launcher_at(per_char("榴弹发射器", NX, NY, cw=28), what="Chinese (simplified)")
launcher_at(per_char("榴彈發射器", NX, NY, cw=28), what="Chinese (traditional)")
launcher_at([word("유탄", NX - 40, NY, 44), word("발사기", NX + 30, NY, 66)],
            what="Korean, two words")
launcher_at([word("เครื่องยิงลูกระเบิด", NX, NY, 150)], what="Thai")
# Arabic: "قاذفة" (first) sits on the RIGHT, "القنابل" on the left
launcher_at([word("القنابل", NX - 38, NY, 70), word("قاذفة", NX + 42, NY, 56)],
            what="Arabic, right to left")
launcher_at([word("Grenade", NX - 40, NY, 74), word("Launcher", NX + 42, NY, 84)],
            what="English still the same")
r = G._find_in(GRAY, [word("Grenade", NX - 40, NY, 74),
                      word("Launcher", NX + 42, NY, 84)])
check(r["how"].get("launcher") == "name, column 3 row 2",
      "English: the log line is unchanged")

# a whole row read as one line: the launcher is the second name in it
launcher_at([word("Автомат", NX - PITCH, NY, 110), word("Гранатомёт", NX, NY, 150),
             word("Дробовик", NX + PITCH, NY, 120)],
            what="Russian, three names in one line")
launcher_at(per_char("ロケットランチャー", NX - PITCH, NY)
            + per_char("グレネードランチャー", NX, NY),
            what="Japanese, the rocket launcher beside it isn't taken")

# ---- what isn't the launcher -------------------------------------------
for t, how in (("Граната", "Russian"), ("グレネード", "Japanese"),
               ("手榴弹", "Chinese"), ("수류탄", "Korean"),
               ("ระเบิดมือ", "Thai"), ("قنبلة", "Arabic")):
    res = G._find_in(GRAY, per_char(t, NX, NY, cw=24) if how in (
        "Chinese", "Japanese") else [word(t, NX, NY, 100)])
    check(res["launcher"] is None, f"{how}: the plain grenade ({t}) isn't it")
res = G._find_in(GRAY, per_char("ロケットランチャー", NX, NY))
check(res["launcher"] is None, "Japanese: the rocket launcher isn't it")
res = G._find_in(GRAY, [word("Гранатомёт", NX + 70, NY + 60, 150)])
check(res["launcher"] is None and "isn't on the weapon grid" in " ".join(res["why"]),
      "a launcher name off the grid (chat, say) isn't taken")

# ---- Random by its name, with the picture --------------------------------
res = G._find_in(GRAY, [word("ランダム", RX, RY + UP, 70)]
                 + per_char("グレネードランチャー", GX, GY + UP))
check(res["random"] is not None and abs(res["random"][0] - RX) <= 3
      and res["how"]["random"].startswith("name + picture"),
      f"Japanese Random: found by name + picture ({res['how'].get('random')})")
check(res["launcher"] is not None and abs(res["launcher"][0] - GX) <= 6
      and abs(res["launcher"][1] - GY) <= 6,
      "...and the launcher from it")
# a UI so big the picture alone (0.85-1.7) can't find it: 2.2x
s = 2.2
rx, ry = 380, 330
big = screen(rx, ry, s)
gx, gy = rx + 2 * PITCH * s, ry + PITCH * s
res = G._find_in(big, [word("Случайно", rx, ry + UP * s, 190, 40)]
                 + [word("Гранатомёт", gx, gy + UP * s, 330, 40)])
check(res["random"] is not None and abs(res["random"][0] - rx) <= 4
      and abs(res["random"][1] - ry) <= 4 and abs(res["scale"] - s) < 0.12,
      f"Russian Random at a 2.2x UI: found by its name ({res['random']}, "
      f"UI {res['scale']:.2f})")
check(res["launcher"] is not None and abs(res["launcher"][0] - gx) <= 8
      and abs(res["launcher"][1] - gy) <= 8, "...and the launcher at 2.2x")
noise = screen(RX, RY)
noise[:] = np.random.default_rng(5).integers(20, 70, noise.shape, dtype=np.uint8)
res = G._find_in(noise, [word("ランダム", RX, RY + UP, 70)])
check(res["random"] is None, "the word Random with no Random picture: not a picker")

# ---- what's in your hands -----------------------------------------------
H = G.held_name_is
for t, want in (("Гранатомёт", "launcher"), ("ГРАНАТОМЕТ", "launcher"),
                ("Граната", "other"), ("Автомат", "other"),
                ("グレネードランチャー", "launcher"),
                ("グ レ ネ ー ド ラ ン チ ャ ー", "launcher"),
                ("グレネード", "other"), ("アサルトライフル", "other"),
                ("榴弹发射器", "launcher"), ("手榴弹", "other"),
                ("유탄 발사기", "launcher"), ("수류탄", "other"),
                ("เครื่องยิงลูกระเบิด", "launcher"),
                ("قاذفة القنابل", "launcher"), ("قنبلة", "other"),
                ("Grenade Launcher", "launcher"), ("Assault Rifle", "other"),
                ("Lance-grenades", "launcher")):
    check(H(t) == want, f"held {t!r}: {H(t)} (want {want})")

# ---- the readers --------------------------------------------------------
more = G.ocr_engines_more()
check(isinstance(more, list) and all(t.split("-")[0].lower() in G.SCRIPT_LANGS
                                     for t, _ in more),
      f"this PC's extra readers: {[t for t, _ in more] or 'none (English only)'}")

bgr = cv2.cvtColor(GRAY, cv2.COLOR_GRAY2BGR)
CALLS = []


def fake_read(bgr, passes=G.AUTO_PASSES, eng=None, tag=None):
    CALLS.append(tag)
    if eng is None:                   # English reads Cyrillic as junk
        return [("rpaHaTOMeT", NX - 75, NY - 10, 150, 20, (passes[0], 0))]
    return [(t, x, y, w, h, ((passes[0], tag), 0))
            for t, x, y, w, h, _ in [word("Гранатомёт", NX, NY, 150)]]


real_read, real_more = G.read_words, G.ocr_engines_more
G.read_words = fake_read
G.ocr_engines_more = lambda: [("ru-RU", "RU-ENGINE")]
res = G.find_setup(bgr)
check(res["launcher"] is not None and abs(res["launcher"][0] - GX) <= 6
      and "ru-RU" in CALLS, "a Russian PC: its own reader finds the launcher")
CALLS.clear()


def english_read(bgr, passes=G.AUTO_PASSES, eng=None, tag=None):
    CALLS.append(tag)
    return [(t, x, y, w, h, (passes[0], 0)) for t, x, y, w, h, _ in
            [word("Grenade", NX - 40, NY, 74), word("Launcher", NX + 42, NY, 84)]]


G.read_words = english_read
res = G.find_setup(bgr)
check(res["launcher"] is not None and "ru-RU" not in CALLS,
      "Rivals in English: the extra reader is never used (no time lost)")
G.read_words, G.ocr_engines_more = real_read, real_more

# the pick check: English reads junk, the Russian reader reads the name
shot = np.full((1080, 1920, 3), 30, np.uint8)


def fake_ocr(big, eng=None):
    t = "rpaHaTOMeT" if eng is None else "Гранатомёт"
    return [(t, 1000, 600, 380, 50, 0)]


real_ocr, real_engine = G.ocr_words, G.ocr_engine
G.ocr_words = fake_ocr
G.ocr_engine = lambda: "ENGINE"         # the readers here are pretend ones
G.ocr_engines_more = lambda: []
check(G.read_held(shot, 1.0)[0] == "other",
      "(before: English alone took the Russian launcher for another weapon)")
G.ocr_engines_more = lambda: [("ru-RU", "RU-ENGINE")]
got = G.read_held(shot, 1.0)
check(got == ("launcher", "Гранатомёт"),
      f"with the Russian reader the pick check sees the launcher ({got[0]})")


def fake_ocr_garbled(big, eng=None):
    t = "rpaHaTOMeT" if eng is None else "Граиатонбт"
    return [(t, 1000, 600, 380, 50, 0)]


G.ocr_words = fake_ocr_garbled
got = G.read_held(shot, 1.0)
check(got == (None, ""),
      f"the Russian reader can't call it: read again, not 'wrong weapon' ({got})")


def fake_ocr_rifle(big, eng=None):
    t = "ABTOMaT" if eng is None else "Автомат"
    return [(t, 1000, 600, 380, 50, 0)]


G.ocr_words = fake_ocr_rifle
got = G.read_held(shot, 1.0)
check(got == ("other", "Автомат"),
      f"a Russian rifle in your hands is still another weapon ({got})")


def fake_ocr_ar(big, eng=None):
    if eng is None:
        return []
    return [("القنابل", 900, 600, 200, 50, 0), ("قاذفة", 1120, 600, 260, 50, 0)]


G.ocr_words = fake_ocr_ar
got = G.read_held(shot, 1.0)
check(got[0] == "launcher", f"Arabic in your hands, read right to left ({got[0]})")
G.ocr_words, G.ocr_engines_more = real_ocr, real_more
G.ocr_engine = real_engine

# ---- quick enough on a busy screen -------------------------------------
busy = []
for ln in range(40):
    for k in range(6):
        busy.append(word("Автомат" if k % 2 else "Снайперская", 200 + k * 260,
                         60 + ln * 24, 120, key=(140, ln)))
t0 = time.perf_counter()
G.script_hits(busy, G.SCRIPT_LAUNCHER, G.SCRIPT_GRENADE)
took = time.perf_counter() - t0
check(took < 0.5, f"240 Russian words checked in {took:.2f} s")

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
