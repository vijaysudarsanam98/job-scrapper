#!/bin/bash
# Wrapper launchd invokes. launchd starts jobs with a near-empty environment and no
# shell profile, so everything here is resolved from absolute paths.
set -uo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR" || exit 1

LOG_DIR="$PROJECT_DIR/logs"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/job-agent.log"

# Keep the log from growing without bound: rotate past 10 MB, keep one previous file.
if [ -f "$LOG" ] && [ "$(wc -c <"$LOG")" -gt 10485760 ]; then
    mv -f "$LOG" "$LOG.1"
fi

PYTHON="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
    echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') FATAL: no interpreter at $PYTHON" >>"$LOG"
    exit 1
fi

echo "" >>"$LOG"
echo "=== run started $(date '+%Y-%m-%d %H:%M:%S %Z') ===" >>"$LOG"

"$PYTHON" -m app.cli collect-all --send-email >>"$LOG" 2>&1
STATUS=$?

echo "=== run finished status=$STATUS $(date '+%Y-%m-%d %H:%M:%S %Z') ===" >>"$LOG"
exit $STATUS
