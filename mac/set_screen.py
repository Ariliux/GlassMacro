"""GitHub's build Mac starts at 1024x768, which Rivals players don't have:
switch it to a widescreen size before the test. (Only used there.)"""
import Quartz as Q

d = Q.CGMainDisplayID()
modes = Q.CGDisplayCopyAllDisplayModes(d, {Q.kCGDisplayShowDuplicateLowResolutionModes: True}) or []
size = lambda m: (Q.CGDisplayModeGetWidth(m), Q.CGDisplayModeGetHeight(m), Q.CGDisplayModeGetPixelHeight(m))
print("sizes this screen has (points, pixels tall):", sorted({size(m) for m in modes}))
wide = [m for m in modes if 1.59 < size(m)[0] / size(m)[1] < 1.79 and size(m)[1] >= 720]
wide.sort(key=lambda m: (size(m)[2] > size(m)[1], abs(size(m)[1] - 1000)))      # plain ones first, near 1080
if wide:
    err, cfg = Q.CGBeginDisplayConfiguration(None)
    err = err or Q.CGConfigureDisplayWithDisplayMode(cfg, d, wide[0], None)
    err = err or Q.CGCompleteDisplayConfiguration(cfg, Q.kCGConfigureForSession)
    print("picked", size(wide[0]), "error", err)
b = Q.CGDisplayBounds(d)
print("the screen is now", int(b.size.width), "x", int(b.size.height))
