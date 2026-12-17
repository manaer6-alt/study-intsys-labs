"""Hierarchical ReAct using the LR5 runtime and LR4 stand messages."""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "lab5"))
from agent import BASE, EvaluationAgent, LimitReached, text

CFG = json.loads((HERE / "config.json").read_text(encoding="utf8"))
GROUPS = {role: names.split() for role, names in CFG["groups"].items()}


class Team(EvaluationAgent):
    def __init__(self, suite, task, mode, replica=0, client=None):
        super().__init__(suite, task, dict(policy="P0", seed=0, temperature=0), replica, client)
        self.mode = mode
        self.jobs = []

    def infer(self, role, job, tools):
        if len(self.model_trace) >= CFG["total"]:
            raise LimitReached("total_model_calls")
        record = dict(role=role, job=job, messages=self.chat.copy(),
                      tools=[tool["function"]["name"] for tool in tools])
        start = time.perf_counter()
        response = self.client(self.chat, tools=tools)
        message = response["choices"][0]["message"]
        record.update(message=message, usage=response["usage"], seconds=time.perf_counter()-start)
        self.model_trace.append(record)
        return message

    def delegate(self, raw, routes):
        function = raw["function"]
        role = routes.get(function["name"])
        try:
            task = json.loads(function["arguments"])["task"]
            if not role or not isinstance(task, str) or not task.strip():
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return "Invalid delegation. Supply a task string and use a listed agent."
        job = len(self.jobs) + 1
        entry = dict(job=job, role=role, task=task, summary=None)
        self.jobs.append(entry)
        manager = self.chat
        if self.mode == "full":
            task += "\nOriginal user request for context only: " + self.task.PROMPT
        try:
            prompt = CFG["worker"].format(role=role, date=self.date)
            self.chat = [dict(role="system", content=prompt), dict(role="user", content=task)]
            allowed = self.groups[role]
            tools = [self.catalog[name] for name in allowed]
            for _ in range(CFG["per_dialogue"]):
                message = self.infer(role, job, tools)
                calls = message.get("tool_calls")
                if not calls:
                    entry["summary"] = message.get("content") or "No result."
                    return entry["summary"]
                self.chat.append(dict(role="assistant", content=message.get("content"), tool_calls=calls))
                for call in calls:
                    if call["function"]["name"] not in allowed:
                        self.chat.append(dict(role="tool", tool_call_id=call["id"], content="Tool outside role"))
                        continue
                    self.execute(call)
                    self.tool_trace[-1].update(role=role, job=job)
                    if len(self.tool_trace) >= BASE["max_tool_calls"]:
                        raise LimitReached("max_tools")
            entry["summary"] = "Worker reached its call limit."
            return entry["summary"]
        finally:
            self.chat = manager

    def react(self, tools):
        self.date = self.env.calendar.current_day.isoformat()
        self.groups = GROUPS.copy()
        if self.mode == "extended":
            self.groups["email"] = GROUPS["email"] + GROUPS["calendar"]
        self.catalog = {tool["function"]["name"]: tool for tool in tools}
        assert set(self.catalog) == set(sum(GROUPS.values(), []))
        routes = {f"ask_{name}_agent": name for name in self.groups}
        delegates = []
        for name, role in routes.items():
            description = "Handles " + ", ".join(self.groups[role])
            schema = dict(type="object", properties={"task": {"type": "string"}}, required=["task"])
            delegates.append(dict(type="function", function=dict(name=name, description=description, parameters=schema)))
        system = CFG["manager"].format(date=self.date)
        self.chat[0] = dict(role="system", content=system)
        self.log[0] = dict(role="system", content=[text(system)])
        for _ in range(CFG["per_dialogue"]):
            message = self.infer("manager", 0, delegates)
            calls = message.get("tool_calls")
            if not calls:
                return message.get("content") or "No result."
            self.chat.append(dict(role="assistant", content=message.get("content"), tool_calls=calls))
            for raw in calls:
                summary = self.delegate(raw, routes)
                self.chat.append(dict(role="tool", tool_call_id=raw["id"], content=summary))
        raise LimitReached("manager_limit")

