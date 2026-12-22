"""Check the AI in every language Roblox comes in (1.3.2): Free For All,
"Teleporting", "Join this game!" and the hub's Play button read in other
languages, and the plain grenade never passing for the launcher.

    python test_languages_132.py

The text readers are played by lists of the words they would give, on blank
pictures. Offline; nothing is clicked.
"""
import os
import sys
import tempfile

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="glass_lang132_")
os.environ["GLASSMACRO_NO_SEND"] = "1"                         # never post to Discord
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np                                           # noqa: E402
import glassmacro as G                                       # noqa: E402

assert G.DATA_DIR.startswith(os.environ["LOCALAPPDATA"]), G.DATA_DIR
fails = 0


def check(ok, what):
    global fails
    fails += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


BLANK = np.zeros((1080, 1920, 3), np.uint8)


_LINES = [0]


def line(text, cx, cy, h, key=None, gap=0.35):
    """The words of `text` as a reader gives them, centred on (cx, cy), on a
    line of their own."""
    _LINES[0] += 1
    key = key or (170, _LINES[0])
    ws = text.split()
    cw = 0.55 * h
    widths = [len(w) * cw for w in ws]
    total = sum(widths) + gap * h * (len(ws) - 1)
    x = cx - total / 2
    out = []
    for w, ww in zip(ws, widths):
        out.append((w, x, cy - h / 2, ww, h, key))
        x += ww + gap * h
    return out


def with_reader(main, more=None, engines=()):
    """Play the readers: `main` for this PC's main reader, `more` for its
    readers of languages not in Latin letters."""
    G.read_words = lambda bgr, passes=G.AUTO_PASSES, eng=None, tag=None: (
        list(main) if eng is None else list(more or []))
    G.ocr_engines_more = lambda: list(engines)
    G.ocr_engine = lambda: object()


real = (G.read_words, G.ocr_engines_more, G.ocr_engine)

# ---- Free For All in other languages
for text, lang in (("Todos contra todos", "Spanish"),
                   ("Jeder gegen jeden", "German"),
                   ("Chacun pour soi", "French"),
                   ("Każdy na każdego", "Polish"),
                   ("Kaikki kaikkia vastaan", "Finnish"),
                   ("Herkes herkese karşı", "Turkish")):
    with_reader(line(text, 960, 600, 60) + line("Duels", 960, 300, 60))
    got = G.find_ffa_title(BLANK)
    check(got is not None and abs(got[0] - 960) < 30 and abs(got[1] - 600) < 5,
          f"Free For All read in {lang} ({text!r}) -> {got}")
with_reader(line("Free For All", 960, 600, 60))
check(G.find_ffa_title(BLANK) is not None, "English Free For All still read")
with_reader(line("todos contra todos", 200, 60, 12))
check(G.find_ffa_title(BLANK) is None,
      "the same words small in chat never count as the tile")
with_reader([], line("Каждый сам за себя", 960, 600, 60, key=((170, "ru"), 0)),
            engines=[("ru", object())])
check(G.find_ffa_title(BLANK) is not None,
      "Free For All read in Russian with the Russian reader")

# ---- after Free For All: Teleporting / Join this game!
for text, lang in (("Teletransportando...", "Spanish"),
                   ("Wird teleportiert", "German"),
                   ("Téléportation", "French"),
                   ("Işınlanıyor", "Turkish"),
                   ("Đang dịch chuyển", "Vietnamese")):
    with_reader(line(text, 960, 540, 30))
    check(G.read_after_ffa(BLANK) == ("teleport", None),
          f"teleporting read in {lang} ({text!r})")
for text, lang in (("¡Únete a este juego!", "Spanish"),
                   ("Rejoindre cette partie", "French"),
                   ("Dołącz do tej gry", "Polish"),
                   ("Diesem Spiel beitreten", "German")):
    with_reader(line(text, 960, 500, 22))
    got = G.read_after_ffa(BLANK)
    ok = (got and got[0] == "join" and abs(got[1][0] - 960) < 30
          and abs(got[1][1] - (500 + G.JOIN_TEXT_TO_BUTTON * 22)) < 3)
    check(bool(ok), f"Join this game read in {lang} ({text!r}) -> {got}")
with_reader(line("Join this game!", 960, 500, 22))
got = G.read_after_ffa(BLANK)
check(bool(got) and got[0] == "join", "English Join this game still read")
with_reader([], line("Приєднатися до цієї гри", 960, 500, 22,
                     key=((170, "uk"), 0)), engines=[("uk", object())])
got = G.read_after_ffa(BLANK)
check(bool(got) and got[0] == "join",
      f"Join this game read in Ukrainian with its reader -> {got}")
with_reader([], line("テレポート中", 960, 540, 30, key=((170, "ja"), 0)),
            engines=[("ja", object())])
check(G.read_after_ffa(BLANK) == ("teleport", None),
      "teleporting read in Japanese with its reader")
with_reader(line("hello everyone good game", 960, 500, 22))
check(G.read_after_ffa(BLANK) is None, "ordinary words read as nothing")

G.read_words, G.ocr_engines_more, G.ocr_engine = real

# ---- the weapon in your hands
for name, want in (("Granat", "other"), ("Granatnik", "launcher"),
                   ("Granatwerfer", "launcher"), ("Granate", "other"),
                   ("Lanzagranadas", "launcher"), ("Granada", "other"),
                   ("Kranaatinheitin", "launcher"), ("Kranaatti", "other"),
                   ("Granatkastare", "launcher"), ("Grenade Launcher", "launcher"),
                   ("Grenade", "other"), ("Гранатомет", "launcher"),
                   ("Граната", "other"), ("Χειροβομβίδα", "other")):
    got = G.held_name_is(name)
    check(got == want, f"held {name!r} -> {got} (want {want})")
for name in ("Assault Rifle", "Burst Rifle", "Sniper", "Shotgun", "Handgun",
             "Revolver", "Uzi", "RPG", "Minigun", "Bow", "Crossbow",
             "Flamethrower", "Slingshot", "Paintball Gun", "Exogun",
             "Gunblade", "Distortion", "Energy Rifle", "Katana", "Scythe",
             "Fists", "Chainsaw", "Knife", "Battle Axe", "Flashbang",
             "Smoke Grenade", "Molotov", "Freeze Ray", "Medkit",
             "Subspace Tripmine", "War Horn", "Satchel", "Jump Pad"):
    got = G.held_name_is(name)
    check(got != "launcher", f"held {name!r} is not the launcher ({got})")

# ---- the word lists
check(len(G.LANG_WORDS) >= 38,
      f"{len(G.LANG_WORDS)} languages in the table (+ English, + 6 read by pictures)")
check(all(len(row) == 7 for row in G.LANG_WORDS.values()),
      "every language has all 7 words")
check(G.LAUNCHER_WORDS[0] == "grenade launcher",
      "English stays the first launcher name")
check(all(w and w == G._letters(w) for w in G.RANDOM_WORDS),
      "every Latin Random word is plain letters")
check(G.random_label("Satunnainen", 300) == "satunnainen",
      "Random read in Finnish")
check(G.random_label("Zufällig", 200) == "zufallig", "Random read in German")

print()
print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
