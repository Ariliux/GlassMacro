#!/bin/bash
# Only for GitHub's throwaway Mac: opens the finished app like a tester does and
# turns on its three switches one at a time (by writing them where macOS keeps
# them - a real Mac doesn't let you). Each step has to notice by itself, and
# GlassMacro has to open again with everything allowed.
#   bash mac/check_steps.sh <GlassMacro's data folder> <folder for pictures>
DATA="$1"; OUT="$2"; ID=io.github.ariliux.glassmacro
LOG="$DATA/mac-test/mac-test-log.txt"
DB="/Library/Application Support/com.apple.TCC/TCC.db"
[ "$GITHUB_ACTIONS" = true ] || { echo "only for GitHub's Mac"; exit 1; }
mkdir -p "$OUT"; rm -rf "$DATA"
csrutil status

allow() {
  now=$(date +%s)
  sudo sqlite3 "$DB" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, indirect_object_identifier_type, indirect_object_identifier, flags, last_modified) VALUES ('$1', '$ID', 0, 2, 3, 1, 0, 'UNUSED', 0, $now);" \
    && echo "$(date +%H:%M:%S) switched on: $1"
  sudo killall tccd                              # macOS 26's permission service breaks when its file changes
                                                 # under it (even screencapture fails): it starts again by itself
}
wait_for() {                                     # wait_for <text> <how many> <seconds>
  for _ in $(seq "$3"); do
    n=$(grep -c "$1" "$LOG" 2>/dev/null)          # empty while there's no log yet
    [ "${n:-0}" -ge "$2" ] && return 0
    sleep 1
  done
  echo "waited $3 s for: $1"; return 1
}

open -n dist/GlassMacro.app
wait_for "ASKED for permissions" 1 60
sleep 8; screencapture -x "$OUT/step1.jpg"
ok=0
i=0
for service in kTCCServiceScreenCapture kTCCServiceAccessibility kTCCServiceListenEvent; do
  i=$((i + 1))
  allow $service
  wait_for "permission step $i/" 1 40 && ok=$((ok + 1))
  sleep 3; screencapture -x "$OUT/after$i.jpg"
done
wait_for "Mac test start" 2 40 && ok=$((ok + 1))
wait_for "^[0-9:.]*  permissions: " 2 30
sleep 12
echo "===== the log ====="; cat "$LOG"
pkill -f GlassMacro.app; pkill osascript
osascript -e 'quit app "System Settings"' || true
for s in ScreenCapture Accessibility ListenEvent; do tccutil reset $s $ID; done
rm -rf "$DATA"
echo "===== $ok of 4 ====="
[ $ok = 4 ]
