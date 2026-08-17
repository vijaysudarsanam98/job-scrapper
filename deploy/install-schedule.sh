#!/bin/bash
# Install (or re-install) the daily job-agent schedule as a macOS LaunchAgent.
#
#   ./deploy/install-schedule.sh            # default: every day at 08:00
#   ./deploy/install-schedule.sh 21 30      # every day at 21:30
#   ./deploy/install-schedule.sh 8 0 mon-fri  # weekdays only at 08:00
#
# Re-running replaces the existing schedule, so this is how you change the time.
set -euo pipefail

HOUR="${1:-8}"
MINUTE="${2:-0}"
DAYS="${3:-daily}"

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.vijaysudarsanam.jobagent"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
RUNNER="$PROJECT_DIR/deploy/run-job-agent.sh"

if [[ ! "$HOUR" =~ ^([0-9]|1[0-9]|2[0-3])$ ]]; then
    echo "error: hour must be 0-23, got '$HOUR'" >&2
    exit 1
fi
if [[ ! "$MINUTE" =~ ^([0-9]|[1-5][0-9])$ ]]; then
    echo "error: minute must be 0-59, got '$MINUTE'" >&2
    exit 1
fi

chmod +x "$RUNNER"
mkdir -p "$HOME/Library/LaunchAgents" "$PROJECT_DIR/logs"

# One <dict> per day for a weekday schedule; a single dict (no Weekday key) for daily.
build_intervals() {
    if [ "$DAYS" = "mon-fri" ]; then
        echo "    <array>"
        for weekday in 1 2 3 4 5; do
            printf '      <dict><key>Hour</key><integer>%s</integer>' "$HOUR"
            printf '<key>Minute</key><integer>%s</integer>' "$MINUTE"
            printf '<key>Weekday</key><integer>%s</integer></dict>\n' "$weekday"
        done
        echo "    </array>"
    else
        echo "    <dict>"
        echo "      <key>Hour</key><integer>$HOUR</integer>"
        echo "      <key>Minute</key><integer>$MINUTE</integer>"
        echo "    </dict>"
    fi
}

cat >"$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>

  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$RUNNER</string>
  </array>

  <key>WorkingDirectory</key>
  <string>$PROJECT_DIR</string>

  <key>StartCalendarInterval</key>
$(build_intervals)

  <!-- Do not fire on login/reload; only on the calendar schedule above. -->
  <key>RunAtLoad</key>
  <false/>

  <key>StandardOutPath</key>
  <string>$PROJECT_DIR/logs/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>$PROJECT_DIR/logs/launchd.err.log</string>

  <key>ProcessType</key>
  <string>Background</string>
</dict>
</plist>
PLIST_EOF

plutil -lint "$PLIST" >/dev/null

TARGET="gui/$(id -u)/$LABEL"
launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

printf 'Installed %s\n' "$LABEL"
if [ "$DAYS" = "mon-fri" ]; then
    printf 'Schedule : weekdays at %02d:%02d (local time)\n' "$HOUR" "$MINUTE"
else
    printf 'Schedule : every day at %02d:%02d (local time)\n' "$HOUR" "$MINUTE"
fi
printf 'Plist    : %s\n' "$PLIST"
printf 'Log      : %s/logs/job-agent.log\n\n' "$PROJECT_DIR"
printf 'Run now (does not affect the schedule):\n  launchctl kickstart -p %s\n' "$TARGET"
printf 'Check status:\n  launchctl print %s | head -20\n' "$TARGET"
printf 'Remove:\n  launchctl bootout gui/%s %s\n' "$(id -u)" "$PLIST"
