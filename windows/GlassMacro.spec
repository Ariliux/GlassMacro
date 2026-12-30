# -*- mode: python ; coding: utf-8 -*-
# GlassMacro as a small exe with its parts in "GlassMacro files" next to it.
# windows/GlassMacro.iss then makes the one GlassMacro.exe people download from
# that folder. (Python packed inside one exe is what antivirus apps like least.)
# Works from any folder (GitHub's PC or yours):
#   pyinstaller --noconfirm --clean windows/GlassMacro.spec
import os
import sys
import zipfile

ROOT = os.path.dirname(SPECPATH)


def here(name):
    return os.path.join(ROOT, name)


a = Analysis(
    [here('run.py')],
    pathex=[ROOT],
    binaries=[],
    datas=[(here('glassmacro.ico'), '.'),
           # Auto setup's built-in picture of the Random tile
           (here('auto_random.png'), '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=True,         # the code as plain files too, not packed in the exe
    optimize=0,
)
# OpenCV's video add-on (27 MB): GlassMacro never reads or writes video.
a.binaries = [b for b in a.binaries if 'opencv_videoio_ffmpeg' not in b[0]]
# Time zones, translations and demo pictures of the window toolkit: not used.
UNUSED = tuple(os.path.normpath(p) + os.sep for p in (
    '_tcl_data/tzdata', '_tcl_data/msgs', '_tk_data/msgs', '_tk_data/images',
    '_tk_data/demos'))
a.datas = [d for d in a.datas if not os.path.normpath(d[0]).startswith(UNUSED)]


def python_in_one_zip(datas):
    """Python's own modules in a plain base_library.zip, where a normal build
    has them too: 420 files fewer to unpack the first time GlassMacro opens.
    Packages that also have other files (tkinter's, for one) stay folders."""
    def top(name):
        return os.path.normpath(name).split(os.sep)[0].split('.')[0]
    names = {top(d[0]) for d in datas} & set(sys.stdlib_module_names)
    names -= {'tkinter'}
    names -= {top(d[0]) for d in datas if not d[0].endswith('.pyc')}
    path = os.path.join(workpath, 'base_library.zip')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_STORED) as z:
        for name, source, _kind in sorted(datas):
            if top(name) in names:
                z.write(source, os.path.normpath(name).replace(os.sep, '/'))
    return [d for d in datas if top(d[0]) not in names] + [
        ('base_library.zip', path, 'DATA')]


a.datas = python_in_one_zip(a.datas)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='GlassMacro',
    contents_directory='GlassMacro files',      # FILES_DIR in glassmacro.py
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=here('version_info.txt'),
    icon=[here('glassmacro.ico')],
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False,
               name='GlassMacro')
