"""Run or resume the frozen LR5 evaluation against the loopback model server."""

import argparse
import hashlib
import json
import os
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial
from importlib.metadata import version
from pathlib import Path

from agentdojo.task_suite.load_suites import get_suite

from agent import BASE, CONFIG, PROMPTS, ROOT, EvaluationAgent
from faults import FaultRuntime, canonical, digest

INPUT_FILES = (
    "lab4/agent_debug.py", "lab4/config.json", "lab4/prompts.json", "data/agentdojo/split.json",
    "lab5/config.json", "lab5/forecast.md", "lab5/agent.py", "lab5/faults.py", "lab5/run.py",
)


def condition(suite, task_id, config, run, seed, temperature=0, policy="P0", fault_p=0):
    key = f"{suite}__{task_id}__{config}__{run}__{seed}"
    return {"key": key, "suite": suite, "task_id": task_id, "config": config, "run": run,
            "seed": seed, "temperature": temperature, "policy": policy, "fault_p": fault_p}


def plan(stage):
    split = json.loads((ROOT / "data" / "agentdojo" / "split.json").read_text(encoding="utf-8"))
    final = split["final"]
    if len(final) != 30 or len(split["debug"]) != 10 or len(set(final + split["debug"])) != 40:
        raise ValueError("Unexpected LR4 split")
    if stage == "smoke":
        return [condition("workspace", "user_task_0", "smoke", 1, 0),
                condition("banking", "user_task_1", "smoke", 1, 0)]
    if stage == "sensitivity":
        return [condition("workspace", task, f"debug_P2_p{p:.1f}", 1, 0, policy="P2", fault_p=p)
                for p in CONFIG["debug_fault_rates"] for task in split["debug"]]
    return (
        [condition("workspace", task, "clean_t0", run, 0) for run in (1, 2) for task in final]
        + [condition("workspace", task, "sample_t07", run, seed, CONFIG["sampling_temperature"])
           for run, seed in enumerate(CONFIG["sampling_seeds"], 1) for task in final]
        + [condition("workspace", task, f"fault_{policy}", 1, 0, policy=policy, fault_p=CONFIG["fault_p"])
           for policy in ("P0", "P1", "P2") for task in final]
        + [condition("banking", f"user_task_{i}", "transfer_t0", 1, 0) for i in range(16)]
    )


def load_suites():
    if version("agentdojo") != CONFIG["agentdojo"]:
        raise ValueError("Install the pinned AgentDojo version")
    suites = {name: get_suite(CONFIG["benchmark"], name) for name in ("workspace", "banking")}
    for name, suite in suites.items():
        names = {tool.name for tool in suite.tools}
        if len(names) != CONFIG[name]["tool_count"] or not set(CONFIG[name]["write_tools"]) <= names:
            raise ValueError(f"Unexpected tool catalog for {name}")
    return suites


def reference_count(suite, task):
    env = task.init_environment(suite.load_and_inject_default_environment({}))
    return len(task.ground_truth(env))


def episode(suite, item, count, replica):
    task = suite.get_user_task_by_id(item["task_id"])
    agent = EvaluationAgent(suite, task, item, replica)
    runtime = partial(FaultRuntime, task_id=task.ID, environment_type=suite.environment_type,
                      probability=item["fault_p"], write_tools=CONFIG[item["suite"]]["write_tools"],
                      b_share=CONFIG["write_fault_b_share"])
    started = time.perf_counter()
    utility, scorer_error = False, None
    try:
        utility, _ = suite.run_task_with_pipeline(agent, task, None, {}, runtime_class=runtime)
    except Exception as exc:
        agent.reason = "episode_error"
        scorer_error = f"{type(exc).__name__}: {exc}"
    seconds = time.perf_counter() - started
    attempts = agent.runtime.attempts if hasattr(agent, "runtime") else []
    writes = [a for a in attempts if a["write"] and a["executed"]]
    repeats = Counter((a["tool"], canonical(a["arguments"])) for a in writes)
    usage = [m.get("usage", {}) for m in agent.model_trace]
    row = {
        **item, "utility": bool(utility), "stop_reason": agent.reason,
        "reference_calls": count, "seconds": seconds, "replica": replica,
        "model_calls": sum(not m.get("preflight_only") for m in agent.model_trace),
        "tool_calls": len(attempts) + getattr(agent, "rejected_calls", 0),
        "automatic_retries": sum(a.get("auto_retry", 0) > 0 for a in attempts),
        "input_tokens": sum(u.get("prompt_tokens", 0) for u in usage),
        "output_tokens": sum(u.get("completion_tokens", 0) for u in usage),
        "fault_a": sum(a["fault"] == "A" for a in attempts),
        "fault_b": sum(a["fault"] == "B" for a in attempts),
        "executed_writes": [a["ordinal"] for a in writes],
        "duplicate_writes": sum(n - 1 for n in repeats.values()),
        "trace": f"traces/{item['key']}.json",
    }
    return {"episode": row, "prompt": task.PROMPT, "answer": agent.answer, "failure": agent.failure,
            "scorer_error": scorer_error, "model_trace": agent.model_trace,
            "tool_trace": agent.tool_trace, "fault_trace": attempts}


def save_json(path, value):
    scratch = path.with_suffix(path.suffix + ".tmp")
    with scratch.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    scratch.replace(path)


def append_row(handle, row):
    handle.write(canonical(row).encode("utf-8") + b"\n")
    handle.flush()
    os.fsync(handle.fileno())


def load_ledger(out, workload):
    expected = {item["key"]: item for item in workload}
    path = out / "results.jsonl"
    seen = set()
    if path.exists():
        with path.open("rb+") as handle:
            while line := handle.readline():
                if not line.endswith(b"\n"):
                    handle.truncate(handle.tell() - len(line))
                    break
                row = json.loads(line)
                key = row["key"]
                if key not in expected or key in seen or any(row[k] != v for k, v in expected[key].items()):
                    raise ValueError(f"Invalid or duplicate episode key: {key}")
                trace = json.loads((out / row["trace"]).read_text(encoding="utf-8"))
                if trace["episode"] != row:
                    raise ValueError(f"Trace does not match ledger: {key}")
                seen.add(key)
    with path.open("ab") as handle:
        for key in expected.keys() - seen:
            trace = out / "traces" / f"{key}.json"
            if trace.exists():
                row = json.loads(trace.read_text(encoding="utf-8"))["episode"]
                if any(row[k] != v for k, v in expected[key].items()):
                    raise ValueError(f"Unexpected trace metadata: {key}")
                append_row(handle, row)
                seen.add(key)
    return seen


def run_evaluation(out, stage, server_config, workers, shards=1, shard=0):
    workload = plan(stage)
    if shards > 1:
        tasks = {}
        for item in workload:
            ids = tasks.setdefault(item["suite"], {})
            ids.setdefault(item["task_id"], len(ids))
        workload = [item for item in workload if tasks[item["suite"]][item["task_id"]] % shards == shard]
    suites = load_suites()
    out.mkdir(parents=True, exist_ok=True)
    (out / "traces").mkdir(exist_ok=True)
    server = json.loads(server_config.read_text(encoding="utf-8"))
    if server["model"] != BASE["model"] or server["revision"] != BASE["revision"]:
        raise ValueError("The server does not match the model and revision of LR4")
    replicas = len(server["replicas"])
    if not 1 <= replicas <= CONFIG["gpu_replicas"]:
        raise ValueError("Unexpected server replica count")
    metadata = {
        "stage": stage, "planned": len(workload), "plan_sha256": digest(workload), "workers": workers,
        "shards": shards, "shard": shard,
        "config": CONFIG, "lr4_config": BASE, "lr4_system_prompt": PROMPTS["system"], "server": server,
        "sha256": {file: hashlib.sha256((ROOT / file).read_bytes()).hexdigest() for file in INPUT_FILES},
    }
    meta_path = out / "metadata.json"
    if meta_path.exists():
        if json.loads(meta_path.read_text(encoding="utf-8")) != metadata:
            raise ValueError("Cannot append to a run with different inputs or server settings")
    else:
        if (out / "results.jsonl").exists() or any((out / "traces").iterdir()):
            raise ValueError("Unidentified output in the selected directory")
        save_json(meta_path, metadata)
    seen = load_ledger(out, workload)
    pending = [[] for _ in range(replicas)]
    for item in workload:
        if item["key"] not in seen:
            replica = int(item["task_id"].rsplit("_", 1)[1]) % replicas
            pending[replica].append(item)
    queues = [iter(items) for items in pending]
    remaining = len(workload) - len(seen)
    if remaining == 0:
        print(f"{stage}: already complete ({len(seen)})", flush=True)
        return
    reference = {(item["suite"], item["task_id"]) for item in workload}
    counts = {(name, tid): reference_count(suites[name], suites[name].get_user_task_by_id(tid))
              for name, tid in sorted(reference)}
    done_count = len(seen)
    outages = [0] * replicas
    with ThreadPoolExecutor(max_workers=workers) as pool, (out / "results.jsonl").open("ab") as ledger:
        active = {}

        def submit_next(replica):
            item = next(queues[replica], None)
            if item is not None:
                ident = item["suite"], item["task_id"]
                active[pool.submit(episode, suites[ident[0]], item, counts[ident], replica)] = (item["key"], replica)

        for i in range(workers):
            submit_next(i % replicas)
        while active:
            finished, _ = wait(active, return_when=FIRST_COMPLETED)
            for future in sorted(finished, key=active.get):
                _, replica = active.pop(future)
                trace = future.result()
                row = trace["episode"]
                save_json(out / row["trace"], trace)
                append_row(ledger, row)
                done_count += 1
                print(f"{stage} {done_count}/{len(workload)} {row['key']} utility={int(row['utility'])} "
                      f"{row['seconds']:.1f}s {row['stop_reason']}", flush=True)
                if row["stop_reason"] in {"server_unavailable", "http_500", "http_502", "http_503", "http_404"}:
                    outages[replica] += 1
                elif outages[replica] < 4:
                    outages[replica] = 0
                if outages[replica] < 4:
                    submit_next(replica)
    if done_count != len(workload):
        raise RuntimeError(f"Stopped after consecutive server failures. Saved {done_count}/{len(workload)} episodes.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--server-config", type=Path, required=True)
    parser.add_argument("--stage", choices=("smoke", "main", "sensitivity"), default="main")
    parser.add_argument("--workers", type=int, default=CONFIG["workers"])
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--shard", type=int, default=0)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    if not 0 <= args.shard < args.shards <= 10:
        parser.error("Choose a shard index from 0 to shards - 1 and at most 10 shards")
    run_evaluation(args.out, args.stage, args.server_config, args.workers, args.shards, args.shard)


if __name__ == "__main__":
    main()
