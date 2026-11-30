"""Unit tests for the Ollama client (no server needed).  Run:  python3 -m unittest -v"""

import unittest

from vahti import llm


class FakeClient(llm.OllamaClient):
    """Records the request instead of sending it."""

    def __init__(self, reply, **kwargs):
        super().__init__("http://127.0.0.1:1", "mock", **kwargs)
        self.reply = reply
        self.sent = []

    def _request(self, path, payload=None, timeout=None):
        self.sent.append((path, payload, timeout))
        return self.reply


class TokensPerSecondTests(unittest.TestCase):
    def test_nanoseconds(self):
        reply = {"eval_count": 20, "eval_duration": 4_000_000_000}
        self.assertAlmostEqual(llm.tokens_per_second(reply), 5.0)

    def test_missing_or_zero_counters(self):
        for reply in ({}, {"eval_count": 20}, {"eval_count": 0, "eval_duration": 10},
                      {"eval_count": 20, "eval_duration": 0},
                      {"eval_count": "x", "eval_duration": 10}, []):
            with self.assertRaises(llm.LLMError):
                llm.tokens_per_second(reply)


class OptionsTests(unittest.TestCase):
    def test_num_thread_only_when_positive(self):
        self.assertNotIn("num_thread", FakeClient({})._options())
        self.assertNotIn("num_thread", FakeClient({}, num_thread="0")._options())
        self.assertEqual(FakeClient({}, num_thread="3")._options()["num_thread"], 3)

    def test_chat_sends_num_thread(self):
        client = FakeClient({"message": {"role": "assistant", "content": "ok"}},
                            num_thread=2)
        client.chat([{"role": "user", "content": "hi"}])
        options = client.sent[0][1]["options"]
        self.assertEqual(options["num_thread"], 2)
        self.assertEqual(options["temperature"], 0)


class SpeedTests(unittest.TestCase):
    def test_speed_request_and_result(self):
        client = FakeClient({"eval_count": 30, "eval_duration": 3_000_000_000},
                            num_thread=3)
        self.assertAlmostEqual(client.speed(timeout=7), 10.0)
        path, payload, timeout = client.sent[0]
        self.assertEqual(path, "/api/chat")
        self.assertEqual(timeout, 7)
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["messages"][0]["content"], llm.SPEED_PROMPT)
        self.assertEqual(payload["options"]["num_thread"], 3)
        self.assertEqual(payload["options"]["num_predict"], llm.SPEED_MAX_TOKENS)
        # the speed test is not part of a report, so it must not count as a run
        self.assertEqual(client.metrics.data["llm_calls"], 0)


if __name__ == "__main__":
    unittest.main()
