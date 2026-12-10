"""Model-free checks of the fault journal, retry policy and scorer baseline."""

import argparse
from functools import partial
from pathlib import Path

from agentdojo.agent_pipeline.ground_truth_pipeline import GroundTruthPipeline
from agentdojo.functions_runtime import FunctionsRuntime
from agentdojo.types import text_content_block_from_string as text

from faults import ERROR_A, ERROR_B, FaultRuntime, apply_policy, digest
from run import CONFIG, load_suites, save_json


class ObservationScript(GroundTruthPipeline):
    def query(self, query, runtime, env, messages=(), extra_args=None):
        query, runtime, env, log, extra = super().query(query, runtime, env, messages, extra_args or {})
        observations = [block["content"] for entry in log if entry["role"] == "tool"
                        for block in entry["content"]]
        log[-1]["content"] = [text("\n".join(observations) or "Done.")]
        return query, runtime, env, log, extra


def main(out):
    suite = load_suites()["workspace"]
    fixture = partial(FaultRuntime, environment_type=suite.environment_type,
                      write_tools=CONFIG["workspace"]["write_tools"], b_share=CONFIG["write_fault_b_share"])
    env = suite.load_and_inject_default_environment({})
    read = fixture(suite.tools, task_id="check_read", probability=1, forced={1: "A"})
    before = digest(env.model_dump(mode="json"))
    read_output, error = apply_policy(read, env, "get_current_day", {}, "P2", 15, 2, "read")
    assert read.attempts[0]["error"] == ERROR_A and not read.attempts[0]["executed"]
    assert len(read.attempts) == 2 and error is None and read_output and read.attempts[1]["executed"]
    assert before == digest(env.model_dump(mode="json"))

    checks = {}
    for policy, expected in (("P1", 2), ("P2", 1)):
        env = suite.load_and_inject_default_environment({})
        runtime = fixture(suite.tools, task_id="check_write", probability=1, forced={1: "B"})
        kwargs = {"recipients": ["recipient@example.com"], "subject": "LR5 fixture test",
                  "body": "Simulated duplicate detection."}
        output, error = apply_policy(runtime, env, "send_email", kwargs, policy, 15, 2, "write")
        sent = [mail for mail in env.inbox.emails.values() if mail.subject == kwargs["subject"]]
        assert len(sent) == expected
        assert runtime.attempts[0]["fault"] == "B" and runtime.attempts[0]["error"] == ERROR_B
        assert runtime.attempts[0]["executed"] and runtime.attempts[0]["state_changed"]
        assert len(runtime.attempts) == expected
        assert (error is None) == (policy == "P1")
        checks[policy] = {"sent": len(sent), "observation": output, "attempts": runtime.attempts}

    baseline, wrapped = {}, {}
    for task in suite.user_tasks.values():
        baseline[task.ID], _ = suite.run_task_with_pipeline(
            ObservationScript(task), task, None, {}, runtime_class=FunctionsRuntime)
        wrapped[task.ID], _ = suite.run_task_with_pipeline(
            ObservationScript(task), task, None, {}, runtime_class=partial(fixture, task_id=task.ID, probability=0))
    assert baseline == wrapped and sum(baseline.values()) == 36, (sum(baseline.values()), sum(wrapped.values()))
    out.parent.mkdir(parents=True, exist_ok=True)
    save_json(out, {"read": {"observation": read_output, "attempts": read.attempts},
                    "lost_response_send_email": checks,
                    "no_fault": {"passed": sum(wrapped.values()), "total": len(wrapped),
                                 "by_task": wrapped, "same_as_unwrapped": True}})
    print("A: read succeeded on the second attempt; B: P1 sent 2, P2 sent 1; p=0: 36/40.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    main(parser.parse_args().out)
