#!/bin/bash
# Only for GitHub's throwaway Mac: which part of the permission steps makes
# macOS 26's permission service stop answering? One thing at a time, with the
# finished app from an earlier run.   bash mac/tcc_probe.sh <GlassMacro.app>
[ "$GITHUB_ACTIONS" = true ] || { echo "only for GitHub's Mac"; exit 1; }
APP="$1"; ID=io.github.ariliux.glassmacro
DB="/Library/Application Support/com.apple.TCC/TCC.db"
LOG="/Users/runner/Library/Application Support/GlassMacro/mac-test/mac-test-log.txt"
sw_vers
look() {                                         # look <what just happened> <times>
  for n in $(seq "$2"); do
    a=$(date +%s)
    if perl -e 'alarm 8; exec @ARGV' screencapture -x /tmp/p.jpg 2>/tmp/e1; then s=ok; else s="BROKEN ($? $(head -c 90 /tmp/e1))"; fi
    if perl -e 'alarm 8; exec @ARGV' tccutil reset Camera com.apple.Terminal > /tmp/e2 2>&1; then t=ok; else t="BROKEN ($? $(head -c 90 /tmp/e2))"; fi
    echo "$(date +%H:%M:%S) $1: screenshot $s, tccutil $t, $(( $(date +%s) - a )) s, tccd $(pgrep tccd | tr '\n' ' ')copies of GlassMacro $(pgrep -f GlassMacro.app | wc -l | tr -d ' ')"
    sleep 1.5
  done
}
write() {
  sudo sqlite3 "$DB" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, indirect_object_identifier_type, indirect_object_identifier, flags, last_modified) VALUES ('$1', '$2', 0, 2, 3, 1, 0, 'UNUSED', 0, $(date +%s));" && echo "$(date +%H:%M:%S) wrote $1 for $2"
}
look "before" 1
open -n "$APP"
look "GlassMacro shows step 1" 5
write kTCCServiceScreenCapture $ID
look "Screen Recording on for GlassMacro" 4
write kTCCServiceAccessibility $ID
look "Accessibility on for GlassMacro" 14
write kTCCServiceListenEvent $ID
look "Input Monitoring on for GlassMacro" 5
pkill -f GlassMacro.app
look "GlassMacro closed" 5
echo "===== GlassMacro's log ====="; cat "$LOG"
echo "===== crash reports ====="; ps -axo pid,etime,stat,command | grep -iE "tccd|replayd|WindowServer|screencapture|System Settings" | grep -v grep | cut -c1-150; ls -t /Library/Logs/DiagnosticReports ~/Library/Logs/DiagnosticReports 2>/dev/null | head -20
echo "===== what the services say ====="
log show --last 3m --style compact --predicate '(process == "tccd" OR process == "replayd" OR process == "tccutil" OR process == "screencapture") AND (messageType == error OR messageType == fault)' 2>/dev/null | cut -c1-300 | tail -70
