#!/usr/bin/env bash
# Scenario 1: simulate a small SSH brute-force attempt against this machine.
# Each attempt uses a user that does not exist, so nothing can actually log in.
# Usage: ./ssh_failures.sh [number_of_attempts]
set -u
COUNT="${1:-12}"
# Without a running SSH server every attempt is refused before it is logged,
# and the scenario silently tests nothing (this happened in the first test run).
if ! ss -Htln 2>/dev/null | grep -qE '[:.]22[[:space:]]'; then
    echo "No SSH server is listening on port 22. Install and start it first:" >&2
    echo "  sudo apt install -y openssh-server && sudo systemctl enable --now ssh" >&2
    exit 1
fi
echo "Generating ${COUNT} failed SSH logins from 127.0.0.1 ..."
for i in $(seq 1 "$COUNT"); do
    ssh -o BatchMode=yes -o StrictHostKeyChecking=no \
        -o UserKnownHostsFile=/dev/null -o ConnectTimeout=5 -o LogLevel=ERROR \
        "intruder$((i % 3))@127.0.0.1" true 2>/dev/null
done
echo "Done. Check with:  sudo -u vahti vahti tools | grep -A4 ssh_logins"
echo "Words the report should contain:  --expect intruder --expect 127.0.0.1"
