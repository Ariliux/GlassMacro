<p align="center">
  <img src="docs/icon.png" width="96" alt="GlassMacro icon">
</p>

<h1 align="center">GlassMacro</h1>

<p align="center">
  <a href="../../releases/latest"><img src="https://img.shields.io/badge/release-v1.3.3-blue" alt="release"></a>
  <a href="../../releases"><img src="https://img.shields.io/github/downloads/Ariliux/GlassMacro/total?label=downloads&color=blue" alt="downloads"></a>
  <a href="https://discord.gg/BPVF43sKrW"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fdiscord.com%2Fapi%2Finvites%2FBPVF43sKrW%3Fwith_counts%3Dtrue&query=%24.approximate_member_count&suffix=%20members&label=Discord&logo=discord&logoColor=white&color=5865F2" alt="Discord"></a>
</p>

<p align="center">
  🌐 <b>GlassMacro has its own website now!</b> <a href="https://glassmacro.com"><b>glassmacro.com</b></a><br>
  Watch it play, see how to set it up, and get your questions answered.
</p>

<p align="center">
  The only official places to get GlassMacro are <a href="https://glassmacro.com">glassmacro.com</a>,
  <a href="https://github.com/Ariliux/GlassMacro">this GitHub page</a> and our <a href="https://discord.gg/BPVF43sKrW">Discord</a>.
</p>

<p align="center">
  <a href="../../releases/latest"><b>Download</b></a> ·
  <a href="#setting-it-up"><b>Set it up</b></a> ·
  <a href="#if-something-goes-wrong"><b>Problems?</b></a> ·
  <a href="https://discord.gg/BPVF43sKrW"><b>Discord</b></a>
</p>

<p align="center">
  🍎 <b>On a Mac?</b> The Mac version is in beta and needs testers.<br>
  Join the <a href="https://discord.gg/BPVF43sKrW">Discord</a> and grab the <b>macOS Tester</b> role.
</p>

<p align="center">
  <img src="docs/screenshot.png" width="760" alt="GlassMacro's home screen during a run: playtime, loadouts, rejoins and recent activity">
</p>

## Why I made this

I wanted the **Glass wrap** in Rivals, and grinding FFA playtime by hand takes forever. I
tried TinyTask first, but it kept picking the wrong weapon, because the weapon grid moves
around whenever there's an event. So I built my own macro that actually *looks* at the
screen instead of clicking fixed spots.

It got me the wrap, and I left it running for 10+ hours straight with no issues whatsoever.

## What it does

- **Picks your loadout.** Every time the weapon picker opens, it goes **Grenade Launcher**,
  then **Random** for the other 3 slots. Its AI reads the weapon picker by itself, so
  there's nothing to set up.
- **Checks every pick.** Right after it clicks the Grenade Launcher, it looks at the picture
  in your loadout to see if it really got it. Wrong weapon? It goes back and picks again.
- **Keeps playing.** Between rounds it jumps and fires, so it respawns by itself and skips
  the end screens.
- **Gets back into games on its own:**
  - Sitting in the hub? It walks the menu into Free For All.
  - Stuck spectating? It presses Join.
  - Lost connection? It hits Reconnect, and if that doesn't work it restarts Roblox and
    rejoins. At most 6 reconnects and 3 restarts an hour.
- **Stops if you're kicked or banned.** It reads Roblox's message first. If it isn't clearly
  a lost connection, the run ends and it won't rejoin.
- **Keeps Roblox fullscreen.** If Roblox ends up in a window, it presses F11 for you.
- **Opens Rivals for you.** Press Start with Roblox closed and it opens Rivals and joins Free For All.
- **Recovers by itself.** If Roblox closes, crashes or gets stuck mid-run, it reopens Rivals
  and gets back into a match. It also keeps your PC from going to sleep, and your screen on, while it runs.
- **Pauses when you tab out.** It only does anything while Rivals is the window in front, so
  you can still use your PC and it won't mess with anything.

## What you need

- Windows 10 or 11
- A **widescreen**: 16:9 (1920×1080, 2560×1440, 3840×2160...), 16:10 (1920×1200, 2560×1600)
  or 21:9 ultrawide (2560×1080, 3440×1440). It was tuned on 1920×1080, and on other screens
  it scales everything from that. Squarer screens (4:3, 3:2) and 32:9 aren't supported yet,
  and the app tells you if yours is one of those.
- Windows display scaling up to **150%** on a 1080p screen (bigger screens can go higher:
  200% on 1440p, 300% on 4K). If yours is too high, the app pops up a warning that says what
  to set it to, in Settings → System → Display → **Scale**.
- If you change your scaling or your screen later, the AI reads the weapon picker again by
  itself. (Set it up by hand? Redo it once. The app reminds you.)
- Roblox Rivals, obviously.. Roblox in **English** works best, because the AI reads the
  words on the screen. Since 1.3.2 it also knows every word it reads (Random, Grenade
  Launcher, Play, Free For All, Teleporting, Join this game) in **38 other languages**: every
  language Roblox has, except Hindi, Bengali, Georgian, Burmese, Khmer and Sinhala, which
  Windows can't read (it goes by the pictures there). Only English has been tested on a
  real screen. (Languages not written in Latin letters, like Russian, Greek or Japanese,
  need Windows' text reader for that language, which comes with the language.) If it
  can't read yours, it tells you, and you do the 30-second setup by hand.

## Installing it

1. Download **[GlassMacro.exe](../../releases/latest/download/GlassMacro.exe)**.
   Only get it from here, not from random re-uploads.
2. Put it wherever you want, like your desktop, and open it. That's it: nothing gets
   installed.

Windows will probably warn you the first time. That's normal, and the section
[If Windows or your antivirus warns you](#if-windows-or-your-antivirus-warns-you)
below explains what to do.

Your settings are saved in `%LOCALAPPDATA%\GlassMacro`. If you ever want it gone,
delete `GlassMacro.exe` and that folder, and that's everything.

## Setting it up

Nothing to do: press **Start**. The first time the weapon picker opens, the AI reads where
**Random**, the **Grenade Launcher** and your first loadout slot are, saves that, and
picks. (Want it read before you start? Open the weapon picker and press **Auto Setup** on
the **Weapons** page.)

### By hand (like 30 seconds, one time)

Only if the AI can't read your weapon picker, or you'd rather do it yourself.

1. In Rivals, open the **weapon picker**.
2. In GlassMacro, press **I'm on the weapon picker · start setup**. The app walks you
   through it one step at a time, with a little picture of what to hover.
3. Hover over each of these and press **F8**. Don't click, just hover. (F8 is the setup
   key, which you can change in **Settings** → **Hotkeys**.)
   1. the **Random** tile
   2. the **Grenade Launcher** button itself
   3. your **first loadout slot** along the top

Messed up? Press **Esc** to cancel and start again. If an event ever adds or removes
weapons and the grid moves, the AI notices its picks missing and reads the picker again.
Without the AI, hit **Redo setup** and do the same three hovers.

## Using it

- Press **Start** at the top of the window, or **F1** while you're in Rivals. **F2** stops it.
- Want different keys? Change them in **Settings** → **Hotkeys** (F1 to F24, except F9 and F11, which Roblox uses).
- You can start it from anywhere: the hub, mid-match or spectating. It figures out where
  you are.
- The pages are down the left side. Make the window narrow and the sidebar folds into a
  strip of icons (**Ctrl+B** switches it by hand).
- **Home** shows what it's doing right now. The dot pulses while it's working: green while
  it's playing, amber when it's paused or reconnecting. The pill at the top says the same
  thing on every page.
- **Playtime** is the big number. It also shows how many loadouts it's picked, how many
  times it's rejoined or recovered, and your playtime today. Your last run stays on screen
  after you stop.
- **Stats** keeps your lifetime totals: playtime, runs, your longest run, loadouts,
  rejoins and a chart of the last 14 days.
- **Activity** lists what happened in plain English, newest first, and can be filtered to
  just loadouts or problems. **Log** has every detail, which helps with bug reports.
- **It updates itself.** When a new version is out, it asks if you want to update and
  shows what's new in it. Click **Yes** and it downloads the update, closes, updates and
  opens again. Your weapon setup, settings and stats stay. It never asks in the middle of a run, and if Windows is still
  scanning the download, it waits a few seconds instead of giving up.

The other pages:
- **Weapons**: **Auto Setup**, the setup by hand, **Redo setup**, and a **Live test** of
  the detection. **See what the AI saw** opens the picture of the weapon picker the AI read,
  with what it found circled. Leave **Match sensitivity** at 0.82 unless picks get skipped.
- **Way back**: how it gets back into Free For All. It's built in, and you can teach it
  your own way if the menu ever changes.
- **Discord**: optional alerts, see below.
- **Settings**: **Auto detect preset** checks your screen and scaling in one click. You can
  also turn off **Reconnect automatically** or **Save screenshots** (Roblox is always kept
  fullscreen), change your **Hotkeys**, and open the data folder, which has the log and the
  pictures it saves.
- **Misc**: themes, fonts, and chat messages it can say in Rivals when a run starts or
  after it rejoins (off unless you turn them on).
- **About**: the version, **Check for updates**, and every keyboard shortcut.

## Discord alerts

GlassMacro can post to a Discord channel of yours, so you can check on a long run from
your phone. It's **off** until you set it up, and it only ever posts to the one link you
give it.

1. In Discord, open the channel's settings → **Integrations** → **Webhooks** →
   **New Webhook** → **Copy Webhook URL**.
2. In GlassMacro, open the **Discord** page, press **Paste**, then **Save**.
3. Turn on **Send alerts to Discord** and press **Send test** to check it arrives.

You pick which alerts it sends:
- a run starts or stops
- every full hour of playtime
- it stopped because of an error, a kick or a ban
- it's stuck: Roblox keeps closing or disconnecting, or it can't get into a match
- it's been paused for 10 minutes or more
- recoveries (reopened, restarted or reconnected) and installed updates, both off at first

Each alert is a short message: what happened (for an error, the error line from the log),
with some of: the run's playtime, loadouts and rejoins, and your lifetime playtime. The
footer has the app version and the run number. If you add your Discord user ID it can **@ you**, but only for errors, being
stuck or a long pause. Nothing else is sent: no screenshots, no PC name, no user name and
no file paths. Apart from **Send test**, alerts only go out during a run you started.

Anyone who has your webhook link can post in that channel, so keep it to yourself. The app
shows it masked once it's saved. It's stored in `settings.json` in your data folder, so
don't share that file.

## If Windows or your antivirus warns you

GlassMacro isn't code-signed, because that costs money every year. Windows is careful with
any new app that hasn't been signed. It doesn't mean something's wrong with it.

**"Windows protected your PC"**: click **More info**, check it says `GlassMacro.exe`,
then click **Run anyway**. That only allows this one file.

**Your browser says the file "isn't commonly downloaded"**: choose **Keep**. In Edge
it's **…** → **Keep** → **Show more** → **Keep anyway**.

**"Smart App Control blocked this app"**: this one has no Run anyway button. The only
way around it is turning Smart App Control off, which makes your PC less protected. That's
totally your call, and it's fine to skip GlassMacro instead. (Smart App Control can't make
an exception for just one app, so it's all or nothing.)

**Microsoft Defender deletes GlassMacro 1.3.2, so use 1.3.3 or newer.** Since December 26,
2026, Defender detects 1.3.2 as `Trojan:Python/Multiverze!rfn`, and some other antivirus apps
flag it too. Microsoft kept that detection. I think they got it wrong, so I sent them an appeal.

1.3.3 is built in a different way, and I sent it to Microsoft before releasing it. Their answer
on December 30, 2026: "Our scanners show no positive detection". Other antivirus apps can
still flag it, because it isn't signed.

GlassMacro takes pictures of your screen, uses hotkeys, and can send Discord alerts. Malware
does things like that too, so that's probably why it gets flagged. It doesn't read your
passwords or browser data, and your pictures stay on your PC.

You don't have to just trust me. The whole code is in this repo, so you can read it or
[build it yourself](#building-it-yourself). And if you'd rather not run it, that's totally fine.

**If your antivirus removes it**: don't restore it, and don't turn your antivirus off. Open an
[issue](../../issues) and tell me your GlassMacro version, which antivirus it is and the exact
name it shows.

**Please never** turn off Defender or real-time protection, or add exclusions for whole
folders like Downloads, just to get a program running. GlassMacro doesn't need that, and
nothing you download ever should.

## Good to know

- **Is it bannable?** Rivals staff told me that macroing for the Glass Wrap isn't bannable.
  They haven't checked GlassMacro itself though, and rules can change, so still use it at
  your own risk.
- **Only download it from this GitHub page.** Copies from anywhere else could be malware.
- **I'm not affiliated with Roblox or Rivals, and I'm not partnered or collaborating with any
  other macro developers.** GlassMacro is a solo project, made by me.
- **What it actually does on your PC:**
  - It looks at your screen to see what's showing, and only uses your keyboard and mouse
    inside Rivals.
  - It listens for your Start and Stop keys (F1 and F2 unless you change them), plus the
    setup key and Esc during setup. It doesn't record anything else you type.
  - The only program it ever closes or reopens is Roblox.
  - It only ever contacts two places:
    - **GitHub**, to check whether there's a newer version and, if you click Yes, to
      download it. It only installs updates from this repo's releases, and only if the
      download's fingerprint matches what GitHub lists. Nothing about you or your game is
      sent, and you can turn update checks off in About → **Check for updates**.
    - **Discord**, but only if you turn on [Discord alerts](#discord-alerts) and paste your
      own webhook link. It's off until you do, and it only posts to that one link.
  - The pictures it saves stay in your data folder. They're never uploaded anywhere,
    including to Discord.

## If something goes wrong

| What you see | What to do |
|---|---|
| "Windows protected your PC" when you open it | Click **More info**, then **Run anyway**. [More about warnings](#if-windows-or-your-antivirus-warns-you) |
| Nothing happens after Start | Click into Rivals. It only plays while Rivals is the window in front, and pauses while you're tabbed out. |
| The log says the AI can't read the weapon picker | Roblox is probably in a language it doesn't know yet. Do the [30-second setup by hand](#by-hand-like-30-seconds-one-time) on the **Weapons** page. |
| It picks the wrong weapon | On the **Weapons** page, press **Auto Setup**, then open the weapon picker in Rivals and press **F8**. Or press **Redo setup** to do it by hand. |
| It doesn't get into Free For All from the hub | **Settings** → **Auto detect preset** checks your screen, Windows scaling and the way into FFA, and tells you what to fix. |
| It typed something in chat | That's the message after a disconnect. Change it or turn it off on the **Misc** page. |
| It stopped and says it won't rejoin | Roblox's message wasn't clearly a lost connection, so it may be a kick or a ban. The **Log** page has the message. |
| It restarted Roblox by itself | It does that when Roblox froze, disconnected, or a match froze and never started, at most 3 times an hour. Turn off **Reconnect automatically** in **Settings** if you don't want it. |
| An update didn't install | It opens the download page instead. Download `GlassMacro.exe` there and open it. Your setup and stats stay. |

## Found a bug?

Press **Report a bug** (on the Log page, or Settings → Files). It copies your version,
screen, scaling and the end of your log (with your Windows name taken out), then opens
a new [issue](../../issues): press Ctrl+V in it and say what happened. The pictures in
the `events` folder help too, since they show exactly what the macro saw.

## Building it yourself

If you'd rather build it from the code, you need Python 3.14 on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\pyinstaller --noconfirm --clean windows/GlassMacro.spec
```

The app ends up in `dist\GlassMacro`, and you can run it from there. To make the one
`GlassMacro.exe` people download out of it, open `windows\GlassMacro.iss` in
[Inno Setup](https://jrsoftware.org/isinfo.php) and press Compile. That exe unpacks the app
into `%LOCALAPPDATA%\GlassMacro\app` the first time you open it.
`python make_icon.py` redraws the icon.
`python test_detectors.py` checks the screen detection against real screenshots, which you
need to provide yourself because they aren't in the repo.

## Privacy

GlassMacro doesn't collect anything about you. It only contacts GitHub to check for updates
(you can turn that off in About) and, if you set them up yourself, Discord for your own
alerts. It won't transfer any other information to other networked systems. The full list is
in [Good to know](#good-to-know).

## Code signing policy

GlassMacro isn't signed yet. The plan is to apply for free code signing provided by
[SignPath.io](https://signpath.io), certificate by
[SignPath Foundation](https://signpath.org). Signed versions will be built by GitHub from the
code in this repo, and I approve every one of them myself.

- Committer and reviewer: [Ariliux](https://github.com/Ariliux)
- Approver: [Ariliux](https://github.com/Ariliux)

## My other macros

- **[MayhemMacro](https://github.com/Ariliux/MayhemMacro)**: an AFK macro for **Block Mayhem X**.
  Anti-AFK, auto rejoin, rare block alerts and auto world vote.

## License

[MIT](LICENSE). Do what you want with it, just keep the license file.
