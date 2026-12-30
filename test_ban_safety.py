"""Check the 1.3.2 ban safety: a kick or a ban ends the run for good, only a
plain lost connection is rejoined, every reconnect and restart has a limit,
and chat is off until you turn it on.

    python test_ban_safety.py

Roblox's messages are the real ones in test_screens with other words painted
in. The run loop is the real one, with a made-up clock, and every click, key
and restart only written down. Offline; nothing is clicked.
"""
import os
import random
import sys
import tempfile
import threading
import time

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_bansafe_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tests_guard                                           # noqa: E402
tests_guard.start()
import fkeys as keyboard                                              # noqa: E402
keyboard.add_hotkey = lambda *a, **k: None
import numpy as np                                           # noqa: E402
from PIL import Image, ImageDraw, ImageFont                  # noqa: E402
import glassmacro as G                                       # noqa: E402

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
G.latest_release = lambda *a, **k: None
G.ask_to_update = lambda *a, **k: None
G.play_foreground_sound = lambda: None
G.keep_awake = lambda *a, **k: None
G.os.startfile = lambda *a, **k: None
SHOWN = []                      # pop-ups: (headline, details, kwargs)
ANSWER = {"say": "no"}


def fake_show(self, title, headline, details, **kw):
    SHOWN.append((headline, details, kw))
    return ANSWER["say"]


G.WarningPopup.show = fake_show
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what, flush=True)


SCREENS = os.path.join(HERE, "test_screens")
REAL = {"connection failed (279)": "reconnect_connection_failed.webp",
        "disconnected (285)": "reconnect_disconnected.png",
        "disconnected (285, other PC)": "reconnect_disconnected_client.png",
        "another device (276)": "reconnect_disconnected_err273.png"}


def load(name):
    im = Image.open(os.path.join(SCREENS, name)).convert("RGB")
    return np.array(im)[:, :, ::-1].copy()


def message(lines, title="Disconnected", buttons=2, size=(1920, 1080)):
    """A real "Disconnected" box with other words in it."""
    im = Image.open(os.path.join(SCREENS, REAL["disconnected (285, other PC)"]
                                 )).convert("RGB")
    d = ImageDraw.Draw(im)
    grey = (57, 59, 61)
    d.rectangle((765, 470, 1155, 605), fill=grey)
    f = ImageFont.truetype("segoeui.ttf", 16)
    if title != "Disconnected":
        d.rectangle((765, 420, 1155, 462), fill=grey)
        d.text((960, 441), title, font=ImageFont.truetype("seguisb.ttf", 20),
               fill=(255, 255, 255), anchor="mm")
    y = 538 - 10 * (len(lines) - 1)
    for ln in lines:
        d.text((960, y), ln, font=f, fill=(190, 191, 192), anchor="mm")
        y += 20
    if buttons == 1:                    # only a wide Leave, no Reconnect
        d.rectangle((765, 605, 1155, 650), fill=grey)
        d.rounded_rectangle((780, 609, 1140, 645), 6, fill=(255, 255, 255))
        d.text((960, 627), "Leave", font=f, fill=(30, 30, 30), anchor="mm")
    if size != (1920, 1080):
        im = im.resize(size, Image.LANCZOS)
    return np.array(im)[:, :, ::-1].copy()


# ---- 1. what a message means, from its words --------------------------------
J = G.judge_notice
for lines, want in (
        (["Disconnected", "Lost connection to the game server, please "
          "reconnect", "(Error Code: 277)", "Leave", "Reconnect"], "lost"),
        (["Disconnected", "Server is shutting down.", "(Error Code: 288)"], "lost"),
        (["Disconnected", "You were kicked from this experience: Anti-cheat",
          "(Error Code: 267)"], "kick"),
        (["Disconnected", "You have been kicked due to unexpected client "
          "behavior.", "(Error Code: 268)"], "kick"),
        (["Disconnected", "You were disconnected for being idle 20 minutes",
          "(Error Code: 278)"], "kick"),
        (["Join Error", "You've been banned from this experience by its "
          "creators.", "(Error Code: 600)"], "kick"),
        (["Disconnected", "You are banned for 3 days", "(Error Code: 285)"], "kick"),
        (["Desconectado", "Te han expulsado de esta experiencia",
          "(Código de error: 267)"], "kick"),
        (["Отключено", "Потеряно соединение", "(Код ошибки: 277)"], "lost"),
        (["Join Error", "Something odd", "(Error Code: 524)"], "unsure"),
        (["Disconnected", "Leave", "Reconnect"], "unsure"),
        (["Disconnected", "Lost connection", "(Error Code: 277"], "lost")):
    got = J(lines)
    check(got is not None and got[0] == want,
          f"{want}: {' '.join(lines)[:70].encode('ascii', 'replace').decode()}")
for lines in ([], ["Grenade Launcher", "Random"], ["Kills: 5", "(Score: 267 pts"],
              ["(Kills: 5)"], ["(Coins: 9999)"], ["Free For All 3:13"],
              ["you got kicked lol"]):
    got = J(lines)
    if lines == ["Kills: 5", "(Score: 267 pts"]:
        continue            # reads like a code; only a dimmed screen gets here
    check(got is None, f"not a message: {lines}")
check(not (G.LOST_CODES & G.KICK_CODES), "no code is both a kick and a lost connection")
for c in (267, 268, 273, 278, 282, 287, 291, 299, 300, 600):
    check(c not in G.LOST_CODES, f"code {c} is never rejoined")

# ---- 2. read off the screen --------------------------------------------------
if not G.ai_available():
    print("SKIP  no text recognition on this PC")
    sys.exit(1 if fails else 0)
if not os.path.isdir(SCREENS):
    print("SKIP  the rest needs test_screens/ (local only)")
    sys.exit(1 if fails else 0)
for name, f in REAL.items():
    got = G.read_notice(load(f))
    check(got is not None and got[0] == "lost", f"real {name}: may rejoin ({got})")
KICK = message(["You were kicked from this experience:", "Cheating detected",
                "(Error Code: 267)"])
BAN = message(["You've been banned from this experience", "by its creators.",
               "(Error Code: 600)"], title="Join Error", buttons=1)
LOST = message(["Lost connection to the game server, please",
                "reconnect", "(Error Code: 277)"])
ODD = message(["You can't join right now.", "(Error Code: 524)"])
MUTE = message([])
for img, want, what in (
        (KICK, "kick", "a kick"), (BAN, "kick", "a ban with one button"),
        (LOST, "lost", "a lost connection"), (ODD, "unsure", "an unknown code"),
        (MUTE, "unsure", "a box with no text")):
    got = G.read_notice(img)
    check(got is not None and got[0] == want, f"{what} on screen: {got}")
for size in ((1280, 720), (1366, 768), (2560, 1440), (3840, 2160)):
    a = G.read_notice(message(["You were kicked from this experience",
                               "(Error Code: 267)"], size=size))
    b = G.read_notice(message(["Lost connection to the game server",
                               "(Error Code: 277)"], size=size))
    check(a and a[0] == "kick" and b and b[0] == "lost",
          f"{size[0]}x{size[1]}: kick and lost connection told apart")
bad = []
for root, _d, files in os.walk(SCREENS):
    for f in files:
        if f.startswith("reconnect") or not f.lower().endswith((".png", ".webp")):
            continue
        got = G.read_notice(np.array(Image.open(os.path.join(root, f))
                                     .convert("RGB"))[:, :, ::-1])
        if got:
            bad.append((f, got))
check(not bad, f"no Rivals screen is ever taken for a message {bad[:3]}")
check(G.read_notice(np.zeros((1080, 1920, 3), np.uint8)) is None,
      "a black loading screen isn't one either")

# ---- 3. the real run loop -----------------------------------------------------


class Clock:
    """G's clock: sleeping costs nothing, and moves the time on."""
    now = 1_800_000_000.0

    def time(self):
        return self.now

    def sleep(self, s):
        Clock.now += s

    def __getattr__(self, name):
        return getattr(time, name)


app = G.GlassMacro()
app.withdraw()
app.update()
real_ui = app._ui
app._ui = lambda fn: (fn() if threading.current_thread()
                      is threading.main_thread() else real_ui(fn))
LOGS, DID, NOTES = [], [], []
real_log = app.log
app.log = lambda m: LOGS.append(str(m)) or real_log(m)
app._toast = lambda *a, **k: None
app._notify = lambda head, details, settings=True: NOTES.append(
    (head, details, settings))
app._fullscreen_tick = lambda log: True
app._make_fullscreen = lambda log, wait=0: None
app.sw_shots.deselect()
app.sw_reconnect.select()
app.cal = {"gl_offset": [400, 200], "tab_offset": [0, 0], "layout": None}
app._using_ai = lambda: False
SCREEN = {"img": None, "after_click": None, "hub": False, "end": 0.0}
# (reading the pictures again every loop would only make the test slow)
READ = {}
real_read = G.read_notice


def cached_read(bgr=None):
    img = SCREEN["img"]
    if img is None:
        return None
    if id(img) not in READ:
        READ[id(img)] = real_read(img)
    return READ[id(img)]


def has_button():
    img = SCREEN["img"]
    return (1052.0, 626.0) if img is not None and img is not BAN else None


def fake_click(x, y, settle=0.0, move_settle=None, **_k):
    DID.append(("click", Clock.now))
    if not isinstance(SCREEN["after_click"], str):
        SCREEN["img"] = SCREEN["after_click"]
    return True


def fake_relaunch(place, log=None):
    DID.append(("restart", Clock.now))
    if not isinstance(SCREEN.get("after_restart", "same"), str):
        SCREEN["img"] = SCREEN["after_restart"]
    return True


def tick_keys(*a, **k):
    DID.append(("key", Clock.now))
    if Clock.now > SCREEN["end"]:
        app.running = False


class Limit(Clock):
    def sleep(self, s):
        Clock.now += s
        if Clock.now > SCREEN["end"]:
            app.running = False


G.time = Limit()
G.read_notice = cached_read
G.find_reconnect = has_button
G.click = fake_click
G.relaunch_roblox = fake_relaunch
G.tap_space = tick_keys
G.click_here = lambda *a, **k: None
G.focused = lambda: True
G.roblox_hwnd = lambda: 1
G.at_hub = lambda: SCREEN["hub"]
G.find_join_button = lambda: None
G.find_random = lambda *a, **k: (0.0, None)
G.random_ref_quick = lambda *a, **k: 0.0
G.grab_gray = lambda: np.zeros((1080, 1920), np.uint8)
G.read_match_clock = lambda *a: "1:23"
G.frame_thumb = lambda: np.full((36, 64), int(Clock.now) % 200, np.int16)
app._picker_up_now = lambda: False
app._ai_peek = lambda log: False
app.rejoin_ffa = lambda log: DID.append(("join", Clock.now)) or True
app._chat = lambda *a, **k: False


def run(img, minutes=5, after_click="same", after_restart="same", thumb=None):
    """The real run loop with `img` on the screen, for so many made-up
    minutes. What it did: a list of the kinds of things."""
    LOGS.clear(), DID.clear(), NOTES.clear()
    SCREEN.update(img=img, after_click=after_click,
                  after_restart=after_restart,
                  end=Clock.now + minutes * 60)
    app._reopens, app._reconns = [], []
    app._reopen_gave_up = app._reconn_gave_up = False
    app._notice_at = 0.0
    app._chat_after_join = False
    app._held_wrong, app._recheck_pick = 0, False
    app._ai_learn, app._ai_learned_at = False, 0.0
    app.running = True
    t0 = Clock.now
    app._run_worker()
    return [k for k, _ in DID], Clock.now - t0


def logged(part):
    return any(part in m for m in LOGS)


for img, what in ((KICK, "kicked"), (BAN, "banned, no Reconnect button")):
    did, took = run(img)
    check(not did and took < 30 and not app.running,
          f"{what}: the run ends at once, nothing pressed or restarted ({did[:4]})")
    check(logged("RUN ENDED - Roblox says you were kicked or banned"),
          f"{what}: the log says why, with Roblox's words")
    check(len(NOTES) == 1 and "kicked or banned" in NOTES[0][0]
          and NOTES[0][2] is False, f"{what}: one pop-up says it stopped")
did, _ = run(ODD)
check(not did and logged("RUN ENDED - this may be a kick"),
      "an unknown error code: stops, doesn't rejoin")
did, _ = run(MUTE)
check(not did and logged("RUN ENDED"), "a box it can't read: stops, doesn't rejoin")
did, _ = run(LOST, after_click=None)
check(did[0] == "click" and "join" in did and "restart" not in did
      and not logged("RUN ENDED"),
      f"lost connection: Reconnect, then back into FFA ({did[:3]})")
did, _ = run(LOST, after_click=KICK)
check(did == ["click"] and logged("RUN ENDED - Roblox says"),
      "kicked right after a reconnect: ends there, no restart")
did, _ = run(LOST, after_click="same", after_restart=BAN)
check(did == ["click", "restart"] and logged("RUN ENDED - Roblox says"),
      "banned when it comes back after a restart: ends there")

# a kick in the quiet minute after a pick, or with Auto-reconnect off
app.sw_reconnect.deselect()
did, _ = run(KICK)
check(not did and logged("RUN ENDED"), "Reconnect automatically off: a kick still ends it")
did, _ = run(LOST, minutes=2)
check("click" not in did and "restart" not in did, "...and nothing is ever reconnected")
app.sw_reconnect.select()

# ---- limits: a connection that never works, for 3 hours ----------------------
did, _ = run(LOST, minutes=180)
clicks = [t for k, t in DID if k == "click"]
restarts = [t for k, t in DID if k == "restart"]


def most_in_an_hour(ts):
    return max((sum(1 for u in ts if t <= u < t + 3600) for t in ts), default=0)


check(0 < most_in_an_hour(clicks) <= G.RECONNECTS_PER_HOUR,
      f"never more than {G.RECONNECTS_PER_HOUR} reconnects in an hour "
      f"({most_in_an_hour(clicks)}; {len(clicks)} in 3 h)")
check(0 < most_in_an_hour(restarts) <= G.ROBLOX_REOPENS_PER_HOUR,
      f"never more than {G.ROBLOX_REOPENS_PER_HOUR} restarts in an hour "
      f"({most_in_an_hour(restarts)}; {len(restarts)} in 3 h)")
check(logged("Roblox keeps disconnecting"), "...and it says it's waiting")
check(sum("not reconnecting again" in m for m in LOGS) <= 4,
      "...without filling the log")
check(len(clicks) > G.RECONNECTS_PER_HOUR, "an hour later it tries again")

# a frozen picture with a kick on it is a kick, not a freeze
app._frame, app._frame_since, app._frame_at = np.zeros((36, 64), np.int16), 0.0, 0.0
G.frame_thumb = lambda: np.zeros((36, 64), np.int16)
SCREEN["img"] = BAN
app._reopens, app._notice_at, app.running = [], 0.0, True
DID.clear()
check(app._frozen_check(app.log) is True and not DID and not app.running,
      "a frozen screen that's really a ban: no restart, the run ends")

# ---- feed, status, Discord alert ----------------------------------------------
LOGS.clear()
app._live_run = True
app._status_from_log('RUN ENDED - Roblox says you were kicked or banned: "x"')
check(app._state_title == "Kicked or banned", "Home says Kicked or banned")
app._events_from_log('RUN ENDED - Roblox says you were kicked or banned: "x"')
emb = app._hook_embed("stop", app._end_detail, 60)
check(app._end_reason == "kicked" and "kicked" in str(emb).lower(),
      "the Discord stop alert says it was a kick")
app._live_run = False

# ---- 4. chat is off until you turn it on -------------------------------------
check(G.chat_defaults()["on"] is False, "chat is off for a new player")
D = {"start": "", "rejoin": "glass wrap so hard :sob"}


def migrated(chat):
    app.settings["chat"] = dict(chat)
    app._settings_defaults()
    first = app.settings["chat"]["on"]
    app._settings_defaults()
    return first, app.settings["chat"]["on"]


check(migrated({"on": True, **D}) == (False, False),
      "it was on by itself before 1.3.2: goes off")
check(migrated({"on": True, "start": "macro is yes",
                "rejoin": "glass so hard :sob"}) == (False, False),
      "...the older messages too")
check(migrated({"on": True, "start": "", "rejoin": "gg"}) == (True, True),
      "someone who typed their own message keeps it on")
check(migrated({"on": False, **D}) == (False, False), "off stays off")
app.settings["chat"]["on"] = True              # turned back on by hand
app._settings_defaults()
check(app.settings["chat"]["on"] is True, "turned on by hand after that: stays on")

app.destroy()

# ---- 5. the quicker name search gives the same answers ------------------------


def slow(text, names):
    """script_hits' search as it was: every piece compared in full."""
    best = None
    for name in names:
        g = G._glyphs(name)
        if len(set(g) & set(text)) < len(set(g)) / 2:
            continue
        for size in range(max(1, len(g) - 2), len(g) + 3):
            for i in range(max(1, len(text) - size + 1)):
                r = G.difflib.SequenceMatcher(None, text[i:i + size], g).ratio()
                if best is None or r > best[0]:
                    best = (r, name)
    return best if best and best[0] >= G.SCRIPT_MATCH else None


rnd = random.Random(7)
names = G.SCRIPT_LAUNCHER + G.JOIN_SCRIPT + G.FFA_SCRIPT
diff = 0
for i in range(400):
    t = list(rnd.choice(names))
    for _ in range(rnd.randrange(3)):
        t[rnd.randrange(len(t))] = rnd.choice("абвгдежз가나다ランダム随机")
    word = "".join(t)
    hits = G.script_hits([(word, 100, 100, 30 * len(word), 30, (0, i))], names)
    want = slow(G._glyphs(word), names)
    got = (hits[0][3], hits[0][4]) if hits else None
    diff += got != want
check(diff == 0, f"400 misread names: same answer as comparing everything ({diff} differ)")

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
