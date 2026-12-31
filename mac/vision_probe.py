"""Which ways of reading text with Apple Vision work on this Mac? (GitHub's Macs, by hand.)"""
import platform
import time

import Vision
from Foundation import NSData
from PIL import Image, ImageDraw, ImageFont
import io
import os

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(HERE, "fonts", "GlassMacroText-Bold.ttf")
print("macOS", platform.mac_ver()[0], platform.machine(), flush=True)


def png(size, tall, words, back=255, ink=0):
    im = Image.new("L", size, back)
    ImageDraw.Draw(im).text((40, (size[1] - tall) // 2), words, fill=ink,
                            font=ImageFont.truetype(FONT, tall))
    out = io.BytesIO()
    im.save(out, "PNG")
    raw = out.getvalue()
    return NSData.dataWithBytes_length_(raw, len(raw))


PICS = {"big": png((1560, 270), 110, "Random Launcher 1234"),
        "dark": png((1240, 740), 40, "Random Grenade Launcher", 30, 255)}


def read(data, level, rev, lang=None, cpu=False, bg=False):
    req = Vision.VNRecognizeTextRequest.alloc().init()
    if rev:
        req.setRevision_(rev)
    req.setRecognitionLevel_(level)
    req.setUsesLanguageCorrection_(False)
    if lang:
        req.setRecognitionLanguages_([lang])
    if cpu:
        req.setUsesCPUOnly_(True)
    h = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
    t = time.time()
    ok, err = h.performRequests_error_([req], None)
    words = [str(o.topCandidates_(1)[0].string()) for o in (req.results() or []) if o.topCandidates_(1)]
    return f"{time.time() - t:5.2f}s ok={ok} {words} {'' if err is None else str(err)[:300]}"


R = Vision.VNRecognizeTextRequest
print("revisions:", list(range(R.supportedRevisions().firstIndex(), R.supportedRevisions().lastIndex() + 1)),
      "default", R.defaultRevision(), "current", R.currentRevision(), flush=True)
req = R.alloc().init()
try:
    for level, name in ((0, "accurate"), (1, "fast")):
        req.setRecognitionLevel_(level)
        print(name, "runs on:", {str(k): [str(d) for d in v]
                                 for k, v in (req.supportedComputeStageDevicesAndReturnError_(None)[0] or {}).items()})
except Exception as exc:
    print("compute devices:", repr(exc)[:200])
for pic, data in PICS.items():
    for name, level in (("accurate", 0), ("fast", 1)):
        print(f"{pic:5} {name:8}: {read(data, level, 0, 'en-US')}", flush=True)

# can the accurate one run on another part of this Mac?
try:
    for kind in ("CPU", "GPU", "NeuralEngine"):
        req = R.alloc().init()
        req.setRecognitionLevel_(0)
        stages = req.supportedComputeStageDevicesAndReturnError_(None)[0] or {}
        for stage, devices in stages.items():
            for dev in devices:
                if kind in str(dev):
                    req.setComputeDevice_forComputeStage_(dev, stage)
                    h = Vision.VNImageRequestHandler.alloc().initWithData_options_(PICS["big"], None)
                    ok, err = h.performRequests_error_([req], None)
                    print("accurate on", kind, "ok", ok, len(req.results() or []), "words", str(err)[:300], flush=True)
except Exception as exc:
    print("picking a device:", repr(exc)[:300])

# the pretend picker, read by the fast one in several sizes
import cv2
import numpy as np
import sys
sys.path.insert(0, HERE)
import pretend_rivals as P
game = P.Game(12)
game.tab, game.slots = 0, [None] * 4
full = cv2.cvtColor(np.array(game.picture()), cv2.COLOR_RGB2GRAY)


def words(gray, level=1):
    raw = cv2.imencode(".png", gray)[1].tobytes()
    req = R.alloc().init()
    req.setRecognitionLevel_(level)
    req.setUsesLanguageCorrection_(False)
    req.setRecognitionLanguages_(["en-US"])
    h = Vision.VNImageRequestHandler.alloc().initWithData_options_(NSData.dataWithBytes_length_(raw, len(raw)), None)
    t = time.time()
    h.performRequests_error_([req], None)
    return [str(o.topCandidates_(1)[0].string()) for o in (req.results() or [])], time.time() - t


WANT = ["Random"] + P.NAMES
clean = lambda w: "".join(c for c in w.lower() if c.isalpha())
bgr = cv2.cvtColor(np.array(game.picture()), cv2.COLOR_RGB2BGR)


def white_text(img, lim):                       # the same as GlassMacro's
    b, g, r = (c.astype(np.int16) for c in cv2.split(img))
    lo, hi = np.minimum(np.minimum(b, g), r), np.maximum(np.maximum(b, g), r)
    return 255 - ((lo > lim) & (hi - lo < 60)).astype(np.uint8) * 255


def soften(big, s):
    return cv2.GaussianBlur(big, (0, 0), s)


def again(big, k, s=0):
    out = cv2.resize(big, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    return soften(out, s) if s else out


WAYS = {"as it is": lambda b: b, "soft 1": lambda b: soften(b, 1), "soft 2": lambda b: soften(b, 2),
        "soft 3": lambda b: soften(b, 3), "x0.5": lambda b: again(b, .5), "x0.6": lambda b: again(b, .6),
        "x0.75": lambda b: again(b, .75), "x0.85": lambda b: again(b, .85), "x1.25": lambda b: again(b, 1.25),
        "x1.5": lambda b: again(b, 1.5), "x1.5 soft 2": lambda b: again(b, 1.5, 2), "turned": lambda b: 255 - b,
        "turned soft 1": lambda b: 255 - soften(b, 1), "turned x0.75": lambda b: 255 - again(b, .75)}
found = {}
for where, img in (("1080p", bgr), ("air", cv2.resize(bgr, (2880, 1620), interpolation=cv2.INTER_LINEAR))):
    up = 2160 / 1080 if where == "1080p" else 2160 / 1800
    for lim in (170, 140):
        big = cv2.resize(white_text(img, lim), None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
        for how, do in WAYS.items():
            got, secs = words(do(big))
            all_ = clean("".join(got))
            miss = [w for w in WANT if clean(w) not in all_]
            found.setdefault(how, []).append(len(WANT) - len(miss))
            print(f"game {where:5} lim {lim} {how:14} {secs:.2f}s found {len(WANT) - len(miss)}/16 "
                  f"{'NO RANDOM ' if 'Random' in miss else ''}{'NO LAUNCHER' if 'Grenade Launcher' in miss else ''}", flush=True)
for how, n in sorted(found.items(), key=lambda t: -sum(t[1])):
    print(f"game total {how:14} {sum(n)} of {16 * len(n)}")
