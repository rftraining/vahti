#!/usr/bin/env bash
# Undo scenarios 2 and 3. (Scenario 1 only leaves log entries, which age out.)
# Usage: sudo ./cleanup.sh
set -u
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo." >&2; exit 1; }
rm -f /var/tmp/vahti-diskfill.img
systemctl reset-failed vahti-test-fail.service 2>/dev/null
echo "Cleaned up."
df -h /
systemctl --failed --no-pager
