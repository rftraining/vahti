#!/usr/bin/env bash
# Vahti installer for Ubuntu Server. Run from the repository folder:
#   sudo ./install.sh
# Optional: choose the model yourself, e.g.  sudo MODEL=qwen2.5:1.5b ./install.sh
set -euo pipefail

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
# An existing config is kept (step 6), so download the model it names.
if [ -z "${MODEL:-}" ] && [ -s /etc/vahti/vahti.conf ]; then
    MODEL=$(sed -n 's/^model *= *//p' /etc/vahti/vahti.conf | head -n1)
fi
if [ -z "${MODEL:-}" ]; then
    if [ "$RAM_MB" -lt 5500 ]; then MODEL="qwen2.5:1.5b"; else MODEL="qwen2.5:3b"; fi
fi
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
  First report        : sudo -u vahti vahti run
  Timer               : systemctl list-timers vahti.timer

EOF
if ! ufw status | grep -q "Status: active"; then
    echo "Note: the UFW firewall is not active. To enable it without losing SSH:"
    echo "      sudo ufw allow OpenSSH && sudo ufw enable"
fi
