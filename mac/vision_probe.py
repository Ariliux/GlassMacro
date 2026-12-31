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
        for rev in (0, 3, 2, 1):
            for cpu in (False, True):
                try:
                    said = read(data, level, rev, "en-US", cpu)
                except Exception as exc:
                    said = repr(exc)[:200]
                print(f"{pic:5} {name:8} revision {rev or 'default'} {'cpu only' if cpu else '        '}: {said}", flush=True)
