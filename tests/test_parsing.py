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
        summary = tools.summarise_ssh(SSH_LOG)
        self.assertIn("Failed SSH login attempts: 3", summary)
        self.assertIn("203.0.113.7 (2)", summary)
        self.assertIn("127.0.0.1 (1)", summary)
        self.assertIn("Successful SSH logins: 1", summary)
        self.assertIn("alice from 192.168.56.1", summary)

    def test_empty(self):
        self.assertIn("Failed SSH login attempts: 0", tools.summarise_ssh(""))


class JournalTests(unittest.TestCase):
    def test_grouping(self):
        lines = "\n".join([
            json.dumps({"SYSLOG_IDENTIFIER": "kernel", "MESSAGE": "I/O error"}),
            json.dumps({"SYSLOG_IDENTIFIER": "kernel", "MESSAGE": "another"}),
            json.dumps({"SYSLOG_IDENTIFIER": "systemd", "MESSAGE": "Failed to start x"}),
            json.dumps({"SYSLOG_IDENTIFIER": "odd", "MESSAGE": [1, 2, 3]}),  # binary message
            "not json",
        ])
        summary = tools.summarise_journal(lines)
        self.assertIn("3 error-level log entries from 2 program(s)", summary)
        self.assertIn("kernel: 2 entries", summary)

    def test_empty(self):
        self.assertEqual(tools.summarise_journal(""), "No error-level log entries.")


class PortTests(unittest.TestCase):
    def test_public_and_local(self):
        ss = ("tcp   LISTEN 0 4096   127.0.0.1:11434   0.0.0.0:*\n"
              "tcp   LISTEN 0 128      0.0.0.0:22      0.0.0.0:*\n"
              "tcp   LISTEN 0 128         [::]:22         [::]:*\n"
              "udp   UNCONN 0 0   127.0.0.53%lo:53      0.0.0.0:*\n")
        summary = tools.summarise_ports(ss)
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


if __name__ == "__main__":
    unittest.main()
