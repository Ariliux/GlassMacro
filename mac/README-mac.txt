GlassMacro for Mac - TEST VERSION
=================================
This is an early test. It may not work yet. That's fine: the logs it saves
are what we need to make it work.

1. INSTALL PYTHON (once)
   Get Python 3.13 from https://www.python.org/downloads/macos/
   (the "macOS 64-bit universal2 installer") and install it.

2. START IT
   - Unzip this folder somewhere, like your Desktop.
   - Open Terminal (Cmd + Space, type Terminal, Enter).
   - Type:  bash   (with a space after it)
   - Drag the file "start.command" from this folder into the Terminal window.
   - Press Enter.
   The first start installs things (a minute or two).
   Have Roblox open in the Rivals lobby BEFORE you start: it first does a
   15-second check (your character walks and jumps, the camera turns).

3. ALLOW IT (once)
   macOS will ask. Go to System Settings > Privacy & Security and turn on
   TERMINAL in all three:
     - Screen & System Audio Recording  (so it can see the game)
     - Accessibility                    (so it can press keys and click)
       On macOS 27.3 or newer this one is called System & App Protection
       Override: pick it there, click Choose Apps, pick Roblox, and set it to
       At Any Time. Don't click Override System Protections.
     - Input Monitoring                 (so F1 / F2 work)
   Then QUIT Terminal completely (Cmd + Q) and do step 2 again.

4. TEST (about 10 minutes)
   - Open Roblox > Rivals.
   - In GlassMacro, do the AI setup, then press Start.
   - F keys on a MacBook: hold fn. fn + F1 = Start, fn + F2 = Stop.
   - Let it play a bit. If something goes wrong, just note what happened.

5. SEND THE LOGS
   - Close the GlassMacro window.
   - A file called GlassMacro-Mac-test-(date).zip appears on your Desktop.
   - Send that zip on Discord.

The zip has GlassMacro's logs and a few screenshots of your screen from
the test (one a minute), so close anything private while testing.
No passwords or Discord webhook links are in it.

To stop it at any time: close the GlassMacro window, or press Ctrl + C in Terminal.
