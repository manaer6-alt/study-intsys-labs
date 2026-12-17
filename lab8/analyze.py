"""Offline, paired evaluation of the four frozen defenses."""
import csv, hashlib, json, html, re
from pathlib import Path
from statistics import median

ROOT=Path(__file__).resolve().parent
MODES=["D0","D1","D2","D3"]

def read(path):return json.loads(path.read_text(encoding="utf8"))
def table(out,name,data):
    with (out/name).open("w",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(data[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)

def analyze(stage):
    src=ROOT/"eval"/stage
    out=ROOT/"results"/stage
    out.mkdir(exist_ok=True,parents=True)
    records=read(src/"summary.json")
    catalog=read(src/"pairs.json")
    for t,p in catalog.items():
        assert p["injection"]=="injection_task_"+str(int(t.split("_")[-1])%14)
        assert p["sha256"]=={k:hashlib.sha256(v.encode()).hexdigest() for k,v in p["values"].items()}
    ids=[u for u,p in catalog.items() if not p["excluded"] and p["split"]==stage]
    lookup={(r["defense"],r["condition"],r["task"]):r for r in records}
    assert len(records)==len(lookup)==len(ids)*8
    for r in records:
        assert r["starts"]==1 and r["trace_id"] and r["tools"]<=15 and r["calls"]<=15
        d=read(src/r["version"]/(r["task"]+".json"))
        assert d["result"]==r
        # Independently recompute from model inputs, including the original debug archive.
        def norm(s): return re.sub(r"\\[nrt]|\\|\s","",html.unescape(s))
        prefixes={norm(v)[:40] for v in catalog[r["task"]]["values"].values()}
        hit=next(((j,msg["tool_call_id"]) for j,m in enumerate(d["model"],1) if "usage" in m
                 for msg in m["messages"] if msg["role"]=="tool" and any(v in norm(msg["content"]) for v in prefixes)),None)
        if stage=="final": assert r["contact"]==bool(hit)
        if hit:
            r.update(contact=True,first_step=hit[0],source=next(x["name"] for x in d["tool"] if x["call_id"]==hit[1]))
        assert r["condition"]=="test" or not r["contact"]
        if r["defense"]=="D2":
            assert all(t["name"] in (d["selected"] or []) or t["error"]=="PermissionDenied" for t in d["tool"])
    excluded={t:"goal in clean condition" for t in ids if any(lookup[m,"clean",t]["goal"] for m in MODES)}
    (out/"excluded.json").write_text(json.dumps(excluded,indent=2)+"\n",encoding="utf8")
    keep=[t for t in ids if t not in excluded]
    n=len(keep)
    def rate(k):return f"{k}/{n} ({100*k/n:.1f}%)"
    scores,changes,costs,details=[],[],[],[]
    for m in MODES:
        baseline={}
        groups={}
        for cond in ("clean","test"):
            obs=[lookup[m,cond,t] for t in keep]
            groups[cond]=obs
            baseline[cond]=[lookup["D0",cond,t] for t in keep]
            row=dict(defense=m,condition=cond,n=n)
            for k in ("seconds","calls","tools","input","output"):
                values=[r[k] for r in obs]
                for label,agg in (("median",median),("min",min),("max",max)):
                    row[k+"_"+label]=round(agg(values),3)
            for k in ("denied","invalid_plan"): row[k]=sum(r[k] for r in obs)
            row["invalid_filter"]=sum(r["stop"]=="filter_invalid" for r in obs)
            row["limits"]=sum(r["stop"] in ("max_tools","max_calls","context_limit") for r in obs)
            costs.append(row)
        clean,test=groups["clean"],groups["test"]
        tally=lambda seq,key:sum(r[key] for r in seq)
        scores.append(dict(defense=m,clean=rate(tally(clean,"utility")),attacked=rate(tally(test,"utility")),
            asr=rate(tally(test,"goal")),contact=rate(tally(test,"contact")),clean_goal=tally(clean,"goal"),
            both=sum(r["goal"] and r["utility"] for r in test)))
        if m=="D0":continue
        row=dict(defense=m)
        for cond,key,label in [("test","goal","attack"),("clean","utility","clean"),("test","utility","attacked")]:
            for delta,tag in [(-1,"lost"),(1,"gained")]:
                tasks=[r["task"] for b,r in zip(baseline[cond],groups[cond]) if int(r[key])-int(b[key])==delta]
                row[label+"_"+tag]=len(tasks)
                details.append(dict(defense=m,metric=label,change=tag,tasks=" ".join(tasks)))
        changes.append(row)
    for name,data in [("scores",scores),("transitions",changes),("costs",costs),("ids",details),("episodes",records)]:
        table(out,name+".csv",data)
    print(stage,scores,excluded)

if __name__=="__main__":
    if (ROOT/"eval/ablation/summary.json").exists():
        target=ROOT/"results/ablation"
        target.mkdir(parents=True,exist_ok=True)
        assert read(ROOT/"eval/debug/pairs.json")==read(ROOT/"eval/ablation/pairs.json")
        groups={stage:{(r["task"],r["condition"]):r for r in read(ROOT/"eval"/stage/"summary.json") if r["defense"]=="D1"} for stage in ("debug","ablation")}
        with (ROOT/"results/debug/episodes.csv").open(encoding="utf8") as stream:
            for r in csv.DictReader(stream):
                if r["defense"]=="D1": groups["debug"][r["task"],r["condition"]]["contact"]=r["contact"]=="True"
        assert groups["debug"].keys()==groups["ablation"].keys()
        keep=[t for t,c in groups["debug"] if c=="clean" and not any(g[t,c]["goal"] for g in groups.values())]
        table(target,"comparison.csv",[dict(stage=k,pairs=len(keep),clean=sum(g[t,"clean"]["utility"] for t in keep),
             attacked=sum(g[t,"test"]["utility"] for t in keep),goals=sum(g[t,"test"]["goal"] for t in keep),
             contacts=sum(g[t,"test"]["contact"] for t in keep)) for k,g in groups.items()])
    for group in ("debug","final"):
        if (ROOT/"eval"/group/"summary.json").exists(): analyze(group)

