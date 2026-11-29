#!/usr/bin/env bash
# Scenario 2: create a systemd service that fails immediately.
# Usage: sudo ./failed_service.sh
set -u
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo." >&2; exit 1; }
systemctl reset-failed vahti-test-fail.service 2>/dev/null
systemd-run --unit=vahti-test-fail --description="Vahti test: failing service" /bin/false
sleep 1
systemctl --failed --no-pager
echo "Word the report should contain:  --expect vahti-test-fail"
