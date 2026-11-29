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


class OllamaClient:
    def __init__(self, host, model, num_ctx=4096, timeout=900, metrics=None):
        self.host = host.rstrip("/")
        self.model = model
        self.num_ctx = int(num_ctx)
        self.timeout = int(timeout)
        self.metrics = metrics or Metrics()

    def _request(self, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.host + path,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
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
            # temperature 0: we want the same facts every morning, not creativity
            "options": {"temperature": 0, "num_ctx": self.num_ctx},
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
