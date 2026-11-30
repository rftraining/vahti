#!/usr/bin/env python3
"""A fake Ollama server for developing Vahti without a model.

It imitates the ways a small model behaves, selected with MOCK_BEHAVIOUR:
  good      - calls every offered tool properly, then answers
  text      - writes its tool call as JSON text instead of a real call
  wrongtool - first calls a tool that does not exist
  lazy      - never calls a tool, answers straight away
  noformat  - like good, but ignores the report format

Usage:  MOCK_BEHAVIOUR=good python3 tests/mock_ollama.py 11500
        VAHTI_LLM_HOST=http://127.0.0.1:11500 python3 -m vahti run --no-notify
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

BEHAVIOUR = os.environ.get("MOCK_BEHAVIOUR", "good")
REPORT = ("STATUS: WARNING\n## Summary\nMock report.\n## Findings\n"
          "- [WARNING] 12 failed SSH logins from 127.0.0.1 (intruder1)\n"
          "## Recommended actions\n- None")


class Handler(BaseHTTPRequestHandler):
    def _send(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"models": [{"name": "mock:latest"}]})

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tools = [t["function"]["name"] for t in request.get("tools", [])]
        history = request["messages"]
        tool_results = [m for m in history if m["role"] == "tool"]
        message = {"role": "assistant", "content": ""}

        def calls(names):
            return [{"function": {"name": n, "arguments": {}}} for n in names]

        if tools and not tool_results and BEHAVIOUR != "lazy":
            if BEHAVIOUR == "text":
                message["content"] = json.dumps({"name": tools[0], "arguments": {"hours": "many"}})
            elif BEHAVIOUR == "wrongtool":
                message["tool_calls"] = calls(["run_shell"])
            else:
                message["tool_calls"] = calls(tools)
        elif tools and BEHAVIOUR == "wrongtool" and len(tool_results) == 1:
            message["tool_calls"] = calls(tools)
        elif request.get("format") and BEHAVIOUR != "noformat":
            message["content"] = json.dumps({
                "status": "CRITICAL", "summary": "Mock report.",
                "findings": [{"severity": "OK", "text": "disk fine"},
                             {"severity": "CRITICAL", "text": "12 failed SSH logins (intruder1)"}],
                "actions": ["a", "b", "c", "d"]})
        else:
            message["content"] = "Everything looks fine." if BEHAVIOUR == "noformat" else REPORT
        self._send({"message": message, "prompt_eval_count": 100, "eval_count": 20,
                    "eval_duration": 2_000_000_000})  # 20 tokens in 2 s

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 11500
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
