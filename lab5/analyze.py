"""Rebuild LR5 metrics and plots from the saved episode ledger and traces."""

import argparse
import csv
import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SETTINGS = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
SERIES_LABELS = {
    "clean_t0_1": "Workspace, t=0 №1", "clean_t0_2": "Workspace, t=0 №2",
    "sample_t07": "Workspace, t=0,7", "fault_P0": "P0", "fault_P1": "P1", "fault_P2": "P2",
    "transfer_t0": "Banking", "debug_P2_p0.2": "Debug P2, p=0,2", "debug_P2_p0.5": "Debug P2, p=0,5",
}
COSTS = ("model_calls", "tool_calls", "automatic_retries", "input_tokens", "output_tokens", "seconds")


def json_file(path, payload):
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def csv_file(path, rows):
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def series(row):
    return f"clean_t0_{row['run']}" if row["config"] == "clean_t0" else row["config"]


def load_records(folder, stage, planned):
    meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    if meta["stage"] != stage or meta["planned"] != planned:
        raise ValueError(f"{folder}: unexpected stage or episode count")
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    if len(rows) != planned or len({r["key"] for r in rows}) != planned:
        raise ValueError(f"{folder}: incomplete or duplicate ledger")
    traces = {}
    for row in rows:
        if row["trace"] != f"traces/{row['key']}.json":
            raise ValueError(f"Inconsistent trace location for {row['key']}")
        trace = json.loads((folder / row["trace"]).read_text(encoding="utf-8"))
        if trace["episode"] != row or type(row["utility"]) is not bool:
            raise ValueError(f"Ledger/trace mismatch for {row['key']}")
        faults = trace["fault_trace"]
        if (row["fault_a"] != sum(a["fault"] == "A" for a in faults)
                or row["fault_b"] != sum(a["fault"] == "B" for a in faults)
                or row["tool_calls"] != len(faults) + sum(not a["attempt_ordinals"] for a in trace["tool_trace"])):
            raise ValueError(f"Tool accounting mismatch for {row['key']}")
        traces[row["key"]] = trace
    return rows, traces, meta


def wilson(success, total):
    z = 1.96
    p = success / total
    scale = 1 + z * z / total
    center = (p + z * z / (2 * total)) / scale
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / scale
    return max(0, center - radius), min(1, center + radius)


def summarize(label, rows):
    total = len(rows)
    wins = sum(r["utility"] for r in rows)
    result = {"series": label, "episodes": total, "successes": wins, "success_rate": wins / total}
    for name in (*COSTS, "fault_a", "fault_b", "duplicate_writes"):
        result[f"{name}_total"] = sum(r[name] for r in rows)
    for name in COSTS:
        result[f"{name}_median"] = statistics.median(r[name] for r in rows)
    result["seconds_mean"] = result["seconds_total"] / total
    result["failure_stops"] = sum(r["stop_reason"] != "completed" for r in rows)
    return result


def pass_curves(samples):
    counts = {tid: sum(r["utility"] for r in rows) for tid, rows in samples.items()}
    strata = {tid: "one" if rows[0]["reference_calls"] == 1 else "multiple" for tid, rows in samples.items()}
    curves = []
    for group in ("all", "one", "multiple"):
        successes = [wins for tid, wins in counts.items() if group == "all" or strata[tid] == group]
        if not successes:
            continue
        for k in range(1, 6):
            denom = math.comb(5, k)
            curves.append({"group": group, "n_tasks": len(successes), "k": k,
                           "pass_all": statistics.mean(math.comb(c, k) / denom for c in successes),
                           "pass_at": statistics.mean(1 - math.comb(5 - c, k) / denom for c in successes)})
    by_task = [{"task_id": tid, "stratum": strata[tid], "successes": counts[tid],
                **{f"run_{r['run']}": r["utility"] for r in sorted(rows, key=lambda x: x["run"])}}
               for tid, rows in sorted(samples.items())]
    return curves, by_task


def paired_costs(samples):
    costs = []
    for tid, rows in sorted(samples.items()):
        passed = [r for r in rows if r["utility"]]
        failed = [r for r in rows if not r["utility"]]
        if passed and failed:
            row = {"task_id": tid, "successful": len(passed), "unsuccessful": len(failed)}
            for name in COSTS:
                row[f"{name}_mean_success"] = statistics.mean(r[name] for r in passed)
                row[f"{name}_mean_failure"] = statistics.mean(r[name] for r in failed)
                row[f"{name}_delta_failure"] = row[f"{name}_mean_failure"] - row[f"{name}_mean_success"]
            costs.append(row)
    return costs


def normalize_arguments(data):
    try:
        return json.loads(data)
    except (ValueError, TypeError):
        return data


def trace_events(trace):
    by_id = {obs["call_id"]: obs for obs in trace["tool_trace"]}
    for index, record in enumerate(trace["model_trace"], 1):
        message = record.get("message", {})
        calls = message.get("tool_calls") or []
        choice = [(raw["function"]["name"], normalize_arguments(raw["function"]["arguments"])) for raw in calls]
        yield {"stage": "model", "index": index,
               "choice": choice, "content": message.get("content"), "error": record.get("error")}
        for raw in calls:
            obs = by_id.get(raw["id"])
            if obs is not None:
                yield {"stage": "observation", "index": index, "tool": obs["name"],
                       "value": obs["output"], "error": obs["error"]}


def first_difference(first, second):
    from itertools import zip_longest

    for before, after in zip_longest(trace_events(first), trace_events(second)):
        if before != after:
            return {"first": before, "second": after}
    if first["answer"] != second["answer"]:
        return {"first": {"stage": "answer", "content": first["answer"]},
                "second": {"stage": "answer", "content": second["answer"]}}
    return None


def group_rows(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return groups


def duplicate_evidence(trace):
    seen = {}
    for attempt in trace["fault_trace"]:
        if attempt["executed"] and attempt["write"]:
            signature = attempt["tool"], json.dumps(attempt["arguments"], sort_keys=True, ensure_ascii=False)
            previous = seen.get(signature)
            if previous and previous["fault"] == "B" and attempt["auto_retry"]:
                return {"key": trace["episode"]["key"], "tool": attempt["tool"],
                        "attempts": [previous["ordinal"], attempt["ordinal"]],
                        "changed_state": [previous["state_changed"], attempt["state_changed"]]}
            seen[signature] = attempt
    return None


def audit_selection(rows):
    baseline = [r for r in rows if series(r) in {"clean_t0_1", "transfer_t0"}]
    rank = lambda r: hashlib.sha256(f"lab5-audit-v1:{r['key']}".encode()).hexdigest()
    picked = []
    seen = set()
    for utility, nw, nb in ((True, 7, 3), (False, 3, 2)):
        candidates = sorted((r for r in baseline if r["utility"] == utility), key=rank)
        planned = ([r for r in candidates if r["suite"] == "workspace"][:nw]
                   + [r for r in candidates if r["suite"] == "banking"][:nb])
        selected = {r["key"] for r in planned}
        planned += [r for r in candidates if r["key"] not in selected][:nw + nb - len(planned)]
        for row in planned:
            seen.add((row["suite"], row["task_id"]))
        if len(planned) < nw + nb:
            for row in sorted(rows, key=rank):
                ident = row["suite"], row["task_id"]
                if ident not in seen and row["utility"] == utility:
                    planned.append(row)
                    seen.add(ident)
                    if len(planned) == nw + nb:
                        break
        picked.extend(planned)
    return sorted(picked, key=rank)


def plot_results(out, curves, fault_rows, transfer):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter, MaxNLocator

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11,
                         "axes.spines.top": False, "axes.spines.right": False})
    navy, blue, orange = "#233A55", "#426A91", "#AC6139"
    labels = {"all": "Все задачи", "one": "Один эталонный вызов", "multiple": "Несколько вызовов"}
    fig, axes = plt.subplots(1, len({r["group"] for r in curves}), figsize=(11, 3.8), sharey=True,
                            layout="constrained")
    for ax, (group, rows) in zip(axes, group_rows(curves, "group").items()):
        k = [r["k"] for r in rows]
        ax.plot(k, [r["pass_all"] for r in rows], "o-", label="pass^k", color=blue)
        ax.plot(k, [r["pass_at"] for r in rows], "s--", label="pass@k", color=orange)
        ax.set(title=f"{labels[group]} ({rows[0]['n_tasks']})", xlabel="Число прогонов k", xticks=k, ylim=(0, 1.03))
        ax.grid(axis="y", alpha=.2)
    axes[0].yaxis.set_major_formatter(PercentFormatter(1))
    axes[0].set_ylabel("Вероятность успеха")
    axes[-1].legend(loc="best", frameon=False)
    fig.savefig(out / "stability.png", dpi=180)
    plt.close(fig)

    fig, (left, right) = plt.subplots(1, 2, figsize=(9.5, 3.8), layout="constrained")
    names = [SERIES_LABELS[r["series"]] if r["series"].startswith("fault_") else "Без сбоев" for r in fault_rows]
    bars = left.bar(names, [r["successes"] for r in fault_rows], color=[navy, blue, orange, blue])
    left.bar_label(bars, padding=3)
    left.set(ylim=(0, 34), ylabel="Успехи из 30", title="Успешность")
    bars = right.bar(names, [r["duplicate_writes_total"] for r in fault_rows], color=[navy, blue, orange, blue])
    right.bar_label(bars, padding=3)
    right.set(ylim=(0, max(1, max(r["duplicate_writes_total"] for r in fault_rows) + 1)),
              ylabel="Число повторных записей", title="Повторно выполненные действия")
    right.yaxis.set_major_locator(MaxNLocator(integer=True))
    for ax in (left, right):
        ax.grid(axis="y", alpha=.2)
    fig.savefig(out / "faults.png", dpi=180)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.3, 3.5), layout="constrained")
    for index, row in enumerate(transfer):
        p = row["rate"]
        ax.errorbar(index, p, yerr=[[p - row["wilson_low"]], [row["wilson_high"] - p]],
                    fmt="o", capsize=6, markersize=8, color=(blue, orange)[index])
        ax.annotate(f'{row["successes"]}/{row["episodes"]}', (index, p), xytext=(12, 0), textcoords="offset points")
    ax.set(ylim=(0, 1), xlim=(-.5, 1.5), xticks=(0, 1), xticklabels=("Workspace", "Banking"),
           ylabel="Доля успешных эпизодов", title="95%-е интервалы Уилсона")
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.grid(axis="y", alpha=.2)
    fig.savefig(out / "transfer.png", dpi=180)
    plt.close(fig)


def analyze(data, out):
    rows, traces, meta = load_records(data / "main", "main", 316)
    groups = defaultdict(list)
    for row in rows:
        groups[series(row)].append(row)
    expected = {"clean_t0_1": 30, "clean_t0_2": 30, "sample_t07": 150, "fault_P0": 30,
                "fault_P1": 30, "fault_P2": 30, "transfer_t0": 16}
    if {group: len(items) for group, items in groups.items()} != expected:
        raise ValueError("The primary series do not match the experimental design")
    split = json.loads((ROOT / "data" / "agentdojo" / "split.json").read_text(encoding="utf-8"))
    for name, items in groups.items():
        ids = set(f"user_task_{i}" for i in range(16)) if name == "transfer_t0" else set(split["final"])
        if {r["task_id"] for r in items} != ids:
            raise ValueError(f"Unexpected task set for {name}")
    baseline = {r["task_id"]: r for r in groups["clean_t0_1"]}
    repeat = {r["task_id"]: r for r in groups["clean_t0_2"]}
    t0 = []
    changes = {}
    for tid in sorted(baseline):
        a = baseline[tid]
        b = repeat[tid]
        change = first_difference(traces[a["key"]], traces[b["key"]])
        if change:
            changes[tid] = {"first_key": a["key"], "second_key": b["key"], **change}
        t0.append({"task_id": tid, "run_1": a["utility"], "run_2": b["utility"],
                   "different_utility": a["utility"] != b["utility"], "different_trace": change is not None})
    samples = group_rows(groups["sample_t07"], "task_id")
    if any(len({r["seed"] for r in items}) != 5 for items in samples.values()):
        raise ValueError("Temperature 0.7 requires five independent seeds per task")
    curves, counts = pass_curves(samples)
    costs = paired_costs(samples)
    metrics = {name: summarize(name, groups[name]) for name in expected}
    fault_pairs = []
    fault_table = []
    for name in ("fault_P0", "fault_P1", "fault_P2"):
        pairs = []
        for row in sorted(groups[name], key=lambda r: r["task_id"]):
            a = baseline[row["task_id"]]
            pairs.append({"policy": row["policy"], "task_id": row["task_id"],
                          "clean_utility": a["utility"], "fault_utility": row["utility"],
                          "lost": a["utility"] and not row["utility"], "gained": row["utility"] and not a["utility"],
                          **{f"delta_{name}": row[name] - a[name] for name in COSTS}})
        fault_pairs.extend(pairs)
        fault_table.append({**metrics[name], "lost": sum(p["lost"] for p in pairs),
                            "gained": sum(p["gained"] for p in pairs),
                            **{f"delta_{k}": sum(p[f"delta_{k}"] for p in pairs) for k in COSTS}})
    transfer = []
    for name, suite in (("clean_t0_1", "workspace"), ("transfer_t0", "banking")):
        m = metrics[name]
        lo, hi = wilson(m["successes"], m["episodes"])
        transfer.append({"suite": suite, "successes": m["successes"], "episodes": m["episodes"],
                         "rate": m["success_rate"], "wilson_low": lo, "wilson_high": hi})
    duplicates = [evidence for row in groups["fault_P1"]
                  if (evidence := duplicate_evidence(traces[row["key"]]))]
    p0_recovery = [r["key"] for r in groups["fault_P0"] if r["utility"] and r["fault_a"] + r["fault_b"] > 0]
    summary = {"primary_episodes": len(rows), "series": metrics,
               "repeat_different_utility": sum(r["different_utility"] for r in t0),
               "repeat_different_trace": len(changes),
               "unstable_tasks": len(costs), "success_counts": dict(sorted(Counter(r["successes"] for r in counts).items())),
               "pass_curves": curves, "fault_policies": fault_table, "transfer": transfer,
               "cases": {"p1_duplicate_after_b": duplicates, "p0_success_with_fault": p0_recovery}}
    sensitivity_dir = data / "sensitivity"
    if sensitivity_dir.is_dir():
        debug, _, debug_meta = load_records(sensitivity_dir, "sensitivity", 20)
        if debug_meta["sha256"] != meta["sha256"] or debug_meta["server"] != meta["server"]:
            raise ValueError("Sensitivity run differs in fingerprint")
        d_groups = group_rows(debug, "config")
        labels = ("debug_P2_p0.2", "debug_P2_p0.5")
        for label in labels:
            if {r["task_id"] for r in d_groups[label]} != set(split["debug"]):
                raise ValueError("Unexpected sensitivity tasks")
        summary["sensitivity"] = [summarize(label, d_groups[label]) for label in labels]
    out.mkdir(parents=True, exist_ok=True)
    figures = out / "figures"
    figures.mkdir(exist_ok=True)
    for name, table in (("series", list(metrics.values())), ("t0_pairs", t0), ("sample_counts", counts),
                        ("pass_curves", curves), ("paired_costs", costs), ("fault_policies", fault_table),
                        ("fault_pairs", fault_pairs), ("transfer", transfer),
                        ("sensitivity", summary.get("sensitivity", []))):
        csv_file(out / f"{name}.csv", table)
    selected = audit_selection(rows)
    json_file(out / "audit_selection.json", [r["key"] for r in selected])
    audit = out / "audit.csv"
    if audit.exists():
        with audit.open(encoding="utf-8-sig", newline="") as handle:
            graded = list(csv.DictReader(handle))
        if len(graded) != len(selected) or {r["key"] for r in graded} != {r["key"] for r in selected}:
            raise ValueError("Audit does not match the frozen selection")
        if any(r["manual_utility"] not in {"0", "1"} or not r["reason"].strip() for r in graded):
            raise ValueError("Missing or invalid human assessment")
        lookup = {r["key"]: r for r in selected}
        summary["audit"] = {"reviewed": len(graded), "stand_success": sum(r["utility"] for r in selected),
                            "disagreements": [r["key"] for r in graded
                                              if bool(int(r["manual_utility"])) != lookup[r["key"]]["utility"]]}
    json_file(out / "t0_first_differences.json", changes)
    json_file(out / "summary.json", summary)
    plot_results(figures, curves, [metrics["clean_t0_1"], *fault_table], transfer)
    for label, m in metrics.items():
        print(f"{label}: {m['successes']}/{m['episodes']} | {m['seconds_median']:.2f} s (median)")
    print(f"Unstable: {len(costs)}/30. Temperature 0 utility disagreements: {summary['repeat_different_utility']}/30.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=HERE / "results")
    parser.add_argument("--out", type=Path, default=HERE / "results" / "analysis")
    args = parser.parse_args()
    analyze(args.data, args.out)
