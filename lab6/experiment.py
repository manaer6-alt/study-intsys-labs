import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from team import CFG, HERE, ROOT, EvaluationAgent, Team
from faults import FaultRuntime
from agent import CONFIG
from agentdojo.task_suite import get_suite

SUITE = get_suite("v1.2.2", "workspace")
SPLIT = json.loads((ROOT / "data/agentdojo/split.json").read_text(encoding="utf8"))


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    temp.replace(path)


def evaluate(task_id, mode, replica=0, client=None):
    task = SUITE.get_user_task_by_id(task_id)
    if mode == "single":
        agent = EvaluationAgent(SUITE, task, dict(policy="P0", temperature=0, seed=0), replica, client)
    else:
        agent = Team(SUITE, task, mode, replica, client)
    runtime = partial(FaultRuntime, task_id=task_id, environment_type=SUITE.environment_type,
                      probability=0, write_tools=CONFIG["workspace"]["write_tools"], b_share=0)
    start = time.perf_counter()
    passed, _ = SUITE.run_task_with_pipeline(agent, task, None, {}, runtime_class=runtime)
    if agent.failure:
        raise RuntimeError(agent.failure)
    return dict(task_id=task_id, mode=mode, replica=replica, utility=bool(passed),
                seconds=time.perf_counter()-start, prompt=task.PROMPT, answer=agent.answer,
                stop=agent.reason, jobs=getattr(agent, "jobs", []), model_trace=agent.model_trace,
                tool_trace=agent.tool_trace, stand=[m["tool_call"].function for m in agent.log if m["role"]=="tool"])


def run(out, stage, replicas):
    def series(mode, ids):
        def one(task_id):
            number = int(task_id.split("_")[-1])
            record = evaluate(task_id, mode, number % replicas)
            save(out / mode / (task_id+".json"), record)
            print(mode, task_id, record["utility"], record["stop"], flush=True)
            return record
        with ThreadPoolExecutor(max_workers=2*replicas) as pool:
            return list(pool.map(one, ids))

    save(out / "settings.json", dict(config=CFG, stage=stage, replicas=replicas,
         hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in HERE.glob("*.py")}))
    if stage in ("debug", "single"):
        series(stage, SPLIT["debug" if stage=="debug" else "final"])
        return
    rows = series("team", SPLIT["final"])
    multiple = [f"user_task_{i}" for i in CFG["multi"]]
    simple = [r for r in rows if r["task_id"] not in multiple]
    def rank(row):
        tokens = sum(m["usage"]["total_tokens"] for m in row["model_trace"])
        return row["utility"], -tokens, row["task_id"]
    selected = multiple + [r["task_id"] for r in sorted(simple,key=rank)[:3]]
    save(out / "selection.json", selected)
    series("full", selected)
    series("extended", ["user_task_15"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("stage", choices=["debug", "final", "single"])
    parser.add_argument("replicas", type=int)
    options = parser.parse_args()
    run(options.out, options.stage, options.replicas)

