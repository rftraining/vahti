#!/usr/bin/env bash
# Scenario 3: fill the root filesystem to about 90 % with one large file.
# The file is removed again by cleanup.sh.
# Usage: sudo ./disk_fill.sh
set -eu
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo." >&2; exit 1; }
FILE=/var/tmp/vahti-diskfill.img
TARGET=90

read -r USED AVAIL < <(df -B1 --output=used,avail / | tail -n 1)
NEED=$(( (USED + AVAIL) * TARGET / 100 - USED ))
LEFT=$(( AVAIL - NEED ))
if [ "$NEED" -le 0 ]; then
    echo "The disk is already at or above ${TARGET}%. Nothing to do."
    exit 0
fi
if [ "$LEFT" -lt $((300 * 1024 * 1024)) ]; then
    echo "Refusing: less than 300 MB would remain free." >&2
    exit 1
fi
echo "Creating ${FILE} with $((NEED / 1024 / 1024)) MB ..."
fallocate -l "$NEED" "$FILE"
df -h /
echo "Words the report should contain:  --expect CRITICAL --expect threshold"
echo "Remove the file afterwards with:  sudo ./cleanup.sh"
