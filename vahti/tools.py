"""Read-only observation tools.

Security rules for this module:
  * every tool runs a FIXED argument vector - the model never writes a command;
  * no shell is involved (subprocess without shell=True);
  * the only value a model may supply is an integer number of hours, which is
    validated and clamped here;
  * output is summarised and truncated in Python, because small local models
    lose track of long raw logs;
  * every tool also JUDGES its own result (OK / WARNING / CRITICAL) with plain
    rules. Version 1.0 left that judgement to the model, which called a disk
    at 70 % "critical". Code compares numbers; the model writes sentences.
"""

import collections
import json
import os
import re
import shutil
import subprocess

MAX_OUTPUT = 1800
_ENV = {"LC_ALL": "C", "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}


def _run(argv, timeout=30):
    """Run a fixed command. Returns (ok, text)."""
    if shutil.which(argv[0], path=_ENV["PATH"]) is None:
        return False, f"unavailable: {argv[0]} is not installed"
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, env=_ENV
        )
    except subprocess.TimeoutExpired:
        return False, f"unavailable: {argv[0]} timed out after {timeout}s"
    except OSError as exc:
        return False, f"unavailable: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip().splitlines()
        return False, "unavailable: " + (err[0] if err else f"exit code {proc.returncode}")
    return True, proc.stdout.strip()


def clamp_hours(args):
    """Validate the only model-supplied argument. Returns (hours, was_fixed)."""
    raw = (args or {}).get("hours", 24)
    try:
        hours = int(raw)
    except (TypeError, ValueError):
        return 24, True
    clamped = max(1, min(hours, 168))
    return clamped, clamped != hours


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------

def disk_usage(args, cfg):
    ok, out = _run(["df", "-h", "--output=target,size,used,avail,pcent",
                    "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs",
                    "-x", "overlay", "-x", "efivarfs"])
    if not ok:
        return "UNKNOWN", out
    limit = cfg.getint("agent", "disk_warn_percent")
    lines, level = [], "OK"
    for row in out.splitlines()[1:]:
        parts = row.split()
        if len(parts) < 5:
            continue
        target, size, used, avail, pcent = parts[0], parts[1], parts[2], parts[3], parts[4]
        try:
            value = int(pcent.rstrip("%"))
        except ValueError:
            continue
        flag = ""
        if value >= limit:
            flag, level = f"  <-- ABOVE THE {limit}% THRESHOLD", "CRITICAL"
        lines.append(f"{target}: {used} used of {size}, {avail} free ({value}% full){flag}")
    return level, "\n".join(lines) or "no filesystems found"


def memory_and_load(args, cfg):
    try:
        info = {}
        with open("/proc/meminfo") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                info[key] = int(rest.split()[0])  # kB
        with open("/proc/loadavg") as handle:
            load = handle.read().split()[:3]
    except (OSError, ValueError, IndexError) as exc:
        return "UNKNOWN", f"unavailable: {exc}"
    gib = 1024 * 1024
    total = info.get("MemTotal", 0)
    used = total - info.get("MemAvailable", 0)
    swap_total = info.get("SwapTotal", 0)
    swap_used = swap_total - info.get("SwapFree", 0)
    cpus = os.cpu_count() or 1
    pct = round(100 * used / total) if total else 0
    try:
        overloaded = float(load[0]) > 2 * cpus
    except ValueError:
        overloaded = False
    level = "WARNING" if pct >= 90 or overloaded else "OK"
    return level, (
        f"RAM: {used / gib:.1f} GiB used of {total / gib:.1f} GiB ({pct}%)\n"
        f"Swap: {swap_used / gib:.1f} GiB used of {swap_total / gib:.1f} GiB\n"
        f"Load average (1/5/15 min): {' '.join(load)} on {cpus} CPU(s)"
    )


def failed_services(args, cfg):
    ok, out = _run(["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"])
    if not ok:
        return "UNKNOWN", out
    units = [line.split()[0] for line in out.splitlines() if line.strip()]
    if not units:
        return "OK", "No failed systemd units."
    return "CRITICAL", f"{len(units)} failed systemd unit(s): " + ", ".join(units)


def summarise_journal(json_lines):
    """Group error-level journal entries by program. Pure function (testable)."""
    counts = collections.Counter()
    samples = {}
    for line in json_lines.splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        ident = entry.get("SYSLOG_IDENTIFIER") or entry.get("_COMM") or "unknown"
        message = entry.get("MESSAGE")
        if not isinstance(ident, str) or not isinstance(message, str):
            continue
        counts[ident] += 1
        samples.setdefault(ident, message.strip()[:160])
    if not counts:
        return "OK", "No error-level log entries."
    total = sum(counts.values())
    lines = [f"{total} error-level log entries from {len(counts)} program(s):"]
    for ident, count in counts.most_common(6):
        lines.append(f"- {ident}: {count} entries, e.g. \"{samples[ident]}\"")
    return "WARNING", "\n".join(lines)


def journal_errors(args, cfg):
    hours, _ = clamp_hours(args)
    ok, out = _run(["journalctl", "-p", "3", "--since", f"{hours} hours ago",
                    "--no-pager", "-q", "-o", "json"])
    if not ok:
        return "UNKNOWN", out
    level, text = summarise_journal(out)
    return level, f"Last {hours} hours. " + text


_FAILED = re.compile(r"Failed password for (?:invalid user )?(\S+) from (\S+)")
_INVALID = re.compile(r"Invalid user (\S*) from (\S+)")
_ACCEPTED = re.compile(r"Accepted (\S+) for (\S+) from (\S+)")


def summarise_ssh(log_text):
    """Count failed and accepted SSH logins. Pure function (testable)."""
    ips, users = collections.Counter(), collections.Counter()
    accepted = collections.Counter()
    for line in log_text.splitlines():
        match = _FAILED.search(line) or _INVALID.search(line)
        if match:
            users[match.group(1) or "(empty)"] += 1
            ips[match.group(2)] += 1
            continue
        match = _ACCEPTED.search(line)
        if match:
            accepted[f"{match.group(2)} from {match.group(3)}"] += 1
    failed = sum(ips.values())
    lines = [f"Failed SSH login attempts: {failed}"]
    if failed:
        lines.append("Source addresses: " + ", ".join(
            f"{ip} ({n})" for ip, n in ips.most_common(5)))
        lines.append("User names tried: " + ", ".join(
            f"{user} ({n})" for user, n in users.most_common(5)))
    lines.append(f"Successful SSH logins: {sum(accepted.values())}")
    if accepted:
        lines.append("Successful logins: " + ", ".join(
            f"{who} ({n})" for who, n in accepted.most_common(5)))
    return ("WARNING" if failed else "OK"), "\n".join(lines)


def ssh_logins(args, cfg):
    hours, _ = clamp_hours(args)
    # OpenSSH >= 9.8 logs authentication under "sshd-session", older under "sshd".
    ok, out = _run(["journalctl", "-t", "sshd", "-t", "sshd-session",
                    "--since", f"{hours} hours ago", "--no-pager", "-q", "-o", "cat"])
    if not ok:
        return "UNKNOWN", out
    level, text = summarise_ssh(out)
    return level, f"Last {hours} hours. " + text


def pending_updates(args, cfg):
    ok, out = _run(["apt", "list", "--upgradable"], timeout=60)
    if not ok:
        return "UNKNOWN", out
    packages = [line for line in out.splitlines() if "[upgradable from:" in line]
    security = [line for line in packages if "-security" in line.split()[0]]
    reboot = os.path.exists("/var/run/reboot-required")
    text = (f"{len(packages)} package update(s) pending, "
            f"{len(security)} of them security updates.")
    if packages:
        names = ", ".join(line.split("/")[0] for line in packages[:8])
        text += f"\nExamples: {names}"
    text += "\nReboot required: " + ("yes" if reboot else "no")
    return ("WARNING" if security or reboot else "OK"), text


def firewall_status(args, cfg):
    # The only privileged command in the project; whitelisted in /etc/sudoers.d/vahti
    ok, out = _run(["sudo", "-n", "/usr/sbin/ufw", "status"])
    if not ok or not out:
        return "UNKNOWN", out or "unavailable: empty answer from ufw"
    if "Status: active" in out:
        return "OK", out
    return "CRITICAL", out + "\nThe firewall is NOT active."


def summarise_ports(ss_text):
    """Split listening sockets into public and local-only. Pure function."""
    public, local = set(), set()
    for line in ss_text.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        proto, where = parts[0], parts[4]
        addr, _, port = where.rpartition(":")
        addr = addr.split("%")[0]
        target = f"{proto}/{port}"
        if addr.startswith("127.") or addr in ("[::1]", "::1"):
            local.add(target)
        else:
            public.add(target)

    def fmt(items):
        return ", ".join(sorted(items, key=lambda s: (s.split("/")[0], int(s.split("/")[1])
                                                     if s.split("/")[1].isdigit() else 0))) or "none"

    return "OK", (f"Reachable from the network: {fmt(public)}\n"
                  f"Local only (127.0.0.1): {fmt(local - public)}\n"
                  "(informational: open ports are listed, not judged)")


def listening_ports(args, cfg):
    ok, out = _run(["ss", "-H", "-tuln"])
    if not ok:
        return "UNKNOWN", out
    return summarise_ports(out)


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------

_HOURS = {
    "type": "object",
    "properties": {
        "hours": {"type": "integer",
                  "description": "How many hours to look back (1-168). Default 24."}
    },
    "required": [],
}
_NONE = {"type": "object", "properties": {}, "required": []}

TOOLS = {
    "disk_usage": (disk_usage, "Show how full each disk is.", _NONE),
    "memory_and_load": (memory_and_load, "Show RAM, swap and CPU load.", _NONE),
    "failed_services": (failed_services, "List systemd services that have failed.", _NONE),
    "journal_errors": (journal_errors, "Summarise error messages in the system log.", _HOURS),
    "ssh_logins": (ssh_logins, "Count failed and successful SSH logins.", _HOURS),
    "pending_updates": (pending_updates, "Count pending package and security updates.", _NONE),
    "firewall_status": (firewall_status, "Show whether the UFW firewall is active and its rules.", _NONE),
    "listening_ports": (listening_ports, "List network ports that are open on the server.", _NONE),
}


def schema(names):
    """Tool definitions in the format expected by the Ollama chat API."""
    return [
        {"type": "function",
         "function": {"name": name, "description": TOOLS[name][1], "parameters": TOOLS[name][2]}}
        for name in names
    ]


def execute(name, args, cfg):
    """Run one tool by name and return its (truncated) text result."""
    function = TOOLS[name][0]
    try:
        level, text = function(args if isinstance(args, dict) else {}, cfg)
    except Exception as exc:  # a broken tool must never crash the daily report
        level, text = "UNKNOWN", f"unavailable: {type(exc).__name__}: {exc}"
    text = f"Verdict: {level}\n{text}"
    if len(text) > MAX_OUTPUT:
        text = text[:MAX_OUTPUT] + "\n[output truncated]"
    return text


LEVELS = ("OK", "WARNING", "CRITICAL")


def facts_status(raw):
    """Highest verdict among the tool results: the status a correct report
    must have. Computed without any AI, so it can be used to grade the AI.
    A check that could not run (verdict UNKNOWN, or no verdict line at all)
    counts as WARNING: broken monitoring must not look healthy. Only an empty
    set of results gives UNKNOWN."""
    if not raw:
        return "UNKNOWN"
    worst = 0
    for text in raw.values():
        match = re.match(r"Verdict: (\w+)", text)
        level = match.group(1) if match else "UNKNOWN"
        rank = LEVELS.index(level) if level in LEVELS else LEVELS.index("WARNING")
        worst = max(worst, rank)
    return LEVELS[worst]


def checks_summary(raw):
    """One line per check, worst first, built from the tool results only.
    UNKNOWN lines keep their label but are ranked like WARNING."""
    rows = []
    for name, text in raw.items():
        lines = [line for line in text.splitlines() if line.strip()]
        match = re.match(r"Verdict: (\w+)", lines[0]) if lines else None
        level = match.group(1) if match else "UNKNOWN"
        details = lines[1:] if match else lines
        flagged = [line for line in details if "<--" in line]
        detail = (flagged or details or ["no data"])[0].split("  <--")[0].strip()
        order = LEVELS.index(level) if level in LEVELS else LEVELS.index("WARNING")
        rows.append((-order, name, f"- [{level}] {name}: {detail}"))
    return "\n".join(row[2] for row in sorted(rows))
