"""Log one MLflow run per series, retaining stable IDs on repeated imports."""
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

import mlflow
from analyze import DATA, HERE, OUT, read, table


def main():
    mlflow.set_tracking_uri("sqlite:///" + (HERE/"mlflow_local.db").as_posix())
    experiment = mlflow.set_experiment("lr6_multi_agent")
    with (OUT/"episodes.csv").open(encoding="utf8") as stream:
        rows = list(csv.DictReader(stream))
    runs = []
    for mode in ("debug","single","team","full","extended","analysis"):
        subset = [r for r in rows if r["mode"] == mode]
        if mode == "analysis":
            paths = [p for p in sorted(OUT.iterdir()) if p.name!="mlflow.csv" and p.is_file()]
        else:
            paths = [HERE.parent/r["trace"] for r in subset]
        config = HERE/"config.json" if mode!="debug" else DATA/"debug_settings.json"
        paths.append(config)
        digest = hashlib.sha256()
        for path in paths:
            digest.update(path.read_bytes())
        key = digest.hexdigest()
        name = mode+"-"+key[:8]
        existing = mlflow.search_runs([experiment.experiment_id],
            filter_string=f"tags.digest = '{key}' AND attributes.status = 'FINISHED'",output_format="list")
        if existing:
            run_id = existing[0].info.run_id
        else:
            with mlflow.start_run(run_name=name, tags={"digest":key}) as run:
                run_id = run.info.run_id
                mlflow.log_params(dict(series=mode, model="Qwen3-4B-Instruct-2507", temperature=0,
                                       seed=0, max_tools=15, dtype="FP16"))
                if subset:
                    wins = sum(int(r["success"]) for r in subset)
                    mlflow.log_metrics(dict(episodes=len(subset), successes=wins, success_rate=wins/len(subset)))
                    for metric in ("calls","tools","seconds","input","output","peak"):
                        values = [float(r[metric]) for r in subset]
                        mlflow.log_metric("median_"+metric,median(values))
                        for row,value in zip(subset,values):
                            mlflow.log_metric(metric,value,step=int(row["id"]))
                for path in paths:
                    mlflow.log_artifact(str(path))
        runs.append(dict(series=mode,name=name,run_id=run_id))
        print(name,run_id)
    table("mlflow.csv",runs)


if __name__=="__main__":
    main()
