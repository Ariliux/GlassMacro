#!/bin/bash
# Only for GitHub's throwaway Mac, WITHOUT GlassMacro: does macOS's permission
# service keep working after a switch is written straight into its file?
# (mac/check_steps.sh does that, a person never does.)
[ "$GITHUB_ACTIONS" = true ] || { echo "only for GitHub's Mac"; exit 1; }
DB="/Library/Application Support/com.apple.TCC/TCC.db"
sw_vers
look() {                                         # look <what just happened> <times>
  for n in $(seq "$2"); do
    if screencapture -x /tmp/p.jpg 2>/dev/null; then s=ok; else s=BROKEN; fi
    if tccutil reset Camera com.apple.Terminal > /dev/null 2>&1; then t=ok; else t=BROKEN; fi
    echo "$(date +%H:%M:%S) $1: screenshot $s, tccutil $t, tccd $(pgrep tccd | tr '\n' ' ')"
    sleep 2
  done
}
write() {
  sudo sqlite3 "$DB" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, indirect_object_identifier_type, indirect_object_identifier, flags, last_modified) VALUES ('$1', 'com.example.nobody', 0, 2, 3, 1, 0, 'UNUSED', 0, $(date +%s));" && echo "$(date +%H:%M:%S) wrote $1"
}
sudo ls -la "/Library/Application Support/com.apple.TCC/"
look "before" 3
open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
look "the page is open" 5
write kTCCServiceAccessibility
look "one switch written" 10
sudo killall tccd
look "service restarted" 5
write kTCCServiceListenEvent
look "another one written" 6
sudo ls -la "/Library/Application Support/com.apple.TCC/"
echo "===== what the service says ====="
log show --last 3m --style compact --predicate 'process == "tccd"' 2>/dev/null | grep -iE "error|fail|integrit|corrupt|denied|malformed|database|sqlite|exit" | grep -v "Camera" | cut -c1-260 | sort -u -k4 | tail -40
