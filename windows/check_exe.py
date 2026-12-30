"""Check a finished GlassMacro.exe before anyone downloads it.

    python windows/check_exe.py dist/GlassMacro.exe

1. Its name and version (Properties > Details) match APP_VER in glassmacro.py.
2. It really opens: the exe is started on its own hidden desktop with an empty
   settings folder, has to show the GlassMacro window and keep running for
   10 seconds. Nothing shows on your screen, and your own GlassMacro settings
   are never touched. Start is never pressed.
3. It really closes: its window is closed like people do, and the exe has to
   end by itself (the one people download waits for the app it unpacked).
"""
import ctypes
import os
import re
import shutil
import sys
import tempfile
import time
from ctypes import wintypes as w

import pefile

HERE = os.path.dirname(os.path.abspath(__file__))
OPEN_WITHIN, STAY_OPEN, CLOSE_WITHIN = 90, 10, 40
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)


class STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR),
                ("lpTitle", w.LPWSTR), ("dwX", w.DWORD), ("dwY", w.DWORD),
                ("dwXSize", w.DWORD), ("dwYSize", w.DWORD), ("dwXCountChars", w.DWORD),
                ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE),
                ("hStdOutput", w.HANDLE), ("hStdError", w.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE),
                ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
u32.CreateDesktopW.restype = w.HANDLE
u32.CreateDesktopW.argtypes = [w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p,
                               w.DWORD, w.DWORD, ctypes.c_void_p]
u32.CloseDesktop.argtypes = [w.HANDLE]
u32.EnumDesktopWindows.argtypes = [w.HANDLE, ENUM, w.LPARAM]
u32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u32.IsWindowVisible.argtypes = [w.HWND]
k32.CreateJobObjectW.restype = w.HANDLE
k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
k32.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
k32.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
k32.ResumeThread.argtypes = [w.HANDLE]
k32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
k32.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                               w.BOOL, w.DWORD, ctypes.c_void_p, w.LPCWSTR,
                               ctypes.POINTER(STARTUPINFO),
                               ctypes.POINTER(PROCESS_INFORMATION)]
CREATE_SUSPENDED = 0x4


def fail(why):
    print("FAIL  " + why, flush=True)
    raise SystemExit(1)


def details(exe):
    """{'ProductName': 'GlassMacro', 'ProductVersion': '1.3.2', ...}"""
    pe = pefile.PE(exe, fast_load=True)
    pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
    out = {}
    for info in getattr(pe, "FileInfo", None) or []:
        for part in info:
            for table in getattr(part, "StringTable", None) or []:
                out.update({k.decode("utf-8", "replace"): v.decode("utf-8", "replace").strip()
                            for k, v in table.entries.items()})
    pe.close()
    return out


def titles(desk):
    """The titles of the visible windows on our desktop."""
    found = []

    def one(hwnd, _):
        if u32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(300)
            u32.GetWindowTextW(hwnd, buf, 300)
            if buf.value:
                found.append(buf.value)
        return True

    u32.EnumDesktopWindows(desk, ENUM(one), 0)
    return found


def app_windows(desk):
    """GlassMacro's own window - not the small "Getting ready" one."""
    found = []

    def one(hwnd, _):
        kind, title = (ctypes.create_unicode_buffer(300) for _i in range(2))
        u32.GetClassNameW(hwnd, kind, 300)
        u32.GetWindowTextW(hwnd, title, 300)
        if (kind.value, title.value) == ("TkTopLevel", "GlassMacro") \
                and u32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    u32.EnumDesktopWindows(desk, ENUM(one), 0)
    return found


def check_version(exe):
    src = open(os.path.join(HERE, "..", "glassmacro.py"), encoding="utf-8").read()
    want = re.search(r'APP_NAME, APP_VER = "GlassMacro", "([\d.]+)"', src).group(1)
    got = details(exe)
    if got.get("ProductName") != "GlassMacro":
        fail(f"ProductName is {got.get('ProductName')!r}, not 'GlassMacro'")
    for key in ("ProductVersion", "FileVersion"):
        if got.get(key) != want:
            fail(f"{key} is {got.get(key)!r} but APP_VER is {want!r} "
                 "(change version_info.txt too)")
    print(f"PASS  GlassMacro {want}, the same in the code and in the exe", flush=True)


def check_opens(exe):
    box = tempfile.mkdtemp(prefix="glass_check_")
    for name in ("LOCALAPPDATA", "TEMP", "TMP"):    # the exe inherits these
        os.environ[name] = box
    os.environ["GLASSMACRO_NO_SEND"] = "1"
    name = f"glass_check_{os.getpid()}"
    desk = u32.CreateDesktopW(name, None, None, 0, 0x10000000, None)
    if not desk:
        fail(f"no hidden desktop (Windows error {ctypes.get_last_error()})")
    job = k32.CreateJobObjectW(None, None)
    si, pi = STARTUPINFO(), PROCESS_INFORMATION()
    si.cb, si.lpDesktop = ctypes.sizeof(si), name
    try:
        if not k32.CreateProcessW(exe, None, None, None, False, CREATE_SUSPENDED,
                                  None, box, ctypes.byref(si), ctypes.byref(pi)):
            fail(f"Windows wouldn't start it (error {ctypes.get_last_error()})")
        if not k32.AssignProcessToJobObject(job, pi.hProcess):
            k32.TerminateProcess(pi.hProcess, 1)
            fail(f"couldn't watch it (Windows error {ctypes.get_last_error()})")
        k32.ResumeThread(pi.hThread)
        t0, opened = time.time(), None
        while True:
            ended = k32.WaitForSingleObject(pi.hProcess, 300) == 0
            now = titles(desk)
            # PyInstaller's own message when the app crashes
            bad = [t for t in now if "exception" in t.lower() or "error" in t.lower()]
            if bad:
                fail(f"it opened with an error window: {bad}")
            if ended:
                fail(f"it closed by itself after {time.time() - t0:.0f} s")
            if opened is None and app_windows(desk):
                opened = time.time()
                print(f"PASS  its window opened after {opened - t0:.1f} s", flush=True)
            if opened and time.time() - opened > STAY_OPEN:
                print(f"PASS  still running {STAY_OPEN} s later (windows: {now})", flush=True)
                for hwnd in app_windows(desk):
                    u32.PostMessageW(hwnd, 0x0010, 0, 0)            # WM_CLOSE
                if k32.WaitForSingleObject(pi.hProcess, CLOSE_WITHIN * 1000):
                    fail(f"it didn't end within {CLOSE_WITHIN} s of closing it")
                print("PASS  it closes by itself", flush=True)
                return
            if opened is None and time.time() - t0 > OPEN_WITHIN:
                fail(f"no GlassMacro window after {OPEN_WITHIN} s (windows: {now})")
    finally:
        k32.TerminateJobObject(job, 0)
        time.sleep(1)
        u32.CloseDesktop(desk)
        shutil.rmtree(box, ignore_errors=True)


if __name__ == "__main__":
    path = os.path.abspath(sys.argv[1])
    print(f"{path}\n{os.path.getsize(path):,} bytes", flush=True)
    check_version(path)
    check_opens(path)
    print("all passed")
