# -*- mode: python ; coding: utf-8 -*-
# GlassMacro as ONE exe. Everything is inside GlassMacro.exe; it unpacks to a
# temp folder each start. Works from any folder (GitHub's PC or yours):
#   pyinstaller --noconfirm --clean windows/GlassMacro.spec
import os

ROOT = os.path.dirname(SPECPATH)


def here(name):
    return os.path.join(ROOT, name)


a = Analysis(
    [here('glassmacro.py')],
    pathex=[],
    binaries=[],
    datas=[(here('glassmacro.ico'), '.'),
           # Auto setup's built-in picture of the Random tile
           (here('auto_random.png'), '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
# OpenCV's video add-on (27 MB): GlassMacro never reads or writes video.
a.binaries = [b for b in a.binaries if 'opencv_videoio_ffmpeg' not in b[0]]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='GlassMacro',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=here('version_info.txt'),
    icon=[here('glassmacro.ico')],
)
