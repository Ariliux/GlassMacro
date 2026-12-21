#!/bin/bash
# GlassMacro Mac TEST - sets itself up the first time, then starts.
cd "$(dirname "$0")" || exit 1
LOGDIR="$HOME/Library/Application Support/GlassMacro/mac-test"
mkdir -p "$LOGDIR"

echo "=== GlassMacro Mac test ==="

# Python 3.12+ from python.org (it comes with a working Tk for the window)
PY=""
for c in /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
         /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 \
         /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 \
         python3.13 python3.14 python3.12 python3; do
    if command -v "$c" >/dev/null 2>&1 && \
       "$c" -c 'import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
        PY="$c"
        break
    fi
done
if [ -z "$PY" ]; then
    echo
    echo "Python 3.13 is needed first."
    echo "Opening python.org: download the macOS installer for Python 3.13, install it,"
    echo "then run this again."
    open "https://www.python.org/downloads/macos/"
    read -r -p "Press Enter to close."
    exit 1
fi
echo "Python: $("$PY" --version) ($PY)"

if [ ! -x venv/bin/python ]; then
    echo "First start: installing what GlassMacro needs (a minute or two)..."
    "$PY" -m venv venv || { echo "Couldn't make the venv."; read -r -p "Press Enter."; exit 1; }
    venv/bin/python -m pip install --upgrade pip -q
    venv/bin/python -m pip install --prefer-binary -r requirements-mac.txt -q 2>&1 | tee "$LOGDIR/install-log.txt"
    if [ "${PIPESTATUS[0]}" -ne 0 ]; then
        rm -rf venv
        echo "Install failed - send $LOGDIR/install-log.txt on Discord."
        read -r -p "Press Enter."
        exit 1
    fi
fi

echo "Starting GlassMacro. Close its window when you're done testing."
venv/bin/python glassmacro_mac.py "$@" 2>&1 | tee -a "$LOGDIR/terminal-log.txt"
echo
echo "Done. Send the GlassMacro-Mac-test zip on your Desktop on Discord."
read -r -p "Press Enter to close."
