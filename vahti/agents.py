"""A small tool-calling agent loop with guard rails for small local models.

Three things go wrong with 1-4 billion parameter models, and each has a
counter-measure here that is also counted in the metrics:

  1. the model invents a tool name          -> error message sent back to it
  2. the model writes the call as plain JSON
     text instead of a real tool call       -> parsed and executed anyway
  3. the model answers without calling any
     tool (it would be guessing)            -> all its tools are run for it
"""

import json
import re

from . import tools as toolbox


class Agent:
    def __init__(self, name, system_prompt, tool_names, client, cfg, raw_data):
        self.name = name
        self.system_prompt = system_prompt
        self.tool_names = list(tool_names)
        self.client = client
        self.cfg = cfg
        self.raw_data = raw_data  # shared dict: tool name -> raw result
        self.metrics = client.metrics

    # -- helpers ----------------------------------------------------------

    def _call_tool(self, name, args):
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        if not isinstance(args, dict):
            args = {}
        if "hours" in args:
            _, fixed = toolbox.clamp_hours(args)
            if fixed:
                self.metrics.add("fixed_arguments")
        result = toolbox.execute(name, args, self.cfg)
        self.raw_data[name] = result
        self.metrics.add("tool_calls")
        return result

    def _text_tool_call(self, content):
        """Detect a tool call that the model wrote as JSON text."""
        cleaned = re.sub(r"```(?:json)?|</?tool_call>", "", content or "").strip()
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
        if isinstance(data, dict) and data.get("name") in self.tool_names:
            return {"function": {"name": data["name"],
                                 "arguments": data.get("arguments") or data.get("parameters") or {}}}
        return None

    def _forced_run(self, task):
        """Fallback: run every tool ourselves, then ask only for the analysis."""
        self.metrics.add("forced_fallbacks")
        blocks = []
        for name in self.tool_names:
            if name not in self.raw_data:
                self._call_tool(name, {})
            blocks.append(f"### {name}\n{self.raw_data[name]}")
        message = self.client.chat([
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": task + "\n\nTool results:\n\n" + "\n\n".join(blocks)},
        ])
        return (message.get("content") or "").strip()

    # -- main loop --------------------------------------------------------

    def run(self, task):
        if not self.tool_names:  # e.g. the writer agent
            message = self.client.chat([
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": task},
            ])
            return (message.get("content") or "").strip()

        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": task},
        ]
        schema = toolbox.schema(self.tool_names)
        valid_calls = 0
        max_steps = self.cfg.getint("agent", "max_steps")

        for _ in range(max_steps):
            message = self.client.chat(messages, tools=schema)
            calls = message.get("tool_calls") or []
            if not calls:
                as_text = self._text_tool_call(message.get("content"))
                if as_text:
                    self.metrics.add("text_tool_calls")
                    calls = [as_text]
                    message = {"role": "assistant", "content": "", "tool_calls": calls}
            if not calls:
                if valid_calls == 0:
                    return self._forced_run(task)
                return (message.get("content") or "").strip()

            messages.append(message)
            for call in calls:
                function = call.get("function") or {}
                name = function.get("name", "")
                if name not in self.tool_names:
                    self.metrics.add("invalid_tool_calls")
                    result = (f"error: there is no tool called '{name}'. "
                              f"Available tools: {', '.join(self.tool_names)}")
                else:
                    result = self._call_tool(name, function.get("arguments"))
                    valid_calls += 1
                messages.append({"role": "tool", "tool_name": name, "content": result})

        # Step budget used up while the model was still calling tools.
        if valid_calls == 0:
            return self._forced_run(task)
        messages.append({"role": "user",
                         "content": "Stop calling tools. Write your final answer now."})
        message = self.client.chat(messages)
        return (message.get("content") or "").strip()
