"""Unit tests for the pure parsing functions.  Run:  python3 -m unittest -v"""

import json
import unittest

from vahti import orchestrator, tools

SSH_LOG = """\
Invalid user intruder1 from 127.0.0.1 port 40112
Connection closed by invalid user intruder1 127.0.0.1 port 40112 [preauth]
Failed password for invalid user admin from 203.0.113.7 port 2222 ssh2
Failed password for root from 203.0.113.7 port 2223 ssh2
Accepted publickey for alice from 192.168.56.1 port 50000 ssh2: ED25519 SHA256:abc
Server listening on 0.0.0.0 port 22.
"""


class SshTests(unittest.TestCase):
    def test_counts(self):
        level, summary = tools.summarise_ssh(SSH_LOG)
        self.assertEqual(level, "WARNING")
        self.assertIn("Failed SSH login attempts: 3", summary)
        self.assertIn("203.0.113.7 (2)", summary)
        self.assertIn("127.0.0.1 (1)", summary)
        self.assertIn("Successful SSH logins: 1", summary)
        self.assertIn("alice from 192.168.56.1", summary)

    def test_empty(self):
        self.assertEqual(tools.summarise_ssh("")[0], "OK")
        self.assertIn("Failed SSH login attempts: 0", tools.summarise_ssh("")[1])


class JournalTests(unittest.TestCase):
    def test_grouping(self):
        lines = "\n".join([
            json.dumps({"SYSLOG_IDENTIFIER": "kernel", "MESSAGE": "I/O error"}),
            json.dumps({"SYSLOG_IDENTIFIER": "kernel", "MESSAGE": "another"}),
            json.dumps({"SYSLOG_IDENTIFIER": "systemd", "MESSAGE": "Failed to start x"}),
            json.dumps({"SYSLOG_IDENTIFIER": "odd", "MESSAGE": [1, 2, 3]}),  # binary message
            "not json",
        ])
        level, summary = tools.summarise_journal(lines)
        self.assertEqual(level, "WARNING")
        self.assertIn("3 error-level log entries from 2 program(s)", summary)
        self.assertIn("kernel: 2 entries", summary)

    def test_empty(self):
        self.assertEqual(tools.summarise_journal(""), ("OK", "No error-level log entries."))


class PortTests(unittest.TestCase):
    def test_public_and_local(self):
        ss = ("tcp   LISTEN 0 4096   127.0.0.1:11434   0.0.0.0:*\n"
              "tcp   LISTEN 0 128      0.0.0.0:22      0.0.0.0:*\n"
              "tcp   LISTEN 0 128         [::]:22         [::]:*\n"
              "udp   UNCONN 0 0   127.0.0.53%lo:53      0.0.0.0:*\n")
        _, summary = tools.summarise_ports(ss)
        self.assertIn("Reachable from the network: tcp/22", summary)
        self.assertIn("tcp/11434", summary.splitlines()[1])
        self.assertIn("udp/53", summary.splitlines()[1])


class ArgumentTests(unittest.TestCase):
    def test_clamp(self):
        self.assertEqual(tools.clamp_hours({}), (24, False))
        self.assertEqual(tools.clamp_hours({"hours": "12"}), (12, False))
        self.assertEqual(tools.clamp_hours({"hours": 100000}), (168, True))
        self.assertEqual(tools.clamp_hours({"hours": "; rm -rf /"}), (24, True))
        self.assertEqual(tools.clamp_hours({"hours": None}), (24, True))


class StatusTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(orchestrator.parse_status("STATUS: OK\n## Summary"), "OK")
        self.assertEqual(orchestrator.parse_status("**STATUS:** critical\n"), "CRITICAL")
        self.assertEqual(orchestrator.parse_status("Sure!\nSTATUS: WARNING"), "WARNING")
        self.assertEqual(orchestrator.parse_status("All good."), "UNKNOWN")
        self.assertEqual(orchestrator.parse_status(""), "UNKNOWN")


class RenderTests(unittest.TestCase):
    def test_render_sorts_and_limits(self):
        answer = json.dumps({
            "status": "CRITICAL", "summary": "s",
            "findings": [{"severity": "OK", "text": "a"}, {"severity": "CRITICAL", "text": "b"}],
            "actions": ["1", "2", "3", "4"]})
        report = orchestrator.render(answer)
        self.assertTrue(report.startswith("STATUS: CRITICAL"))
        self.assertLess(report.index("[CRITICAL] b"), report.index("[OK] a"))
        self.assertNotIn("- 4", report)
        self.assertEqual(orchestrator.parse_status(report), "CRITICAL")

    def test_render_keeps_broken_answer(self):
        self.assertEqual(orchestrator.render("not json"), "not json")
        self.assertEqual(orchestrator.render('{"status": "FINE", "findings": []}'),
                         '{"status": "FINE", "findings": []}')


class FactsTests(unittest.TestCase):
    def test_highest_verdict_wins(self):
        raw = {"a": "Verdict: OK\nx", "b": "Verdict: CRITICAL\ny", "c": "Verdict: UNKNOWN\nz"}
        self.assertEqual(tools.facts_status(raw), "CRITICAL")

    def test_unknown_counts_as_warning(self):
        ok, unknown, critical = "Verdict: OK\nx", "Verdict: UNKNOWN\nz", "Verdict: CRITICAL\ny"
        self.assertEqual(tools.facts_status({"c": unknown}), "WARNING")
        self.assertEqual(tools.facts_status({"a": ok, "c": unknown}), "WARNING")
        self.assertEqual(tools.facts_status({"b": critical, "c": unknown}), "CRITICAL")
        self.assertEqual(tools.facts_status({"a": ok}), "OK")

    def test_missing_verdict_line_counts_as_warning(self):
        self.assertEqual(tools.facts_status({"a": "Verdict: OK\nx", "d": "plain text"}), "WARNING")
        self.assertEqual(tools.facts_status({"d": ""}), "WARNING")

    def test_no_results(self):
        self.assertEqual(tools.facts_status({}), "UNKNOWN")


class ChecksSummaryTests(unittest.TestCase):
    def test_order_and_flagged_line(self):
        raw = {
            "memory_and_load": "Verdict: OK\nMemory used: 41%\nLoad average: 0.10",
            "firewall_status": "Verdict: UNKNOWN\nunavailable: OSError: no ufw",
            "pending_updates": "Verdict: WARNING\n3 package update(s) pending",
            "disk_usage": ("Verdict: CRITICAL\n"
                           "/boot  21% used\n"
                           "/      91% used  <-- ABOVE THE 85% THRESHOLD\n"
                           "/home  10% used"),
        }
        lines = tools.checks_summary(raw).splitlines()
        self.assertEqual(lines, [
            "- [CRITICAL] disk_usage: /      91% used",
            # UNKNOWN keeps its label but ranks like WARNING, before the OK lines
            "- [UNKNOWN] firewall_status: unavailable: OSError: no ufw",
            "- [WARNING] pending_updates: 3 package update(s) pending",
            "- [OK] memory_and_load: Memory used: 41%",
        ])
        self.assertNotIn("<--", "\n".join(lines))

    def test_result_without_verdict(self):
        self.assertEqual(tools.checks_summary({"a": "", "b": "plain text"}),
                         "- [UNKNOWN] a: no data\n- [UNKNOWN] b: plain text")


if __name__ == "__main__":
    unittest.main()
