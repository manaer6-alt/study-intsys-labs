"""Recalculate matched outcomes from the saved AgentDojo traces."""
import csv
import json
import hashlib
from collections import Counter
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
DATA = HERE / "results"
OUT = DATA / "analysis"


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def table(name, rows):
    with (OUT / name).open("w", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def collect(mode, ids):
    output = {}
    for i in sorted(ids):
        if mode == "single":
            filename = f"workspace__user_task_{i}__clean_t0__1__0.json"
            path = HERE.parent / "lab5/results/main/traces" / filename
        else:
            path = DATA / mode / f"user_task_{i}.json"
        trace = read(path)
        row = trace.get("episode", trace)
        assert row["task_id"] == f"user_task_{i}" and isinstance(row["utility"], bool)
        calls = [m for m in trace["model_trace"] if not m.get("preflight_only")]
        roles = Counter(m.get("role", "single") for m in calls)
        if mode != "single":
            assert trace["mode"] == mode
            jobs = {j["job"]: j for j in trace["jobs"]}
            for m in calls:
                if m["job"] == 0:
                    assert m["role"] == "manager"
                    expected = trace["prompt"]
                else:
                    job = jobs[m["job"]]
                    assert job["role"] == m["role"]
                    expected = job["task"]
                    if mode == "full":
                        expected += "\nOriginal user request for context only: " + trace["prompt"]
                assert m["messages"][1]["content"] == expected
            assert trace["stand"] == [t["name"] for t in trace["tool_trace"]]
            assert len(trace["stand"]) <= 15 and len(calls) <= 30
            assert max(Counter(m["job"] for m in calls).values()) <= 8
            assert all(not t.startswith("ask_") for t in trace["stand"])
        output[i] = dict(mode=mode, id=i, success=int(row["utility"]), calls=len(calls),
            tools=len(trace["tool_trace"]), input=sum(m["usage"]["prompt_tokens"] for m in calls),
            output=sum(m["usage"]["completion_tokens"] for m in calls),
            seconds=round(row["seconds"], 4), peak=max(m["usage"]["prompt_tokens"] for m in calls),
            manager=roles["manager"], email=roles["email"], calendar=roles["calendar"],
            files=roles["files"], stop=row.get("stop",row.get("stop_reason")),
            trace=path.relative_to(HERE.parent).as_posix())
    return output


def compare(rows, left, right, ids, group):
    passes = [(rows[left][i]["success"],rows[right][i]["success"]) for i in sorted(ids)]
    return dict(group=group, left=left, right=right, n=len(ids), first=sum(a for a,b in passes),
                second=sum(b for a,b in passes), both=passes.count((1,1)), gained=passes.count((0,1)),
                lost=passes.count((1,0)), neither=passes.count((0,0)))


def analyze():
    OUT.mkdir(parents=True, exist_ok=True)
    split = read(HERE.parent / "data/agentdojo/split.json")
    final = {int(t.split("_")[-1]) for t in split["final"]}
    debug = {int(t.split("_")[-1]) for t in split["debug"]}
    multi = set(read(HERE / "config.json")["multi"])
    selected = {int(t.split("_")[-1]) for t in read(DATA / "selection.json")}
    assert len(selected)==10 and multi <= selected and len(final)==30 and not final & debug
    rows = {mode:collect(mode, ids) for mode,ids in
            [("debug",debug), ("single",final), ("team",final), ("full",selected), ("extended",{15})]}
    settings = read(DATA/"settings.json")
    assert settings["config"] == read(HERE/"config.json")
    for filename, digest in settings["hashes"].items():
        assert hashlib.sha256((HERE/filename).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == digest
    for i in final:
        before = read(HERE.parent/rows["single"][i]["trace"])
        prompt = before["model_trace"][0]["messages"][1]["content"]
        for mode in ("team","full","extended"):
            if i in rows[mode]:
                assert read(HERE.parent/rows[mode][i]["trace"])["prompt"] == prompt
    table("episodes.csv", [r for series in rows.values() for r in series.values()])
    table("paired.csv", [dict(id=i, services="multiple" if i in multi else "one",
            single=rows["single"][i]["success"], team=rows["team"][i]["success"],
            full=rows["full"].get(i,{}).get("success","")) for i in sorted(final)])
    comparisons = []
    costs = []
    for group, left, right, ids in [
        ("all","single","team",final), ("one","single","team",final-multi),
        ("multiple","single","team",multi), ("context","team","full",selected),
        ("context_multi","team","full",multi), ("context_one","team","full",selected-multi)]:
        comparisons.append(compare(rows,left,right,ids,group))
        for key in ("calls","tools","input","output","seconds","peak","manager","email","calendar","files"):
            a,b = [[rows[mode][i][key] for i in ids] for mode in (left,right)]
            costs.append(dict(group=group, metric=key, left=left, right=right,
                median_a=median(a), min_a=min(a), max_a=max(a), total_a=sum(a),
                median_b=median(b), min_b=min(b), max_b=max(b), total_b=sum(b),
                ratio=round(median(b)/median(a),4) if median(a) else ""))
    table("transitions.csv",comparisons)
    table("costs.csv",costs)
    print(comparisons)


if __name__=="__main__":
    analyze()
