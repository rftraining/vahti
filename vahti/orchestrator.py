"""Two ways to produce the same daily report.

single : one agent owns all eight tools and writes the report itself.
multi  : an orchestrator hands a narrow task to two specialists (system,
         security), each with only four tools, then a writer agent without
         any tool merges their findings.

The orchestrator itself is ordinary Python, not a model: which specialist runs
when is a decision that should not depend on a 3B model's mood.
"""

import re

from .agents import Agent

SYSTEM_TOOLS = ["disk_usage", "memory_and_load", "failed_services", "journal_errors"]
SECURITY_TOOLS = ["ssh_logins", "firewall_status", "listening_ports", "pending_updates"]

RULES = (
    "Rules: use ONLY facts that appear in tool results. Never invent numbers, "
    "IP addresses or service names. If a tool result says 'unavailable', say so."
)

REPORT_FORMAT = (
    "Write the report in exactly this format:\n"
    "STATUS: OK or WARNING or CRITICAL\n"
    "## Summary\n(two sentences)\n"
    "## Findings\n(bullets, each starting with [OK], [WARNING] or [CRITICAL])\n"
    "## Recommended actions\n(at most three bullets, or 'None')\n"
    "Severity guide: CRITICAL = disk above threshold, failed service, or firewall "
    "inactive. WARNING = failed SSH logins, error log entries, security updates "
    "pending or reboot required. Otherwise OK. Maximum 200 words."
)

SPECIALIST_FORMAT = (
    "Call each of your tools once, then answer with a short bullet list. "
    "Start every bullet with [OK], [WARNING] or [CRITICAL] and include the exact "
    "numbers and names from the tool results. No introduction, no advice."
)

_STATUS = re.compile(r"^\W*STATUS\W*\s*(OK|WARNING|CRITICAL)\b", re.IGNORECASE | re.MULTILINE)


def parse_status(report):
    """Extract the status line. UNKNOWN means the model broke the format."""
    match = _STATUS.search(report or "")
    return match.group(1).upper() if match else "UNKNOWN"


def run_single(client, cfg, hostname):
    raw = {}
    agent = Agent(
        "generalist",
        f"You are a Linux system administrator checking the server '{hostname}'. "
        f"Call every tool once to inspect the server, then write the daily report. "
        f"{RULES}\n{REPORT_FORMAT}",
        SYSTEM_TOOLS + SECURITY_TOOLS, client, cfg, raw,
    )
    report = agent.run("Inspect the server now and write today's report.")
    return report, raw, {}


def run_multi(client, cfg, hostname):
    raw = {}
    system_agent = Agent(
        "system",
        f"You are a Linux operations specialist checking the server '{hostname}'. "
        f"You look at disks, memory, failed services and error logs. {RULES}\n{SPECIALIST_FORMAT}",
        SYSTEM_TOOLS, client, cfg, raw,
    )
    security_agent = Agent(
        "security",
        f"You are a Linux security specialist checking the server '{hostname}'. "
        f"You look at SSH logins, the firewall, open ports and pending updates. "
        f"{RULES}\n{SPECIALIST_FORMAT}",
        SECURITY_TOOLS, client, cfg, raw,
    )
    writer = Agent(
        "writer",
        f"You are the editor of the daily report for the server '{hostname}'. You receive "
        f"findings from two specialists. Merge them; do not add anything that is not in "
        f"their findings. {REPORT_FORMAT}",
        [], client, cfg, raw,
    )
    findings = {
        "system": system_agent.run("Check the health of the system now."),
        "security": security_agent.run("Check the security state of the server now."),
    }
    report = writer.run(
        "Findings from the system specialist:\n" + findings["system"]
        + "\n\nFindings from the security specialist:\n" + findings["security"]
        + "\n\nWrite today's report."
    )
    return report, raw, findings


MODES = {"single": run_single, "multi": run_multi}
