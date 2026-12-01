"""Two ways to produce the same daily report.

single : one agent owns all eight tools and writes the report itself.
multi  : an orchestrator hands a narrow task to two specialists (system,
         security), each with only four tools, then a writer agent without
         any tool merges their findings.

The orchestrator itself is ordinary Python, not a model: which specialist runs
when is a decision that should not depend on a 3B model's mood.

Since version 1.1 the final report is requested as JSON that must follow
REPORT_SCHEMA (Ollama structured output) and is turned into Markdown here.
"""

import json
import re

from .agents import Agent
from .tools import LEVELS

SYSTEM_TOOLS = ["disk_usage", "memory_and_load", "failed_services", "journal_errors"]
SECURITY_TOOLS = ["ssh_logins", "firewall_status", "listening_ports", "pending_updates"]

RULES = (
    "Rules: use ONLY facts that appear in tool results. Never invent numbers, IP "
    "addresses or service names. Every tool result starts with a line 'Verdict: OK', "
    "'Verdict: WARNING' or 'Verdict: CRITICAL'. That verdict is the severity of the "
    "finding. Copy it; never raise or lower it yourself. A check whose verdict "
    "is UNKNOWN could not run: report it as WARNING and say that the check was "
    "unavailable."
)

REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": list(LEVELS)},
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": list(LEVELS)},
                    "text": {"type": "string"},
                },
                "required": ["severity", "text"],
            },
        },
        "actions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["status", "summary", "findings", "actions"],
}

REPORT_FORMAT = (
    "Answer with a JSON object: 'status' is the highest severity among the findings; "
    "'summary' is two sentences; 'findings' has one entry per check with its severity "
    "and one sentence containing the exact numbers and names; 'actions' has at most "
    "three concrete actions, and only for WARNING or CRITICAL findings (empty list if "
    "everything is OK)."
)

SPECIALIST_FORMAT = (
    "Call each of your tools once, then answer with a short bullet list, one bullet "
    "per tool. Start every bullet with [OK], [WARNING] or [CRITICAL] (the verdict of "
    "that tool) and include the exact numbers and names. No introduction, no advice."
)

_STATUS = re.compile(r"^\W*STATUS\W*\s*(OK|WARNING|CRITICAL)\b", re.IGNORECASE | re.MULTILINE)


def parse_status(report):
    """Extract the status line. UNKNOWN means the model broke the format."""
    match = _STATUS.search(report or "")
    return match.group(1).upper() if match else "UNKNOWN"


def render(answer):
    """Turn the model's JSON answer into the Markdown report.

    If the answer is not valid JSON the raw text is returned unchanged, and
    parse_status() will then report UNKNOWN for it.
    """
    try:
        data = json.loads(answer)
        status = data["status"]
        findings = data["findings"]
        if status not in LEVELS or not isinstance(findings, list):
            raise ValueError("unexpected structure")
        lines = [f"STATUS: {status}", "", "## Summary", str(data.get("summary", "")).strip(),
                 "", "## Findings"]
        ordered = sorted(
            (f for f in findings if isinstance(f, dict) and f.get("severity") in LEVELS),
            key=lambda f: -LEVELS.index(f["severity"]))
        lines += [f"- [{f['severity']}] {str(f.get('text', '')).strip()}" for f in ordered]
        actions = [str(a).strip() for a in (data.get("actions") or []) if str(a).strip()][:3]
        lines += ["", "## Recommended actions"] + ([f"- {a}" for a in actions] or ["- None"])
        return "\n".join(lines)
    except (ValueError, KeyError, TypeError):
        return answer


def run_single(client, cfg, hostname):
    raw = {}
    agent = Agent(
        "generalist",
        f"You are a Linux system administrator checking the server '{hostname}'. "
        f"Call every tool once to inspect the server, then write the daily report. "
        f"{RULES}\n{REPORT_FORMAT}",
        SYSTEM_TOOLS + SECURITY_TOOLS, client, cfg, raw, final_schema=REPORT_SCHEMA,
    )
    report = render(agent.run("Inspect the server now and write today's report."))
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
        f"findings from two specialists; each finding starts with its severity in square "
        f"brackets. Keep every finding and its severity; do not add anything that is not "
        f"in their findings. {REPORT_FORMAT}",
        [], client, cfg, raw, final_schema=REPORT_SCHEMA,
    )
    findings = {
        "system": system_agent.run("Check the health of the system now."),
        "security": security_agent.run("Check the security state of the server now."),
    }
    report = render(writer.run(
        "Findings from the system specialist:\n" + findings["system"]
        + "\n\nFindings from the security specialist:\n" + findings["security"]
        + "\n\nWrite today's report."
    ))
    return report, raw, findings


MODES = {"single": run_single, "multi": run_multi}
