"""Build GlassMacro-Mac-test.zip in Downloads: GlassMacro (unchanged) + the Mac
starter, with Mac line endings and start.command marked runnable."""
import os
import zipfile

MAC = os.path.dirname(os.path.abspath(__file__))
GM = os.path.dirname(MAC)
OUT = os.path.join(os.path.dirname(GM), "GlassMacro-Mac-test.zip")
ROOT = "GlassMacro-Mac-test/"
TEXT = [(os.path.join(GM, "glassmacro.py"), "glassmacro.py"),
        (os.path.join(MAC, "glassmacro_mac.py"), "glassmacro_mac.py"),
        (os.path.join(MAC, "start.command"), "start.command"),
        (os.path.join(MAC, "requirements-mac.txt"), "requirements-mac.txt"),
        (os.path.join(MAC, "README-mac.txt"), "README-mac.txt")]
BINARY = ["glassmacro.ico", "auto_random.png"]

with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
    for src, name in TEXT:
        data = open(src, "rb").read().replace(b"\r\n", b"\n")
        info = zipfile.ZipInfo(ROOT + name, date_time=(2026, 12, 20, 12, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = ((0o755 if name.endswith(".command") else 0o644) | 0o100000) << 16
        info.create_system = 3                    # unix, so the mode bits count
        z.writestr(info, data)
    for name in BINARY:
        z.write(os.path.join(GM, name), ROOT + name)
    fonts = os.path.join(MAC, "fonts")                 # Windows-look twins + their licenses
    for name in sorted(os.listdir(fonts)):
        z.write(os.path.join(fonts, name), ROOT + "fonts/" + name)
print(OUT, os.path.getsize(OUT) // 1024, "KB")
