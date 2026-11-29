#!/usr/bin/env bash
# Removes Vahti. Ollama and its models are left in place.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo." >&2; exit 1; }

systemctl disable --now vahti.timer 2>/dev/null || true
rm -f /etc/systemd/system/vahti.service /etc/systemd/system/vahti.timer
systemctl daemon-reload
rm -f /etc/sudoers.d/vahti /usr/local/bin/vahti
rm -rf /opt/vahti /etc/vahti
if [ "${1:-}" = "--purge" ]; then
    userdel --remove vahti 2>/dev/null || true
    echo "Vahti removed, including the user and all reports."
else
    echo "Vahti removed. Reports are kept in /var/lib/vahti (use --purge to delete them)."
fi
