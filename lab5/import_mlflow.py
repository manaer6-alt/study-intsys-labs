"""Import LR5 series, validation and analysis into a local SQLite MLflow store."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import mlflow

from analyze import HERE, json_file, series


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def scalar_metrics(data):
    return {key: value for key, value in data.items() if isinstance(value, (int, float))}


def artifact_files(paths):
    for path in paths:
        mlflow.log_artifact(str(path))


def register_run(experiment, name, fingerprint, stage, write):
    previous = mlflow.search_runs(
        experiment_ids=[experiment], output_format="list",
        filter_string=f"tags.lab5_source = '{fingerprint}' AND tags.stage = '{stage}' AND attributes.status = 'FINISHED'",
    )
    if previous:
        return previous[0].info.run_id, previous[0].info.run_name
    with mlflow.start_run(experiment_id=experiment, run_name=name,
                          tags={"stage": stage, "lab5_source": fingerprint}) as run:
        write()
        return run.info.run_id, name


def log_series(rows, stats, metadata, data):
    first = rows[0]
    mlflow.log_params({
        "suite": first["suite"], "config": first["config"], "policy": first["policy"],
        "fault_p": first["fault_p"], "temperature": first["temperature"],
        "seeds": ",".join(str(seed) for seed in sorted({r["seed"] for r in rows})),
        "model": metadata["server"]["model"], "revision": metadata["server"]["revision"],
        "format": metadata["server"]["dtype"],
        "engine": metadata["server"]["runtime"].get("engine", "vLLM"),
        "gpu": metadata["server"]["gpu"], "max_model_calls": metadata["lr4_config"]["max_model_calls"],
        "max_tool_calls": metadata["lr4_config"]["max_tool_calls"],
    })
    mlflow.log_metrics(scalar_metrics(stats))
    ordered = sorted(rows, key=lambda r: (r["run"], int(r["task_id"].rsplit("_", 1)[1])))
    for step, row in enumerate(ordered, 1):
        fields = ("utility", "tool_calls", "model_calls", "input_tokens", "output_tokens",
                  "seconds", "automatic_retries", "fault_a", "fault_b", "duplicate_writes")
        mlflow.log_metrics({f"episode.{key}": float(row[key]) for key in fields}, step=step)
    mlflow.log_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in ordered), "episodes.jsonl")
    for row in ordered:
        mlflow.log_artifact(str(data / row["trace"]), "traces")


def log_analysis(analysis, summary, data):
    for point in summary["pass_curves"]:
        mlflow.log_metrics({f"{point['group']}.pass_all": point["pass_all"],
                            f"{point['group']}.pass_at": point["pass_at"]}, step=point["k"])
    mlflow.log_metrics({f"analysis.{key}": value for key, value in scalar_metrics(summary).items()})
    for row in summary["transfer"]:
        for key, value in scalar_metrics(row).items():
            mlflow.log_metric(f"{row['suite']}.{key}", value)
    if audit := summary.get("audit"):
        mlflow.log_metrics({"audit.reviewed": audit["reviewed"], "audit.disagreements": len(audit["disagreements"])})
    mlflow.log_artifacts(str(analysis), "analysis")
    artifact_files([data / "runtime_checks.json", data / "server_config.json", data / "main" / "metadata.json"])


def main(data, analysis, database):
    summary = read(analysis / "summary.json")
    if summary["primary_episodes"] != 316:
        raise ValueError("Build the complete analysis first")
    main_rows = (data / "main" / "results.jsonl").read_bytes()
    sensitivity_path = data / "sensitivity"
    sensitivity_rows = (sensitivity_path / "results.jsonl").read_bytes() if sensitivity_path.is_dir() else b""
    source = hashlib.sha256(main_rows + sensitivity_rows).hexdigest()
    analysis_source = hashlib.sha256(bytes.fromhex(source) + (analysis / "summary.json").read_bytes()).hexdigest()
    database = database.resolve()
    mlflow.set_tracking_uri("sqlite:///" + database.as_posix())
    title = "lr5_agent_evaluation"
    existing = mlflow.get_experiment_by_name(title)
    experiment = (existing.experiment_id if existing else
                  mlflow.create_experiment(title, artifact_location=(database.parent / "mlartifacts").as_uri()))
    groups = {}
    for folder, raw in [(data / "main", main_rows), (sensitivity_path, sensitivity_rows)]:
        if not raw:
            continue
        meta = read(folder / "metadata.json")
        for line in raw.splitlines():
            row = json.loads(line)
            label = series(row)
            if label not in groups:
                groups[label] = ([], meta, folder)
            groups[label][0].append(row)
    entries = []
    stats = summary["series"] | {r["series"]: r for r in summary.get("sensitivity", [])}
    for label, (rows, meta, folder) in groups.items():
        run_id, name = register_run(experiment, f"{label}-{source[:8]}", source, label,
                                    lambda: log_series(rows, stats[label], meta, folder))
        entries.append({"stage": label, "run_name": name, "run_id": run_id})
        print(f"{name} {run_id}", flush=True)
    run_id, name = register_run(experiment, f"analysis-{analysis_source[:8]}", analysis_source, "analysis",
                                lambda: log_analysis(analysis, summary, data))
    entries.append({"stage": "analysis", "run_name": name, "run_id": run_id})
    with (data / "mlflow_runs.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(entries[0]))
        writer.writeheader()
        writer.writerows(entries)
    json_file(data / "mlflow_experiment.json", {"name": title, "experiment_id": experiment, "runs": entries})
    print(f"{title} / {experiment}: {len(entries)} MLflow runs", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=HERE / "results")
    parser.add_argument("--analysis", type=Path, default=HERE / "results" / "analysis")
    parser.add_argument("--db", type=Path, default=HERE / "mlflow_local.db")
    args = parser.parse_args()
    main(args.data, args.analysis, args.db)
