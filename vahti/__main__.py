"""Command line interface: python3 -m vahti <command>"""

import argparse
import datetime
import json
import os
import socket
import sys
import time

from . import __version__, config, notify, orchestrator
from . import tools as toolbox
from .llm import LLMError, Metrics, OllamaClient


def _state_dir(cfg):
    path = cfg.get("paths", "state_dir")
    try:
        os.makedirs(os.path.join(path, "reports"), exist_ok=True)
        if os.access(path, os.W_OK):
            return path
    except OSError:
        pass
    fallback = os.path.abspath("vahti-state")
    os.makedirs(os.path.join(fallback, "reports"), exist_ok=True)
    print(f"note: {path} is not writable, using {fallback}", file=sys.stderr)
    return fallback


def _client(cfg):
    return OllamaClient(cfg.get("llm", "host"), cfg.get("llm", "model"),
                        cfg.get("llm", "num_ctx"), cfg.get("llm", "timeout"), Metrics(),
                        cfg.get("llm", "num_thread"))


def run_once(cfg, mode, expect=(), push=True, quiet=False):
    """Run one inspection. Returns the metrics record."""
    hostname = socket.gethostname()
    client = _client(cfg)
    started = time.monotonic()
    report, raw, findings = orchestrator.MODES[mode](client, cfg, hostname)
    duration = round(time.monotonic() - started, 1)
    status = orchestrator.parse_status(report)
    # What the status should be according to the tools' own verdicts (no AI).
    expected_status = toolbox.facts_status(raw)
    note = ""
    if status != expected_status:
        note = (f"Note: the automatic checks say {expected_status}, "
                f"the AI report says {status}. Trust the checks.")
    # The severity labels written by the model are not reliable, so every
    # report and notification starts with this list, built without any AI.
    checks = (f"## Checks: {expected_status} (computed by code, not by the AI)\n"
              + toolbox.checks_summary(raw))
    now = datetime.datetime.now()

    state = _state_dir(cfg)
    path = os.path.join(state, "reports", f"{now:%Y-%m-%d_%H%M%S}_{mode}.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(f"# Vahti report for {hostname}\n\n"
                     f"{now:%Y-%m-%d %H:%M} | mode: {mode} | model: {client.model} | "
                     f"{duration} s | vahti {__version__}\n\n"
                     f"{checks}\n\n## AI analysis\n\n"
                     + (f"> {note}\n\n" if note else "") + f"{report}\n")
        for name, text in findings.items():
            handle.write(f"\n---\n## Intermediate findings: {name} agent\n\n{text}\n")
        handle.write("\n---\n## Appendix: raw tool data (not written by the AI)\n")
        for name, text in raw.items():
            handle.write(f"\n### {name}\n```\n{text}\n```\n")

    record = {
        "time": now.isoformat(timespec="seconds"),
        "version": __version__,
        "mode": mode,
        "model": client.model,
        "duration_s": duration,
        "status": status,
        "format_ok": status != "UNKNOWN",
        "status_expected": expected_status,
        "status_correct": status == expected_status,
        "tools_used": len(raw),
        "report_chars": len(report),
        **client.metrics.data,
    }
    if expect:
        lowered = report.lower()
        record["expected"] = {word: word.lower() in lowered for word in expect}
    with open(os.path.join(state, "metrics.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")

    if not quiet:
        print(checks)
        print("\n## AI analysis\n")
        print(report)
        if note:
            print("\n" + note)
        print(f"\n[{mode}] status={status} (checks say {expected_status}) time={duration}s llm_calls={record['llm_calls']} "
              f"tool_calls={record['tool_calls']} invalid={record['invalid_tool_calls']} "
              f"fallbacks={record['forced_fallbacks']}")
        print(f"saved: {path}")
    if push:
        # Title and priority follow the checks, not the AI.
        sent, detail = notify.send(cfg, hostname, expected_status,
                                   checks + "\n\n## AI analysis\n\n"
                                   + (note + "\n\n" if note else "") + report)
        if not quiet:
            print("notification: " + ("sent" if sent else f"not sent ({detail})"))
    return record


def cmd_run(cfg, args):
    run_once(cfg, args.mode, args.expect, push=not args.no_notify)


def cmd_tools(cfg, args):
    """Print every tool's raw result. No AI involved - tests the permissions."""
    for name in toolbox.TOOLS:
        print(f"=== {name} ===\n{toolbox.execute(name, {}, cfg)}\n")


def cmd_check(cfg, args):
    client = _client(cfg)
    models = client.models()
    print(f"Ollama reachable at {client.host}; local models: {', '.join(models) or 'none'}")
    if not any(m == client.model or m.startswith(client.model + ":") or
               client.model == m.split(":")[0] for m in models):
        print(f"ERROR: model '{client.model}' is not installed (ollama pull {client.model})")
        return 1
    print(f"Model '{client.model}' is installed.")
    reply = client.chat([{"role": "user", "content": "Answer with the single word: ready"}])
    print("Test answer:", (reply.get("content") or "").strip()[:60])
    return 0


def cmd_speed(cfg, args):
    """Measure the generation speed. install.sh reads the first word."""
    client = _client(cfg)
    rate = client.speed(timeout=args.timeout)
    print(f"{rate:.1f} tokens/s (model {client.model}, "
          f"num_thread {client.num_thread or 'auto'})")
    return 0


def cmd_bench(cfg, args):
    for i in range(args.runs):
        for mode in ("single", "multi"):
            print(f"run {i + 1}/{args.runs} mode={mode} ...", flush=True)
            try:
                rec = run_once(cfg, mode, args.expect, push=False, quiet=True)
            except LLMError as exc:
                # One slow answer must not throw away an hour of measurements.
                print(f"  FAILED: {exc} (run skipped)")
                continue
            print(f"  status={rec['status']} (checks say {rec['status_expected']}) time={rec['duration_s']}s "
                  f"tool_calls={rec['tool_calls']} fallbacks={rec['forced_fallbacks']}")
    print()
    cmd_stats(cfg, args)


def cmd_stats(cfg, args):
    path = os.path.join(_state_dir(cfg), "metrics.jsonl")
    if not os.path.exists(path):
        print("no runs recorded yet")
        return
    groups = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = (rec.get("version", "1.0.0"), rec["model"], rec["mode"])
            groups.setdefault(key, []).append(rec)

    def avg(records, key):
        return sum(r.get(key, 0) for r in records) / len(records)

    header = ("version", "model", "mode", "runs", "time_s", "llm_calls", "tools_used",
              "invalid", "text_calls", "fallbacks", "tokens", "format_ok", "status_ok",
              "detected")
    rows = [header]
    for (version, model, mode), recs in sorted(groups.items()):
        expected = [v for r in recs for v in r.get("expected", {}).values()]
        detected = f"{100 * sum(expected) / len(expected):.0f}%" if expected else "-"
        graded = [r["status_correct"] for r in recs if "status_correct" in r]
        status_ok = f"{100 * sum(graded) / len(graded):.0f}%" if graded else "-"
        rows.append((
            version, model, mode, str(len(recs)),
            f"{avg(recs, 'duration_s'):.0f}",
            f"{avg(recs, 'llm_calls'):.1f}",
            f"{avg(recs, 'tools_used'):.1f}/8",
            f"{avg(recs, 'invalid_tool_calls'):.1f}",
            f"{avg(recs, 'text_tool_calls'):.1f}",
            f"{avg(recs, 'forced_fallbacks'):.1f}",
            f"{avg(recs, 'prompt_tokens') + avg(recs, 'completion_tokens'):.0f}",
            f"{100 * avg(recs, 'format_ok'):.0f}%",
            status_ok,
            detected,
        ))
    if getattr(args, "csv", False):
        for row in rows:
            print(",".join(row))
        return
    widths = [max(len(row[i]) for row in rows) for i in range(len(header))]
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vahti", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", help="path to vahti.conf")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="inspect the server and write a report")
    run.add_argument("--mode", choices=sorted(orchestrator.MODES), default="multi")
    run.add_argument("--no-notify", action="store_true", help="do not send a push message")
    run.add_argument("--expect", action="append", default=[], metavar="WORD",
                     help="word that should appear in the report (for tests, repeatable)")
    run.set_defaults(func=cmd_run)

    sub.add_parser("tools", help="print raw tool results without any AI").set_defaults(func=cmd_tools)
    sub.add_parser("check", help="check that Ollama and the model work").set_defaults(func=cmd_check)

    speed = sub.add_parser("speed", help="measure the model speed in tokens per second")
    speed.add_argument("--timeout", type=int, default=120, metavar="SECONDS",
                       help="give up after this many seconds (default: 120)")
    speed.set_defaults(func=cmd_speed)

    bench = sub.add_parser("bench", help="run both modes several times and compare")
    bench.add_argument("--runs", type=int, default=3)
    bench.add_argument("--expect", action="append", default=[], metavar="WORD")
    bench.add_argument("--csv", action="store_true")
    bench.set_defaults(func=cmd_bench)

    stats = sub.add_parser("stats", help="summarise all recorded runs")
    stats.add_argument("--csv", action="store_true")
    stats.set_defaults(func=cmd_stats)

    args = parser.parse_args(argv)
    cfg = config.load(args.config)
    try:
        return args.func(cfg, args) or 0
    except LLMError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
