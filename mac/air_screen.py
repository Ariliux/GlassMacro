"""Gives GitHub's build Mac a pretend MacBook Air screen (1440x900 points,
2880x1800 pixels) as its main display, for as long as this keeps running.
Its own screen has no 16:10 size and no Retina. (Only used there.)

    python mac/air_screen.py [seconds]
"""
import ctypes
import sys
import time

import objc
import Quartz as Q

SIZE = (1440, 900)
lib = ctypes.CDLL(None)
lib.dispatch_get_global_queue.restype = ctypes.c_void_p
lib.dispatch_get_global_queue.argtypes = [ctypes.c_long, ctypes.c_ulong]

desc = objc.lookUpClass("CGVirtualDisplayDescriptor").alloc().init()
desc.setQueue_(objc.objc_object(c_void_p=lib.dispatch_get_global_queue(0, 0)))
desc.setName_("Pretend MacBook Air")
desc.setMaxPixelsWide_(SIZE[0] * 2)
desc.setMaxPixelsHigh_(SIZE[1] * 2)
desc.setSizeInMillimeters_((286, 179))
desc.setVendorID_(0x3456)
desc.setProductID_(0x1234)
desc.setSerialNum_(1)
screen = objc.lookUpClass("CGVirtualDisplay").alloc().initWithDescriptor_(desc)
mode = objc.lookUpClass("CGVirtualDisplayMode")
settings = objc.lookUpClass("CGVirtualDisplaySettings").alloc().init()
settings.setHiDPI_(1)
settings.setModes_([mode.alloc().initWithWidth_height_refreshRate_(w, h, 60.0)
                    for w, h in ((SIZE[0] * 2, SIZE[1] * 2), SIZE)])
print("pretend screen made:", bool(screen.applySettings_(settings)), "id", screen.displayID(), flush=True)
time.sleep(2)

new, old = screen.displayID(), Q.CGMainDisplayID()
modes = Q.CGDisplayCopyAllDisplayModes(new, {Q.kCGDisplayShowDuplicateLowResolutionModes: True}) or []
size = lambda m: (Q.CGDisplayModeGetWidth(m), Q.CGDisplayModeGetHeight(m), Q.CGDisplayModeGetPixelHeight(m))
print("its sizes (points, pixels tall):", sorted({size(m) for m in modes}), flush=True)
retina = [m for m in modes if size(m) == (*SIZE, SIZE[1] * 2)]
err, cfg = Q.CGBeginDisplayConfiguration(None)
if retina:
    err = err or Q.CGConfigureDisplayWithDisplayMode(cfg, new, retina[0], None)
err = err or Q.CGConfigureDisplayOrigin(cfg, new, 0, 0)                       # the main display is the one at 0, 0
if old != new:
    err = err or Q.CGConfigureDisplayOrigin(cfg, old, SIZE[0], 0)
err = err or Q.CGCompleteDisplayConfiguration(cfg, Q.kCGConfigureForSession)
time.sleep(2)
b, m = Q.CGDisplayBounds(Q.CGMainDisplayID()), Q.CGDisplayCopyDisplayMode(Q.CGMainDisplayID())
print("error", err, "| the screen is now", int(b.size.width), "x", int(b.size.height), "points,",
      Q.CGDisplayModeGetPixelHeight(m), "pixels tall", flush=True)
time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 240)
