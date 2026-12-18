"""Check the self-updater on throwaway folders - offline, nothing real touched.

    python test_auto_update.py

Downloads come from local files (file:// URLs), the "app folder" is a temp
folder, and the pop-up, the hand-over process and closing the app are faked.
Sandboxed: LOCALAPPDATA points at a temp folder before import.
"""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request
import zipfile

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_auto_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
import tests_guard                                           # noqa: E402
tests_guard.start()                     # never let a test window keep the keyboard
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import keyboard                                              # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None                   # never arm F8
import glassmacro as G                                       # noqa: E402

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
G.latest_release = lambda *a, **k: None                      # no network
REAL_URLOPEN = urllib.request.urlopen
WORK = tempfile.mkdtemp(prefix="glass_auto_work_")
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


def fake_api(answer):
    def urlopen(req, timeout=None):
        return io.BytesIO(json.dumps(answer).encode())
    urllib.request.urlopen = urlopen


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


# ---- reading the release -------------------------------------------------
good = {"tag_name": "v9.9.9",
        "html_url": "https://github.com/Ariliux/GlassMacro/releases/tag/v9.9.9",
        "assets": [{"name": "GlassMacro-v9.9.9.zip",
                    "browser_download_url": G.ASSET_PREFIX + "v9.9.9/GlassMacro-v9.9.9.zip",
                    "digest": "sha256:" + "ab" * 32}]}
fake_api(good)
info = G.release_info()
check(info["version"] == "9.9.9" and info["zip"].endswith("GlassMacro-v9.9.9.zip")
      and info["sha256"] == "ab" * 32, "the release's zip and fingerprint are read")
for tweak, why in (
        ({"browser_download_url": "https://evil.example/GlassMacro-v9.9.9.zip"},
         "a zip hosted anywhere but this repo"),
        ({"digest": None}, "a zip with no fingerprint"),
        ({"name": "GlassMacro-v9.9.9.exe"}, "something that isn't the app zip")):
    bad = json.loads(json.dumps(good))
    bad["assets"][0].update(tweak)
    fake_api(bad)
    i = G.release_info()
    check(i is not None and i["zip"] is None,
          f"{why} is never used for an auto-update")
# ---- 1.2.2: the exe itself is an update source -------------------------------
both = json.loads(json.dumps(good))
both["assets"].insert(0, {"name": "GlassMacro.exe",
                          "browser_download_url": G.ASSET_PREFIX + "v9.9.9/GlassMacro.exe",
                          "digest": "sha256:" + "cd" * 32})
fake_api(both)
info = G.release_info()
check(info["exe"].endswith("/GlassMacro.exe") and info["exe_sha256"] == "cd" * 32
      and info["zip"].endswith(".zip") and info["sha256"] == "ab" * 32,
      "1.2.2: the release's exe AND zip are read, each with its own fingerprint")
check([k for k, _u, _s in G.update_sources(info)] == ["exe", "zip"],
      "1.2.2: the exe is tried first, the zip second")
check([k for k, _u, _s in G.update_sources(dict(info, exe=None))] == ["zip"]
      and G.update_sources({"exe": None, "zip": None}) == []
      and G.update_sources(None) == [],
      "1.2.2: no exe -> the zip; neither -> nothing (the release page instead)")
for tweak, why in (
        ({"browser_download_url": "https://evil.example/GlassMacro.exe"},
         "an exe hosted anywhere but this repo"),
        ({"digest": None}, "an exe with no fingerprint"),
        ({"digest": "md5:" + "cd" * 16}, "an exe with a non-sha256 fingerprint"),
        ({"name": "GlassMacroSetup.exe"}, "an exe with another name")):
    bad = json.loads(json.dumps(both))
    bad["assets"][0].update(tweak)
    fake_api(bad)
    i = G.release_info()
    check(i is not None and i["exe"] is None and i["zip"] is not None,
          f"1.2.2: {why} is never used for an auto-update")
exe_only = json.loads(json.dumps(both))
exe_only["assets"] = exe_only["assets"][:1]
fake_api(exe_only)
info = G.release_info()
check(info["exe"] and info["zip"] is None and len(G.update_sources(info)) == 1,
      "1.2.2: a release with ONLY the exe still updates (the zip can go later)")

# ---- 1.3.1: the release notes come along, and one release can be read by tag
noted = dict(good, body="**Big one.**\r\n\r\nDownload **`GlassMacro.exe`** below.\r\n\r\n"
                        "### AI\r\n- **AI Pick Check:** reads your weapon\r\n"
                        "- See [the guide](https://example.com) and <a href=\"https://evil.example\">this</a>\r\n\r\n"
                        "### Which file to download\r\n- GlassMacro.exe\r\n\r\nFound a bug? Tell us")
asked_urls = []


def urlopen_noted(req, timeout=None):
    asked_urls.append(req.full_url)
    return io.BytesIO(json.dumps(noted).encode())


urllib.request.urlopen = urlopen_noted
info = G.release_info()
check(info["notes"].startswith("**Big one.**") and asked_urls[-1] == G.LATEST_API,
      "1.3.1: the newest release's notes are read with it (same one request)")
info = G.release_info(tag="1.3.1")
check(asked_urls[-1].endswith("/releases/tags/v1.3.1") and info["version"] == "9.9.9",
      "1.3.1: one release can be read by its tag (for 'what's new' after an update)")
text = G.notes_text(info["notes"])
check(text.splitlines()[0] == "Big one." and "\u2022 AI Pick Check: reads your weapon" in text
      and "AI" in text.splitlines() and "Download" not in text
      and "Which file" not in text and "Found a bug" not in text,
      f"1.3.1: the notes become plain text - headings, \u2022 bullets, no Markdown marks, "
      f"no download / bug-report lines")
check("<a" not in text and "the guide" in text and "example.com" not in text,
      "1.3.1: links lose their address, and no link from the notes can sneak into the pop-up")
long_notes = "### AI\n" + "\n".join(f"- line {i} " + "x" * 60 for i in range(40)) + "\n### App\n- y"
cut = G.notes_text(long_notes)
check(len(cut.splitlines()) <= G.NOTES_MAX_LINES + 1 and cut.endswith("\u2026")
      and len(cut) <= G.NOTES_MAX_CHARS + 2,
      f"1.3.1: long notes are cut to fit a screen ({len(cut.splitlines())} lines), ending in \u2026")
heady = "- a\n### Two\n" + "\n".join("- " + "z" * 90 for _ in range(30))
cut = G.notes_text(heady, max_lines=2)
check(cut.splitlines() == ["\u2022 a", "\u2026"],
      f"1.3.1: a cut never ends on a heading with nothing under it ({cut.splitlines()})")
check(G.notes_text("") == "" and G.notes_text(None) == ""
      and G.notes_text("### Which file to download\n- x") == "",
      "1.3.1: no notes -> nothing to show")
huge = dict(good, body="a" * 50000)
fake_api(huge)
check(len(G.release_info()["notes"]) == G.NOTES_READ_MAX, "1.3.1: huge notes are capped")
check(G._own_page("https://github.com/Ariliux/GlassMacro/releases/tag/v1.3.1")
      and not G._own_page("https://evil.example/x") and not G._own_page(None),
      "1.3.1: the pop-up's GitHub link only ever points at this repo")

urllib.request.urlopen = REAL_URLOPEN
G.release_info = lambda *a, **k: None   # the app's background check stays offline

# ---- downloading ---------------------------------------------------------
src_zip = os.path.join(WORK, "src.zip")
sha = make_zip(src_zip, {"GlassMacro/GlassMacro.exe": b"NEW-EXE",
                         "GlassMacro/_internal/new.txt": b"new"})
url = "file:///" + src_zip.replace("\\", "/")
dest = os.path.join(WORK, "dl.zip")
seen = []
check(G.download_update(url, sha, dest, lambda d, t: seen.append(d))
      and os.path.exists(dest) and seen, "a download with the right fingerprint is kept")
os.remove(dest)
check(not G.download_update(url, "00" * 32, dest) and not os.path.exists(dest)
      and not os.path.exists(dest + ".part"),
      "a download with the WRONG fingerprint is thrown away completely")

# ---- unpacking -----------------------------------------------------------
stage = os.path.join(WORK, "stage")
exe = G.stage_update(src_zip, stage)
check(exe and exe.endswith(os.path.join("GlassMacro", "GlassMacro.exe")),
      "a GlassMacro folder build unpacks and its exe is found")
evil = os.path.join(WORK, "evil.zip")
make_zip(evil, {"GlassMacro/GlassMacro.exe": b"x", "GlassMacro/_internal/a": b"x",
                "../../outside.txt": b"gotcha"})
check(G.stage_update(evil, os.path.join(WORK, "stage2")) is None
      and not os.path.exists(os.path.join(WORK, "outside.txt")),
      "a zip that tries to write outside its folder is refused")
half = os.path.join(WORK, "half.zip")
make_zip(half, {"GlassMacro/GlassMacro.exe": b"x"})
check(G.stage_update(half, os.path.join(WORK, "stage3")) is None,
      "a zip without the app's _internal folder is refused")

# ---- antivirus holding the fresh zip for a moment ------------------------
real_stage, naps, waits = G.stage_update, [], []
locked = [2]                                    # locked for the first 2 tries


def flaky_stage(zip_path, stage_dir):
    if locked[0]:
        locked[0] -= 1
        raise OSError(22, "Invalid argument", zip_path)
    return real_stage(zip_path, stage_dir)


G.stage_update = flaky_stage
try:
    exe = G.stage_update_patiently(src_zip, os.path.join(WORK, "stage4"),
                                   on_wait=waits.append, sleep=naps.append)
    check(exe and exe.endswith("GlassMacro.exe") and waits == [1, 2] and len(naps) == 2,
          "a zip locked by antivirus for a moment is waited for, then unpacked")
    locked[0] = 99
    try:
        G.stage_update_patiently(src_zip, os.path.join(WORK, "stage5"), tries=3,
                                 sleep=naps.append)
        check(False, "a zip that stays locked gives up in the end")
    except OSError:
        check(True, "a zip that stays locked gives up in the end")
    gone, naps[:] = os.path.join(WORK, "quarantined.zip"), []
    try:
        G.stage_update_patiently(gone, os.path.join(WORK, "stage6"), sleep=naps.append)
        check(False, "a zip that antivirus removed is not waited for")
    except OSError:
        check(naps == [], "a zip that antivirus removed is not waited for")
finally:
    G.stage_update = real_stage

# ---- swapping the files --------------------------------------------------
app_dir = os.path.join(WORK, "app")
os.makedirs(os.path.join(app_dir, "_internal"))
os.makedirs(os.path.join(app_dir, "backup"))
open(os.path.join(app_dir, "GlassMacro.exe"), "wb").write(b"OLD-EXE")
open(os.path.join(app_dir, "_internal", "old.txt"), "w").write("old")
open(os.path.join(app_dir, "backup", "keep.exe"), "w").write("keep")
check(G.swap_in_update(os.path.dirname(exe), app_dir),
      "the swap reports success")
check(open(os.path.join(app_dir, "GlassMacro.exe"), "rb").read() == b"NEW-EXE",
      "...the exe is the new one")
check(os.listdir(os.path.join(app_dir, "_internal")) == ["new.txt"],
      "..._internal is exactly the new one (no leftovers)")
check(open(os.path.join(app_dir, "backup", "keep.exe")).read() == "keep"
      and not os.path.exists(os.path.join(app_dir, "_internal.old")),
      "...anything else in the folder is untouched, and nothing is left aside")

broken_src = os.path.join(WORK, "broken")
os.makedirs(broken_src)
open(os.path.join(broken_src, "GlassMacro.exe"), "wb").write(b"X")
try:
    G.swap_in_update(broken_src, app_dir)            # no _internal: must fail
    raised = False
except Exception:
    raised = True
check(raised and os.listdir(os.path.join(app_dir, "_internal")) == ["new.txt"]
      and open(os.path.join(app_dir, "GlassMacro.exe"), "rb").read() == b"NEW-EXE",
      "a swap that fails half way puts everything back as it was")

# review fixes: copy first, switch last - nothing breaks part way
check(os.path.isfile(os.path.join(stage, "manifest.json"))
      and "GlassMacro.exe" in json.load(open(os.path.join(stage, "manifest.json"))),
      "unpacking writes the list of new files and sizes")
manifest = json.load(open(os.path.join(stage, "manifest.json")))
lying = dict(manifest)
lying[os.path.join("_internal", "missing.dll")] = 123
try:
    G.swap_in_update(os.path.dirname(exe), app_dir, lying)
    refused = False
except Exception:
    refused = True
check(refused and os.listdir(os.path.join(app_dir, "_internal")) == ["new.txt"]
      and not os.path.exists(os.path.join(app_dir, "_internal.new"))
      and not os.path.exists(os.path.join(app_dir, "GlassMacro.exe.new")),
      "an incomplete copy is refused, and the install is exactly as it was")
# the release zip: exe, _internal, README.txt and LICENSE.txt at the top
flat = os.path.join(WORK, "flat.zip")
make_zip(flat, {"GlassMacro.exe": b"NEW-EXE", "_internal/new.txt": b"new",
                "README.txt": b"how to use it", "LICENSE.txt": b"MIT"})
flat_stage = os.path.join(WORK, "stage_flat")
flat_exe = G.stage_update(flat, flat_stage)
flat_list = json.load(open(os.path.join(flat_stage, "manifest.json")))
check(flat_exe and "README.txt" in flat_list
      and G.swap_in_update(os.path.dirname(flat_exe), app_dir, flat_list)
      and open(os.path.join(app_dir, "GlassMacro.exe"), "rb").read() == b"NEW-EXE"
      and sorted(os.listdir(app_dir)) == ["GlassMacro.exe", "_internal", "backup"],
      "a download with a README/LICENSE next to the app still installs (just the app)")

# ---- one exe from 1.2.0: the update zip marks it (onefile.txt in _internal)
one_zip = os.path.join(WORK, "one.zip")
make_zip(one_zip, {"GlassMacro.exe": b"ONE-EXE", "_internal/onefile.txt": b"one file",
                   "README.txt": b"how to use it", "LICENSE.txt": b"MIT"})
one_stage = os.path.join(WORK, "stage_one")
one_exe = G.stage_update(one_zip, one_stage)              # what OLD versions do: must pass
one_list = json.load(open(os.path.join(one_stage, "manifest.json")))
check(one_exe and G.is_onefile_build(os.path.dirname(one_exe)),
      "a one-file update zip still unpacks the old way, and is seen as one file")
folder_app = os.path.join(WORK, "folder_app")
os.makedirs(os.path.join(folder_app, "_internal"))
open(os.path.join(folder_app, "GlassMacro.exe"), "wb").write(b"OLD-EXE")
open(os.path.join(folder_app, "_internal", "old.dll"), "wb").write(b"old")
open(os.path.join(folder_app, "_internal", G.OWN_MARK), "wb").close()
open(os.path.join(folder_app, "my notes.txt"), "w").write("keep")
check(G.swap_in_update(os.path.dirname(one_exe), folder_app, one_list)
      and sorted(os.listdir(folder_app)) == ["GlassMacro.exe", "my notes.txt"]
      and open(os.path.join(folder_app, "GlassMacro.exe"), "rb").read() == b"ONE-EXE",
      "a folder install becomes one exe: _internal retired, your files kept")
loose = os.path.join(WORK, "Downloads")
os.makedirs(loose)
open(os.path.join(loose, "GlassMacro.exe"), "wb").write(b"OLD-ONE")
open(os.path.join(loose, "other.zip"), "wb").write(b"not ours")
check(G.swap_in_update(os.path.dirname(one_exe), loose, one_list)
      and sorted(os.listdir(loose)) == ["GlassMacro.exe", "other.zip"]
      and open(os.path.join(loose, "GlassMacro.exe"), "rb").read() == b"ONE-EXE",
      "one exe updates to the next one exe, nothing else in the folder touched")
crowded = os.path.join(WORK, "Downloads2")                # another app's _internal there
os.makedirs(os.path.join(crowded, "_internal"))
open(os.path.join(crowded, "GlassMacro.exe"), "wb").write(b"OLD-ONE")
open(os.path.join(crowded, "_internal", "their.dll"), "wb").write(b"theirs")
check(G.swap_in_update(os.path.dirname(one_exe), crowded, one_list)
      and sorted(os.listdir(crowded)) == ["GlassMacro.exe", "_internal"]
      and os.listdir(os.path.join(crowded, "_internal")) == ["their.dll"]
      and open(os.path.join(crowded, "GlassMacro.exe"), "rb").read() == b"ONE-EXE",
      "one exe next to ANOTHER app's _internal: that folder is left alone")
# ---- 1.2.2: an exe download is staged like a one-file zip --------------------
NEW_ONE = b"MZ" + b"\x90" * 5000 + b"GLASS-1.2.2"
dl_exe = os.path.join(WORK, "GlassMacro-v9.9.9.exe")
open(dl_exe, "wb").write(NEW_ONE)
ex_stage = os.path.join(WORK, "stage_exe")
os.makedirs(os.path.join(ex_stage, "stale"))                 # an old staging leftover
st_exe = G.stage_exe_update(dl_exe, ex_stage)
ex_list = json.load(open(os.path.join(ex_stage, "manifest.json")))
check(st_exe == os.path.join(ex_stage, "GlassMacro", "GlassMacro.exe")
      and open(st_exe, "rb").read() == NEW_ONE
      and G.is_onefile_build(os.path.dirname(st_exe))
      and ex_list == {"GlassMacro.exe": len(NEW_ONE)}
      and not os.path.exists(os.path.join(ex_stage, "stale"))
      and os.path.exists(dl_exe),
      "1.2.2: the exe is staged as GlassMacro\\GlassMacro.exe + onefile mark + list "
      "(copied, the download left for the caller)")
junk = os.path.join(WORK, "junk.exe")
open(junk, "wb").write(b"<html>rate limited</html>")
check(G.stage_exe_update(junk, os.path.join(WORK, "stage_junk")) is None,
      "1.2.2: a download that isn't a Windows program is refused")
for label, dst, before, after in (
        ("a loose one exe (Downloads)", "dl_one", ["GlassMacro.exe", "other.zip"],
         ["GlassMacro.exe", "other.zip"]),
        ("a folder install", "dl_folder", ["GlassMacro.exe", "_internal", "notes.txt"],
         ["GlassMacro.exe", "notes.txt"])):
    d = os.path.join(WORK, dst)
    os.makedirs(d)
    for name in before:
        if name == "_internal":
            os.makedirs(os.path.join(d, "_internal"))
            open(os.path.join(d, "_internal", G.OWN_MARK), "wb").close()
            open(os.path.join(d, "_internal", "old.dll"), "wb").write(b"old")
        else:
            open(os.path.join(d, name), "wb").write(b"OLD")
    check(G.swap_in_update(os.path.dirname(st_exe), d, ex_list)
          and sorted(os.listdir(d)) == after
          and open(os.path.join(d, "GlassMacro.exe"), "rb").read() == NEW_ONE,
          f"1.2.2: an exe update installs over {label} - only the exe changes")
short = dict(ex_list, **{"GlassMacro.exe": len(NEW_ONE) + 1})
d = os.path.join(WORK, "dl_one")
try:
    G.swap_in_update(os.path.dirname(st_exe), d, short)
    refused = False
except Exception:
    refused = True
check(refused and open(os.path.join(d, "GlassMacro.exe"), "rb").read() == NEW_ONE
      and not os.path.exists(os.path.join(d, "GlassMacro.exe.new")),
      "1.2.2: a staged exe of the wrong size is refused, nothing changed")
locked, naps = [1], []
real_exe_stage = G.stage_exe_update


def flaky_exe(path, stage_dir):
    if locked[0]:
        locked[0] -= 1
        raise OSError(13, "Permission denied", path)
    return real_exe_stage(path, stage_dir)


p = G.stage_update_patiently(dl_exe, os.path.join(WORK, "stage_exe2"), sleep=naps.append,
                             stage=flaky_exe)
check(p and p.endswith("GlassMacro.exe") and len(naps) == 1,
      "1.2.2: an exe antivirus holds for a moment is waited for too")

held = open(os.path.join(app_dir, "_internal", "new.txt"))   # "in use"
result = G.swap_in_update(os.path.dirname(exe), app_dir, manifest, tries=2)
held.close()
check(result is False and os.listdir(os.path.join(app_dir, "_internal")) == ["new.txt"]
      and not os.path.exists(os.path.join(app_dir, "_internal.new"))
      and not os.path.exists(os.path.join(app_dir, "_internal.old")),
      "if a file is in use, the switch is called off and nothing is changed")

# ---- the pop-up and the hand-over ----------------------------------------
class FakePopup:
    answer = "yes"
    asked = []

    def __init__(self):
        self.last, self.open = 0.0, False

    def show(self, title, headline, details, settings_button=True, yes_no=False):
        FakePopup.asked.append((headline, yes_no))
        return FakePopup.answer


G.WarningPopup = FakePopup
# the update question is its own pop-up now - fake that one too, so the
# tests never open a real dialog
G.ask_to_update = lambda *a, **k: (
    FakePopup.asked.append(("An update is available", True)) or FakePopup.answer)
app = G.GlassMacro()
app.withdraw()
app.update()
queued = []
app._ui = lambda fn: queued.append(fn)


def drain(seconds=2.0):
    end = time.time() + seconds
    while time.time() < end:
        while queued:
            queued.pop(0)()
        app.update()
        time.sleep(0.02)


# review fix: an ordinary start never touches the staging folder - a hand-over
# could be running from it right now
staging = os.path.join(G.UPDATE_DIR, "new")
os.makedirs(staging, exist_ok=True)
threads = []
real_thread = G.threading.Thread
G.threading.Thread = lambda *a, **k: threads.append(k) or real_thread(target=lambda: None)
app._after_update()
G.threading.Thread = real_thread
check(not threads and os.path.isdir(staging),
      "a start that isn't right after an update leaves the update folder alone")

launched, closed = [], []
G.subprocess.Popen = lambda args, **k: launched.append(args)
app._close = lambda: closed.append(True)
info = {"version": "9.9.9", "page": G.RELEASES_URL, "zip": url, "sha256": sha}

app.running = True                                   # mid-run: never ask
app._show_update("9.9.9", G.RELEASES_URL, info=info)
drain(0.5)
check(not FakePopup.asked and app._update_pending,
      "during a run it does NOT ask - it waits")
app.running = False

FakePopup.answer = "no"
app._ask_update()
drain(0.8)
check(FakePopup.asked == [("An update is available", True)] and not launched,
      "after the run it asks 'An update is available' with Yes/No - and No does nothing")

# review finding: a warning pop-up already on screen must not cancel the
# update question for good - it asks once that pop-up is gone
FakePopup.asked.clear()
app._update_asked = False
app._popup.open = True
app._ask_update()
drain(0.3)
check(not FakePopup.asked and not app._update_asked,
      "while another pop-up is up, the update question waits (not cancelled)")
app._popup.open = False
drain(3.5)
check(FakePopup.asked == [("An update is available", True)],
      "...and asks once that pop-up has gone")

# review finding: Yes clicked after a run was started is kept, not lost
started = []
app._start_update = lambda: started.append(True)
app.running = True
app._update_answer("yes")
check(not started and app._update_yes_pending,
      "a Yes during a run is remembered, not thrown away")
app.running = False
app._was_running = True                              # the run just stopped
drain(2.5)
check(started == [True], "...and the update starts as soon as the run stops")
del app._start_update                                # back to the real method

FakePopup.answer = "yes"
sys.frozen = True                                    # pretend to be the built app
G.sys.executable = os.path.join(app_dir, "GlassMacro.exe")
app._open_update()                                   # the header link asks again
drain(4)
ok = (launched and launched[0][1] == "--finish-update"
      and launched[0][2] == app_dir and launched[0][4] == G.APP_VER
      and os.path.isfile(launched[0][0]) and closed)
check(ok, f"Yes downloads, unpacks, starts the hand-over and closes ({launched})")

# 1.2.2: with an exe on the release, THAT is what gets downloaded and handed over
exe_url = "file:///" + dl_exe.replace("\\", "/")
exe_sha = hashlib.sha256(NEW_ONE).hexdigest()
logged = []
real_log = app.log
app.log = lambda m: logged.append(str(m)) or real_log(m)


def run_update(info, wait=4):
    launched.clear()
    closed.clear()
    app._updating = False
    app._update_info = info
    app._start_update()
    drain(wait)


run_update({"version": "9.9.10", "page": G.RELEASES_URL, "zip": url, "sha256": sha,
            "exe": exe_url, "exe_sha256": exe_sha})
staged = launched[0][0] if launched else ""
check(launched and launched[0][1] == "--finish-update" and closed
      and open(staged, "rb").read() == NEW_ONE
      and G.is_onefile_build(os.path.dirname(staged))
      and not os.path.exists(os.path.join(G.UPDATE_DIR, "GlassMacro-v9.9.10.exe")),
      "1.2.2: Yes downloads the EXE (not the zip), stages it, hands over, tidies the download")
run_update({"version": "9.9.11", "page": G.RELEASES_URL, "zip": url, "sha256": sha,
            "exe": exe_url, "exe_sha256": "00" * 32})
staged = launched[0][0] if launched else ""
check(launched and closed and open(staged, "rb").read() == b"NEW-EXE"
      and any("exe download didn't arrive" in m for m in logged),
      "1.2.2: an exe download that fails its fingerprint falls back to the zip")
opened = []
app._open_release_page = lambda: opened.append(True)
run_update({"version": "9.9.12", "page": G.RELEASES_URL, "zip": url, "sha256": "00" * 32,
            "exe": exe_url, "exe_sha256": "00" * 32})
check(not launched and not closed and opened,
      "1.2.2: both downloads bad -> nothing installed, the release page opens instead")
opened.clear()
run_update({"version": "9.9.13", "page": G.RELEASES_URL, "zip": None, "sha256": None,
            "exe": None, "exe_sha256": None}, wait=0.5)
check(not launched and opened, "1.2.2: a release with neither file -> the release page")
# ---- 1.3.1: the update pop-up shows the notes; "what's new" after updating ----
asked = []
real_ask = G.ask_to_update
G.ask_to_update = lambda *a, **k: asked.append(a) or "no"
app._update_info = {"version": "9.9.20", "page": G.RELEASES_URL,
                    "notes": "### AI\n- **Faster** picks", "zip": None, "sha256": None}
app._update_asked = False
app._updating = False
app.running = False
app._ask_update()
end = time.time() + 3
while not asked and time.time() < end:
    drain(0.1)
drain(0.3)
check(asked and asked[0][0] == "9.9.20" and asked[0][1] == "AI\n\u2022 Faster picks"
      and asked[0][2] == G.RELEASES_URL,
      f"1.3.1: the update pop-up gets the version's notes as plain text ({asked[:1]})")
G.ask_to_update = real_ask

shown, tags = [], []
real_show, real_info = G.show_whats_new, G.release_info
G.show_whats_new = lambda v, n, page=None, **k: shown.append((v, n, page)) or "ok"
G.release_info = lambda *a, **k: tags.append(k.get("tag")) or {
    "version": G.APP_VER, "page": G.RELEASES_URL, "notes": "### App\n- **New** pop-up"}


def updated_start(running=False, old="1.3.0", popup_open=False, wait=1.0, during=None):
    shown.clear()
    os.makedirs(G.UPDATE_DIR, exist_ok=True)
    with open(os.path.join(G.UPDATE_DIR, "updated.txt"), "w", encoding="utf-8") as fh:
        fh.write(old)
    app.running = running
    if not hasattr(app, "_popup"):
        app._popup = G.WarningPopup()
    app._popup.open = popup_open
    app._after_update()
    if during:
        drain(0.4)
        during()
    drain(wait)
    app.running = False
    app._popup.open = False


updated_start()
check(shown == [(G.APP_VER, "APP\n\u2022 New pop-up", G.RELEASES_URL)]
      and tags[-1] == G.APP_VER,
      f"1.3.1: the first start after an update shows what's new in v{G.APP_VER}, read by its tag")
updated_start()
check(len(shown) == 1, "...and it is checked per update (the flag file), not every start")
app._after_update()
drain(0.5)
check(len(shown) == 1, "...a normal start after that shows nothing")
G.WHATS_NEW_WAIT = 0.6
updated_start(popup_open=True)
check(not shown, "1.3.1: while another pop-up stays up, what's new waits (then gives up)")
G.WHATS_NEW_WAIT = 5.0
updated_start(popup_open=True, wait=1.5,
              during=lambda: setattr(app._popup, "open", False))
check(len(shown) == 1, "...and shows right after the other pop-up (the screen check) closes")
G.WHATS_NEW_WAIT = 60.0
updated_start(running=True)
check(not shown, "1.3.1: a run already going is never interrupted by what's new")
updated_start(old="1.3.1")
check(not shown, "1.3.1: coming from 1.3.1 or newer (whose pop-up showed the notes) "
                 "it isn't shown twice")
updated_start(old="garbage")
check(len(shown) == 1, "...an unreadable old version still gets it")
n_tags = len(tags)
app.settings["check_updates"] = False
updated_start()
app.settings["check_updates"] = True
check(not shown and len(tags) == n_tags,
      "1.3.1: update checks turned off -> what's new doesn't even contact GitHub")
G.release_info = lambda *a, **k: None
updated_start()
check(not shown, "1.3.1: no network / no notes -> no pop-up, nothing else changes")
G.show_whats_new, G.release_info = real_show, lambda *a, **k: None

del sys.frozen
app.destroy()
shutil.rmtree(WORK, ignore_errors=True)

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
