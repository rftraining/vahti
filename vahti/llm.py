"""Minimal client for the Ollama HTTP API (standard library only)."""

import json
import urllib.error
import urllib.request


class LLMError(RuntimeError):
    pass


class Metrics:
    """Counters collected during one run, written to metrics.jsonl."""

    FIELDS = (
        "llm_calls",
        "prompt_tokens",
        "completion_tokens",
        "tool_calls",
        "invalid_tool_calls",
        "text_tool_calls",
        "fixed_arguments",
        "forced_fallbacks",
    )

    def __init__(self):
        self.data = {name: 0 for name in self.FIELDS}

    def add(self, name, amount=1):
        self.data[name] += amount


# Fixed prompt for the speed test: short, no tools, same work on every machine.
SPEED_PROMPT = "Count from 1 to 20, separated by spaces."
SPEED_MAX_TOKENS = 32


def tokens_per_second(reply):
    """Generation speed from Ollama's own counters. eval_duration is given in
    nanoseconds and does not include the time needed to load the model."""
    try:
        count = int(reply.get("eval_count") or 0)
        nanos = int(reply.get("eval_duration") or 0)
    except (AttributeError, TypeError, ValueError):
        count = nanos = 0
    if count <= 0 or nanos <= 0:
        raise LLMError("Ollama reply has no usable eval_count/eval_duration")
    return count / (nanos / 1e9)


class OllamaClient:
    def __init__(self, host, model, num_ctx=4096, timeout=900, metrics=None,
                 num_thread=0):
        self.host = host.rstrip("/")
        self.model = model
        self.num_ctx = int(num_ctx)
        self.timeout = int(timeout)
        self.metrics = metrics or Metrics()
        # 0 = let Ollama decide how many CPU threads to use
        self.num_thread = int(num_thread)

    def _options(self):
        # temperature 0: we want the same facts every morning, not creativity
        options = {"temperature": 0, "num_ctx": self.num_ctx}
        if self.num_thread > 0:
            options["num_thread"] = self.num_thread
        return options

    def _request(self, path, payload=None, timeout=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.host + path,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            raise LLMError(f"Ollama returned HTTP {exc.code}: {body}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMError(f"cannot reach Ollama at {self.host}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise LLMError(f"Ollama sent invalid JSON: {exc}") from exc

    def models(self):
        """Names of the models available locally."""
        tags = self._request("/api/tags")
        return [m.get("name", "") for m in tags.get("models", [])]

    def chat(self, messages, tools=None, fmt=None):
        """One chat round. fmt is an optional JSON schema that the answer must
        follow (Ollama structured output). Returns the assistant message dict."""
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": "10m",
            "options": self._options(),
        }
        if tools:
            payload["tools"] = tools
        if fmt:
            payload["format"] = fmt
        reply = self._request("/api/chat", payload)
        self.metrics.add("llm_calls")
        self.metrics.add("prompt_tokens", int(reply.get("prompt_eval_count") or 0))
        self.metrics.add("completion_tokens", int(reply.get("eval_count") or 0))
        message = reply.get("message")
        if not isinstance(message, dict):
            raise LLMError("Ollama reply has no message")
        return message

    def speed(self, timeout=None):
        """Tokens per second for a short fixed prompt without tools. Uses the
        same options as chat(), so the model stays loaded for the next run."""
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": SPEED_PROMPT}],
            "stream": False,
            "keep_alive": "10m",
            "options": {**self._options(), "num_predict": SPEED_MAX_TOKENS},
        }
        return tokens_per_second(self._request("/api/chat", payload, timeout))
