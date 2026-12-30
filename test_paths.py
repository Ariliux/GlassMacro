"""Check 1.3.1's safe saving: the weapon setup and its pictures work when the
Windows user name has letters like é, ü, Cyrillic or Chinese (OpenCV's own
imread / imwrite can't open those paths), and a save that fails part way
never leaves a broken setup behind.

    python test_paths.py

Sandboxed: LOCALAPPDATA points at a temp folder WITH such letters in its
name, before import. Offline, nothing is typed, clicked or started.
"""
import json
import os
import sys
import tempfile

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(
    prefix="glass_paths_José Müller Иван 李_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                   # never post to Discord
import tests_guard                                       # noqa: E402
tests_guard.start()
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fkeys as keyboard                                          # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None
keyboard.remove_hotkey = lambda *a, **k: None
import numpy as np                                       # noqa: E402
import cv2                                               # noqa: E402
import glassmacro as G                                   # noqa: E402
G.latest_release = lambda *a, **k: None   # tests never touch the network
G.release_info = lambda *a, **k: None
G.ask_to_update = lambda *a, **k: None

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
os.makedirs(G.DATA_DIR, exist_ok=True)
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


print("data folder:", G.DATA_DIR.encode("ascii", "backslashreplace").decode())

# ---- the problem is real: OpenCV alone can't use this folder ------------------
tile = np.zeros((60, 60), np.uint8)
cv2.rectangle(tile, (10, 10), (50, 50), 200, -1)
plain = os.path.join(G.DATA_DIR, "plain_cv2.png")
try:
    native = cv2.imwrite(plain, tile)
except Exception:
    native = False
print(f"(OpenCV's own imwrite here: {'works' if native else 'fails'})")

# ---- pictures: written and read back whole ------------------------------------
p = os.path.join(G.DATA_DIR, "x.png")
check(G.write_png(p, tile), "a picture saves in a folder with é/ü/Cyrillic/Chinese")
back = G.read_gray(p)
check(back is not None and np.array_equal(back, tile),
      "...and reads back exactly")
check(not os.path.exists(p + ".tmp"), "no .tmp left behind")
colour = cv2.cvtColor(tile, cv2.COLOR_GRAY2BGR)
check(G.write_png(p, colour) and G.read_gray(p) is not None,
      "a colour picture (the pick / stall / event shots) saves too")
check(G.read_gray(os.path.join(G.DATA_DIR, "nope.png")) is None,
      "a missing picture reads as None (no crash)")
junk = os.path.join(G.DATA_DIR, "junk.png")
with open(junk, "wb") as fh:
    fh.write(b"not a png")
check(G.read_gray(junk) is None, "a broken picture reads as None (no crash)")
check(not G.write_png(os.path.join(G.DATA_DIR, "no", "such", "dir.png"), tile),
      "a picture that can't be saved returns False (no crash)")

# ---- a whole setup: saved and loaded back --------------------------------------
G.write_png(G.TEMPLATE_PATH, tile)
G.write_png(G.GL_TEMPLATE_PATH, tile)
cal = {"screen": [1920, G.VIRT_H], "layout": G.layout_tag(),
       "anchor_offset": [30, 30], "auto": True,
       "spots": [[np.int64(800), np.int32(500)], [900, 500], [1000, 700]],
       "threshold": np.float32(0.8), "_gl_tile": tile}
try:
    G.save_cal(cal)
    saved = True
except Exception as exc:
    saved = False
    print("   save_cal:", exc)
check(saved, "a setup with numpy numbers in it saves (no crash)")
got, tmpl = G.load_cal()
check(got is not None and tmpl is not None,
      "the setup loads back from a folder with é/ü/Cyrillic/Chinese")
check(got is not None and got.get("spots") == [[800, 500], [900, 500], [1000, 700]]
      and abs(got.get("threshold", 0) - 0.8) < 1e-6,
      "...with the numbers as plain numbers")
check(got is not None and got.get("_gl_tile") is not None,
      "...and the launcher picture loads too")
check(not os.path.exists(G.CAL_PATH + ".tmp"), "no .tmp setup left behind")

# ---- a save that fails part way keeps the old setup ---------------------------
before = open(G.CAL_PATH, encoding="utf-8").read()
bad = dict(cal, broken=object())               # can't be saved at all
try:
    G.save_cal(bad)
    raised = False
except Exception:
    raised = True
check(raised, "an unsaveable setup is refused")
check(open(G.CAL_PATH, encoding="utf-8").read() == before,
      "...and the setup already saved is untouched (not half-written)")
check(json.loads(before).get("auto") is True, "...and still reads as JSON")
got2, _ = G.load_cal()
check(got2 is not None, "...and still loads")

# ---- a template that fails to save keeps the old one ---------------------------
old_bytes = open(G.TEMPLATE_PATH, "rb").read()
real = G.cv2.imencode
G.cv2.imencode = lambda *a, **k: (False, None)
try:
    ok = G.write_png(G.TEMPLATE_PATH, np.zeros((5, 5), np.uint8))
finally:
    G.cv2.imencode = real
check(not ok and open(G.TEMPLATE_PATH, "rb").read() == old_bytes,
      "a picture that fails to save leaves the old one whole")

# ---- the AI's bundled Random picture loads from the exe's folder ---------------
G._AUTO.pop("ref", None)
ref = G._random_ref()
check(ref is not None, "the AI's Random picture loads")

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")

sys.exit(1 if fails else 0)
