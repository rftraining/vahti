#!/usr/bin/env bash
# Vahti installer for Ubuntu Server. Run from the repository folder:
#   sudo ./install.sh
# Optional: choose the model yourself, e.g.  sudo MODEL=qwen2.5:1.5b ./install.sh
set -euo pipefail

# A model slower than this (tokens per second, measured after the download) is
# replaced by the smaller FALLBACK_MODEL, unless MODEL was given explicitly.
MIN_TOKENS_PER_S="${MIN_TOKENS_PER_S:-5}"
FALLBACK_MODEL="qwen2.5:1.5b"

if [ "$(id -u)" -ne 0 ]; then
    echo "Please run this script with sudo." >&2
    exit 1
fi

SRC="$(cd "$(dirname "$0")" && pwd)"
# Fail early if the repository is incomplete (e.g. folders lost during upload).
for needed in vahti/__main__.py config/vahti.conf.example sudoers/vahti \
              systemd/vahti.service systemd/vahti.timer; do
    if [ ! -f "$SRC/$needed" ]; then
        echo "Missing file: $needed - the repository is incomplete." >&2
        exit 1
    fi
done
RAM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
step() { printf '\n==> %s\n' "$1"; }

# --- 1. choose a model that fits into the RAM of this machine -------------
# MODEL_SOURCE remembers who chose it: env (the administrator), config (an
# existing config, which is kept in step 6) or auto (this script, from the RAM).
if [ -n "${MODEL:-}" ]; then
    MODEL_SOURCE="env"
elif [ -s /etc/vahti/vahti.conf ]; then
    MODEL=$(sed -n 's/^model *= *//p' /etc/vahti/vahti.conf | head -n1)
    MODEL_SOURCE="config"
fi
if [ -z "${MODEL:-}" ]; then
    if [ "$RAM_MB" -lt 5500 ]; then MODEL="$FALLBACK_MODEL"; else MODEL="qwen2.5:3b"; fi
    MODEL_SOURCE="auto"
fi
# Leave one core to the system: a VM with every core busy stalls (soft lockups).
THREADS=$(( $(nproc) - 1 ))
if [ "$THREADS" -lt 1 ]; then THREADS=1; fi
step "Machine has ${RAM_MB} MB RAM and $(nproc) CPU(s); using model ${MODEL}"
if [ "$RAM_MB" -lt 3500 ]; then
    echo "WARNING: less than 4 GB RAM. Give the VM more memory if the model fails to load."
fi

# --- 2. packages ----------------------------------------------------------
step "Installing required packages"
apt-get update -qq
apt-get install -y -qq curl python3 zstd ufw >/dev/null

# --- 3. Ollama (local model runtime, listens on 127.0.0.1:11434 only) -----
if ! command -v ollama >/dev/null 2>&1; then
    step "Installing Ollama with the official install script"
    curl -fsSL https://ollama.com/install.sh | sh
else
    step "Ollama is already installed: $(ollama --version 2>/dev/null | head -n1)"
fi
systemctl enable --now ollama >/dev/null 2>&1 || true
for _ in $(seq 1 30); do
    curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && break
    sleep 1
done
step "Downloading model ${MODEL} (1-2 GB, this takes a while)"
ollama pull "$MODEL"

# --- 3b. is the model fast enough on this machine? ------------------------
# Prints the tokens per second of model $1; fails if the test fails. Runs the
# code from the repository (-B: leave no root-owned __pycache__ behind). A new
# config will get num_thread = THREADS, so the test uses the same value.
measure_speed() {
    (
        cd "$SRC"
        export VAHTI_MODEL="$1"
        [ -s /etc/vahti/vahti.conf ] || export VAHTI_NUM_THREAD="$THREADS"
        python3 -B -m vahti speed --timeout 120
    ) | awk 'NR == 1 {print $1}'
}
# Sets SLOW_REASON to why model $1 is too slow, or to "" if it is fast enough.
check_speed() {
    TPS=$(measure_speed "$1") || TPS=""
    if [ -z "$TPS" ]; then
        SLOW_REASON="the speed test failed"
    elif awk -v a="$TPS" -v b="$MIN_TOKENS_PER_S" 'BEGIN {exit !(a + 0 < b + 0)}'; then
        SLOW_REASON="it produced only ${TPS} tokens/s (minimum: ${MIN_TOKENS_PER_S})"
    else
        SLOW_REASON=""
        echo "Speed of ${1}: ${TPS} tokens/s (minimum: ${MIN_TOKENS_PER_S})"
    fi
}
step "Measuring the speed of ${MODEL} (short test prompt)"
check_speed "$MODEL"
if [ -n "$SLOW_REASON" ]; then
    if [ "$MODEL_SOURCE" = "auto" ] && [ "$MODEL" != "$FALLBACK_MODEL" ]; then
        echo "Model ${MODEL} is too slow on this machine: ${SLOW_REASON}."
        step "Downloading the smaller model ${FALLBACK_MODEL} instead"
        ollama pull "$FALLBACK_MODEL"
        echo "Note: ${MODEL} is still on disk. Remove it with: ollama rm ${MODEL}"
        MODEL="$FALLBACK_MODEL"
        check_speed "$MODEL"
        if [ -n "$SLOW_REASON" ]; then
            echo "WARNING: ${MODEL} is slow as well: ${SLOW_REASON}. Reports will take long."
        fi
    else
        echo "WARNING: model ${MODEL} is slow on this machine: ${SLOW_REASON}."
        case "$MODEL_SOURCE" in
            env)    echo "         Keeping it because MODEL was given explicitly." ;;
            config) echo "         Keeping it because /etc/vahti/vahti.conf names it. To switch:"
                    echo "         set 'model = ${FALLBACK_MODEL}' there and run: ollama pull ${FALLBACK_MODEL}" ;;
            *)      echo "         There is no smaller model to fall back to." ;;
        esac
    fi
fi
LOCKUPS=$(dmesg 2>/dev/null | grep -ci "soft lockup" || true)
if [ "${LOCKUPS:-0}" -gt 0 ] 2>/dev/null; then
    echo "WARNING: the kernel log contains ${LOCKUPS} 'soft lockup' message(s). The VM"
    echo "         probably has more virtual CPUs than the host can serve; give it fewer."
fi

# --- 4. dedicated unprivileged user ---------------------------------------
step "Creating the system user 'vahti' (no password, no login shell)"
if ! id vahti >/dev/null 2>&1; then
    useradd --system --create-home --home-dir /var/lib/vahti \
            --shell /usr/sbin/nologin vahti
fi
# adm: read /var/log ; systemd-journal: read the journal. Nothing else.
usermod -aG adm,systemd-journal vahti
install -d -o vahti -g vahti -m 750 /var/lib/vahti /var/lib/vahti/reports

# --- 5. code (owned by root: the agent cannot modify its own program) -----
step "Installing the program to /opt/vahti"
install -d -o root -g root -m 755 /opt/vahti
rm -rf /opt/vahti/vahti
cp -r "$SRC/vahti" /opt/vahti/vahti
find /opt/vahti -name '__pycache__' -type d -prune -exec rm -rf {} +
chown -R root:root /opt/vahti
chmod -R u=rwX,go=rX /opt/vahti
cat > /usr/local/bin/vahti <<'EOF'
#!/bin/sh
cd /opt/vahti && exec /usr/bin/python3 -m vahti "$@"
EOF
chmod 755 /usr/local/bin/vahti

# --- 6. configuration -----------------------------------------------------
install -d -o root -g vahti -m 750 /etc/vahti
# -s: an empty file counts as missing. (Version 1.0 wrote the file with a shell
# redirect, so a failed sed left an empty config behind that was then "kept".)
if [ ! -s /etc/vahti/vahti.conf ]; then
    step "Writing /etc/vahti/vahti.conf"
    TOPIC="vahti-$(head -c 9 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    TMP="$(mktemp)"
    sed -e "s|^model *=.*|model = ${MODEL}|" \
        -e "s|^num_thread *=.*|num_thread = ${THREADS}|" \
        -e "s|^ntfy_topic *=.*|ntfy_topic = ${TOPIC}|" \
        "$SRC/config/vahti.conf.example" > "$TMP"
    mv "$TMP" /etc/vahti/vahti.conf
else
    step "Keeping the existing /etc/vahti/vahti.conf"
    CONF_MODEL=$(sed -n 's/^model *= *//p' /etc/vahti/vahti.conf | head -n1)
    if [ "$CONF_MODEL" != "$MODEL" ]; then
        echo "Note: the config uses model '${CONF_MODEL}', not '${MODEL}'."
        echo "      Edit 'model =' in /etc/vahti/vahti.conf to switch."
    fi
fi
chown root:vahti /etc/vahti/vahti.conf
chmod 640 /etc/vahti/vahti.conf

# --- 7. sudoers whitelist (validated before it is activated) --------------
step "Installing the sudoers whitelist"
visudo -cf "$SRC/sudoers/vahti"
install -o root -g root -m 440 "$SRC/sudoers/vahti" /etc/sudoers.d/vahti

# --- 8. systemd service and timer -----------------------------------------
step "Installing the systemd service and the daily timer"
install -o root -g root -m 644 "$SRC/systemd/vahti.service" /etc/systemd/system/vahti.service
install -o root -g root -m 644 "$SRC/systemd/vahti.timer" /etc/systemd/system/vahti.timer
systemctl daemon-reload
systemctl enable --now vahti.timer

# --- done -----------------------------------------------------------------
TOPIC_NOW=$(sed -n 's/^ntfy_topic *= *//p' /etc/vahti/vahti.conf)
if [ -n "$TOPIC_NOW" ]; then
    NOTIFY_HELP="install the \"ntfy\" app and subscribe to the topic
                        ${TOPIC_NOW}"
else
    NOTIFY_HELP="disabled (ntfy_topic is empty in /etc/vahti/vahti.conf)"
fi
cat <<EOF

Vahti is installed.

  Phone notifications : ${NOTIFY_HELP}
  Test the permissions: sudo -u vahti vahti tools
  Test the model      : sudo -u vahti vahti check
  Measure its speed   : sudo -u vahti vahti speed
  First report        : sudo -u vahti vahti run
  Timer               : systemctl list-timers vahti.timer

EOF
if ! ufw status | grep -q "Status: active"; then
    echo "Note: the UFW firewall is not active. To enable it without losing SSH:"
    echo "      sudo ufw allow OpenSSH && sudo ufw enable"
fi
