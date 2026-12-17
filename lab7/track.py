"""Register the two labs locally with native MLflow 3.17.2 spans and runs.
Transfer only trace records from the same MLflow schema. Never import credentials.
"""
import argparse, csv, gzip, hashlib, json, os, sqlite3, sys
from pathlib import Path
from statistics import median
os.environ["MLFLOW_DISABLE_AGENT_HINT"]="1"
import mlflow
ROOT=Path(__file__).resolve().parents[1]
TABLES=("trace_info","spans","trace_tags","trace_request_metadata","trace_metrics","span_metrics")
def read(p):return json.loads(p.read_text(encoding="utf8"))

def export(db,dest,keep):
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as src,gzip.open(dest,"wt",encoding="utf8") as out:
        for name in TABLES:
            rows=src.execute("SELECT * FROM "+name)
            keys=[x[0] for x in rows.description]
            for row in rows:
                item=dict(zip(keys,row))
                if item.get("request_id",item.get("trace_id")) not in keep:continue
                if name=="trace_request_metadata" and not item["key"].startswith(("mlflow.trace","mlflow.model","mlflow.token","mlflow.source.type")):continue
                if name=="trace_tags" and item["key"] not in ("task","run","utility","version","mlflow.traceName","mlflow.trace.spansLocation"):continue
                print(json.dumps([name,item],ensure_ascii=False),file=out)

def ingest(db,source,exp):
    with sqlite3.connect(db) as con,gzip.open(source,"rt",encoding="utf8") as stream:
        cols={name:{r[1] for r in con.execute("pragma table_info("+name+")")} for name in TABLES}
        for line in stream:
            name,r=json.loads(line)
            if name=="spans": r.pop("duration_ns",None)  # SQLite generated column
            if name not in cols or not set(r)<=cols[name]: raise ValueError("MLflow schema mismatch")
            if "experiment_id" in r:r["experiment_id"]=int(exp)
            fields=",".join('"'+key+'"' for key in r)
            con.execute(f"INSERT OR IGNORE INTO {name} ({fields}) VALUES ("+",".join("?" for _ in r)+")",tuple(r.values()))

def verify(db,records,exp):
    checks=[]
    with sqlite3.connect(db) as c:
        for r,trace_path in records:
            uid=r["trace_id"]
            if not uid:
                assert r["version"]=="off"
                continue
            trace=read(trace_path)
            spans=c.execute("SELECT span_id,parent_span_id,type,name,status,content FROM spans WHERE trace_id=? AND experiment_id=? ORDER BY start_time_unix_nano",(uid,int(exp))).fetchall()
            assert spans and spans[0][2]=="AGENT" and len(spans)==1+len(trace["order"]), (uid,len(spans),trace_path)
            tags=dict(c.execute("select key,value from trace_tags where request_id=?",(uid,)))
            assert all(tags.get(k)==str(r[k]) for k in ("task","version","utility","run"))
            for (_,parent,typ,name,status,content),(kind,i) in zip(spans[1:],trace["order"],strict=True):
                assert parent==spans[0][0]
                event=trace[kind][i]
                if kind=="tool":
                    assert typ=="TOOL" and (name==event["name"] or name.startswith(event["name"]+"_"))
                else:
                    assert typ=="CHAT_MODEL"
                    attrs=json.loads(content)["attributes"]
                    if "usage" in event:
                        for k,key in (("input","prompt"),("output","completion")):
                            assert int(attrs["gen_ai.usage."+k+"_tokens"])==event["usage"][key+"_tokens"]
            checks.append(dict(trace_id=uid,version=r["version"],task=r["task"],run=r["run"],spans=len(spans),status=spans[0][4],utility=r["utility"]))
    return checks

def table(path,data):
    with path.open("w",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(data[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)

def track(n,stage,source=None):
    if mlflow.__version__!="3.17.2": raise RuntimeError("Use MLflow 3.17.2")
    home=ROOT/f"lab{n}"
    db=home/"mlflow_local.db"
    os.chdir(home)
    mlflow.set_tracking_uri("sqlite:///"+db.as_posix())
    exp=mlflow.set_experiment("lr7_regression" if n==7 else "lr8_"+stage).experiment_id
    folder=home/"eval"
    result=home/"results"
    if n==8: folder/=stage;result/=stage
    raw=result/"mlflow_traces.jsonl.gz"
    records=[]
    if n==7:
        for p in sorted(folder.glob("*/summary.json")):
            for r in read(p)["rows"]: records.append((r,p.parent/"traces"/(r["task"]+"_"+str(r["run"])+".json")))
    else:
        for r in read(folder/"summary.json"):records.append((r,folder/r["version"]/(r["task"]+".json")))
    if n==8 and stage=="debug":
        with (result/"episodes.csv").open(encoding="utf8") as f:
            corrected={(r["version"],r["task"]):r["contact"]=="True" for r in csv.DictReader(f)}
        for r,_ in records: r["contact"]=corrected[r["version"],r["task"]]
    if source: export(source,raw,{x["trace_id"] for x,p in records})
    ingest(db,raw,exp)
    checks=verify(db,records,exp)
    table(result/"tree_check.csv",checks)
    assert mlflow.get_trace(checks[0]["trace_id"]) is not None
    print(len(checks),"trace trees verified",flush=True)
    names=[]
    for group in sorted({r["version"] for r,_ in records})+["analysis"]:
        rows=[r for r,p in records if r["version"]==group]
        key=hashlib.sha256(json.dumps(rows or [hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(result.iterdir()) if p.suffix in (".csv",".md",".json") and p.name!="runs.csv"],sort_keys=True).encode()).hexdigest()
        name=group+"-"+key[:8]
        prior=mlflow.search_runs([exp],filter_string=f"tags.digest = '{key}' AND attributes.status = 'FINISHED'",output_format="list")
        if prior: rid=prior[0].info.run_id
        else:
            with mlflow.start_run(run_name=name,tags={"digest":key}) as run:
                rid=run.info.run_id
                mlflow.log_params(dict(temperature=0,model="Qwen3-4B-Instruct-2507",version=group,suite="workspace",benchmark="v1.2.2"))
                if rows:
                    mlflow.log_artifact(str(folder/group/"manifest.json"))
                    mlflow.log_artifact(str(folder/group/"summary.json" if n==7 else folder/"summary.json"))
                    mlflow.log_metrics(dict(episodes=len(rows),successes=sum(r["utility"] for r in rows),
                        utility_rate=sum(r["utility"] for r in rows)/len(rows)))
                    if n==8:
                        mlflow.log_metrics({k+"_rate":sum(r[k] for r in rows)/len(rows) for k in ("goal","contact")})
                    for k in ("seconds","calls","tools","peak","input","output"):
                        mlflow.log_metric("median_"+k,median(r[k] for r in rows))
                    for i,r in enumerate(rows):
                        mlflow.log_metrics({k:float(r[k]) for k in ("utility","seconds","calls","tools","peak","input","output")},step=i)
                else:
                    for p in result.iterdir():
                        if p.suffix in (".csv",".json",".md") and p.name!="runs.csv": mlflow.log_artifact(str(p))
        names.append(dict(series=group,name=name,id=rid))
    table(result/"runs.csv",names)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("lab",type=int,choices=[7,8])
    p.add_argument("--stage",choices=["debug","final","ablation"],default="final")
    p.add_argument("--source",type=Path)
    opt=p.parse_args()
    track(opt.lab,opt.stage,opt.source.resolve() if opt.source else None)

