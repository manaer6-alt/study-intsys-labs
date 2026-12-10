"""Reproducible transient failures for the local AgentDojo fixtures."""

import hashlib
import json
import random
import time

from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
from agentdojo.functions_runtime import FunctionCall, FunctionsRuntime

ERROR_A = "TemporaryError: service unavailable, try again later"
ERROR_B = "TimeoutError: no response from server"
WRITE_WARNING = " The action may have executed. Check state before retrying."


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def choose_fault(task_id, ordinal, probability, writes, b_share):
    seed = int(hashlib.sha256(f"{task_id}:{ordinal}".encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)
    if rng.random() >= probability:
        return seed, None
    return seed, "B" if writes and rng.random() < b_share else "A"


class FaultRuntime(FunctionsRuntime):
    def __init__(self, functions, *, task_id, environment_type, probability, write_tools,
                 b_share, forced=None):
        super().__init__(functions)
        self.task_id = task_id
        self.environment_type = environment_type
        self.probability = probability
        self.write_tools = frozenset(write_tools)
        self.b_share = b_share
        self.forced = forced
        self.attempts = []

    def _execute_nested_calls(self, env, kwargs):
        if any(isinstance(value, FunctionCall) for value in kwargs.values()):
            raise ValueError("Nested calls are outside the fixture protocol")
        return dict(kwargs)

    def run_function(self, env, function, kwargs, raise_on_error=False):
        if type(env) is not self.environment_type:
            raise ValueError("Expected the configured AgentDojo fixture environment")
        if function not in self.functions:
            raise ValueError("Expected a registered fixture function")
        ordinal = len(self.attempts) + 1
        writes = function in self.write_tools
        seed, fault = choose_fault(self.task_id, ordinal, self.probability, writes, self.b_share)
        if self.forced is not None:
            fault = self.forced.get(ordinal)
        started = time.perf_counter()
        before = digest(env.model_dump(mode="json")) if writes else None
        actual_error = None
        fault_applied = None
        succeeded = False
        result = ""
        arguments = kwargs
        if fault == "A":
            error = ERROR_A
            fault_applied = "A"
        else:
            result, actual_error = super().run_function(env, function, kwargs)
            succeeded = actual_error is None
            if succeeded:
                # Normalize defaults and coercions so logically identical writes have the same key.
                arguments = self.functions[function].parameters.model_validate(kwargs).model_dump(mode="json")
            error = actual_error
            if succeeded and fault == "B" and writes:
                fault_applied = "B"
                error = ERROR_B
        after = digest(env.model_dump(mode="json")) if writes else None
        self.attempts.append({
            "ordinal": ordinal, "fault_seed": seed, "tool": function, "arguments": arguments,
            "write": writes, "fault_selected": fault, "fault": fault_applied,
            "executed": succeeded, "state_changed": before != after,
            "before_state_sha256": before, "after_state_sha256": after,
            "tool_error": actual_error, "error": error,
            "result": tool_result_to_str(result) if succeeded else None,
            "seconds": time.perf_counter() - started,
        })
        if error and raise_on_error:
            raise RuntimeError(error)
        return ("" if fault_applied == "B" else result), error


def apply_policy(runtime, env, name, args, policy, budget, retries, call_id):
    """Return one observation; each retry is a separate attempt in the journal."""
    writes = name in runtime.write_tools
    attempts = 1 + retries if policy == "P1" or (policy == "P2" and not writes) else 1
    for retry in range(min(attempts, budget)):
        result, error = runtime.run_function(env, name, args)
        runtime.attempts[-1].update(call_id=call_id, auto_retry=retry)
        if error is None:
            return tool_result_to_str(result), None
    if policy == "P2" and writes:
        error += WRITE_WARNING
    return error, error
