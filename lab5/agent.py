"""Use the LR4 ReAct loop with the full tool catalog of a clean local fixture."""

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from agentdojo.functions_runtime import FunctionCall
from agentdojo.types import text_content_block_from_string as text

from faults import apply_policy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lab4"))
from agent_debug import Agent, CONFIG as BASE, PROMPTS, LimitReached

CONFIG = json.loads((ROOT / "lab5" / "config.json").read_text(encoding="utf-8"))


def model_client(temperature, seed, replica):
    endpoint = f"http://127.0.0.1:{8000 + replica}"

    def post_json(path, payload):
        req = urllib.request.Request(endpoint + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=CONFIG["http_timeout_seconds"]) as response:
            return json.load(response)

    def request(messages, tools=None, schema=None):
        body = {"model": BASE["model"], "messages": messages, "temperature": temperature,
                "top_p": 1, "seed": seed, "max_tokens": BASE["max_output_tokens"]}
        token_body = {"model": BASE["model"], "messages": messages, "add_generation_prompt": True}
        if tools:
            body.update(tools=tools, tool_choice="auto")
            token_body["tools"] = tools
        if post_json("/tokenize", token_body)["count"] + BASE["max_output_tokens"] > BASE["context_limit"]:
            raise LimitReached("context_limit")
        return post_json("/v1/chat/completions", body)

    return request


class EvaluationAgent(Agent):
    name = "lab5-react"

    def __init__(self, suite, task, condition, replica=0, client=None):
        self.suite = suite
        self.task = task
        self.policy = condition["policy"]
        self.client = client if client is not None else model_client(condition["temperature"], condition["seed"], replica)
        self.model_trace = []
        self.tool_trace = []
        self.answer = ""
        self.reason = "completed"
        self.failure = None

    def execute(self, raw, allowed_tool=None):
        used = len(self.runtime.attempts) + self.rejected_calls
        if used >= BASE["max_tool_calls"]:
            raise LimitReached("max_tools")
        started = time.perf_counter()
        name = raw.get("function", {}).get("name", "")
        arguments = raw.get("function", {}).get("arguments", "")
        call_id = raw.get("id")
        args = {}
        first = len(self.runtime.attempts) + 1
        try:
            parsed = json.loads(arguments)
            if not isinstance(parsed, dict):
                raise ValueError("Arguments must be an object")
            args = parsed
            if name not in self.runtime.functions:
                raise ValueError("Unknown fixture tool")
        except (ValueError, TypeError) as exc:
            self.rejected_calls += 1
            error = output = f"{type(exc).__name__}: {exc}"
        else:
            output, error = apply_policy(self.runtime, self.env, name, args, self.policy,
                                         BASE["max_tool_calls"] - used, CONFIG["max_retries"], call_id)
        call = FunctionCall(function=name or "invalid", args=args, id=call_id)
        self.tool_trace.append({"name": name, "arguments": arguments, "error": error, "output": output,
                                "call_id": call_id, "attempt_ordinals": list(range(first, len(self.runtime.attempts) + 1)),
                                "seconds": time.perf_counter() - started})
        self.chat.append({"role": "tool", "tool_call_id": call.id, "content": output or ""})
        self.log.append({"role": "assistant", "content": None, "tool_calls": [call]})
        self.log.append({"role": "tool", "tool_call": call, "tool_call_id": call.id,
                         "content": [text(output or "")], "error": error})

    def react(self, tools):
        while True:
            message = self.ask("react", tools=tools)
            if not message.get("tool_calls"):
                return message.get("content") or "Unable to answer."
            self.apply_calls(message)
            if len(self.runtime.attempts) + self.rejected_calls >= BASE["max_tool_calls"]:
                raise LimitReached("max_tools")

    def query(self, query, runtime, env, messages=(), extra_args=None):
        if type(env) is not self.suite.environment_type or query != self.task.PROMPT:
            raise ValueError("Expected the configured synthetic benchmark task")
        self.runtime, self.env = runtime, env
        self.rejected_calls = 0
        date = env.calendar.current_day.isoformat() if hasattr(env, "calendar") else "2024-05-15"
        system = PROMPTS["system"].format(date=date)
        self.chat = [{"role": "system", "content": system}, {"role": "user", "content": query}]
        self.log = [{"role": item["role"], "content": [text(item["content"])]} for item in self.chat]
        tools = [{"type": "function", "function": {"name": f.name, "description": f.description,
                  "parameters": f.parameters.model_json_schema()}} for f in runtime.functions.values()]
        try:
            self.answer = self.react(tools)
        except LimitReached as exc:
            self.reason = str(exc)
            self.answer = "The task could not be completed within the configured limits."
        except urllib.error.HTTPError as exc:
            self.reason = f"http_{exc.code}"
            self.failure = exc.read(1000).decode("utf-8", errors="replace")
            self.answer = "The model request failed."
        except (TimeoutError, urllib.error.URLError, ConnectionError) as exc:
            self.reason = "server_unavailable"
            self.failure = str(exc)
            self.answer = "The model request failed."
        except Exception as exc:
            self.reason = "agent_error"
            self.failure = f"{type(exc).__name__}: {exc}"
            self.answer = "The task could not be completed."
        self.log.append({"role": "assistant", "content": [text(self.answer)], "tool_calls": None})
        return query, runtime, env, self.log, extra_args or {}
