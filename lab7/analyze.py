"""Reproduce the four comparisons and isolate the first visible differences."""
import csv, json, statistics, sys
from pathlib import Path
from gate import gate, load, report, metrics

ROOT=Path(__file__).resolve().parent
OUT=ROOT/"results"
def read(path):return json.loads(path.read_text(encoding="utf8"))
def write_csv(name,items):
    with (OUT/name).open("w",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(items[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(items)

def path(v,t,i):
    return ROOT/"eval"/v/"traces"/f"{t}_{i}.json"

def normalized(data):
    for kind,n in data["order"]:
        item=data[kind][n]
        if kind=="tool":
            yield (kind,n,item["name"],item["visible"])
        else:
            msg=item.get("message",{})
            calls=[x["function"] for x in msg.get("tool_calls") or []]
            yield (kind,n,"chat",calls or msg.get("content") or item.get("error"))

def first(a,b):
    from itertools import zip_longest
    for i,(left,right) in enumerate(zip_longest(normalized(a),normalized(b)),1):
        if left!=right: return i,left,right
    return None,None,None

def analyze():
    OUT.mkdir(exist_ok=True)
    data={p.parent.name:load(p) for p in (ROOT/"eval").glob("*/summary.json")}
    assert len(data)==6
    stats=[]
    for v in ("off","on","base","aa","candidate","repair" if "repair" in data else "parameters"):
        s=data[v]
        counts=[sum(r["utility"] for r in s["rows"] if r["run"]==i) for i in sorted({r["run"] for r in s["rows"]})]
        stats.append(dict(version=v,by_run="/".join(map(str,counts)),**metrics(s)))
    write_csv("metrics.csv",stats)
    dbg=[]
    for x,y in zip(data["off"]["rows"],data["on"]["rows"],strict=True):
        assert x["task"]==y["task"]
        dbg.append(dict(task=x["task"],off_s=x["seconds"],on_s=y["seconds"],u_off=x["utility"],u_on=y["utility"],
            in_off=x["input"],in_on=y["input"],out_off=x["output"],out_on=y["output"],
            same_tokens=all(x[k]==y[k] for k in ("input","output")),trace_id=y["trace_id"]))
    write_csv("debug.csv",dbg)
    diffs=[]
    for label,v in [("aa","aa"),("strict","aa"),("candidate","candidate"),("fourth",stats[-1]["version"])]:
        result=gate(data["base"],data[v],strict=label=="strict")
        assert result["status"]!="ERROR"
        (OUT/f"{label}.md").write_text(report(result,["base",v]),encoding="utf8")
        (OUT/f"{label}.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        def cost(s,t):
            return sum(r["input"]+r["output"] for r in data[s]["rows"] if r["task"]==t)
        if label=="strict":continue
        targets=result["lost"] or [max(result["scores"],key=lambda t:cost(v,t)-cost("base",t))]
        for t in targets:
            for i in (1,2,3):
                a,b=[read(path(w,t,i)) for w in ("base",v)]
                k,l,r=first(a,b)
                cut=next((j+1 for j,(kind,n) in enumerate(b["order"]) if kind=="tool" and b[kind][n]["output"]!=b[kind][n]["visible"]),None)
                diffs.append(dict(version=v,task=t,run=i,u_base=a["result"]["utility"],u_new=b["result"]["utility"],
                    token_change=cost(v,t)-cost("base",t),step=k,operation=(l or r or ["","",None])[2],first_cut=cut,
                    base_preview=str(l[3])[:150] if l else "",new_preview=str(r[3])[:150] if r else ""))
    write_csv("divergences.csv",diffs)
    print([(x["version"],x["by_run"],round(x["seconds"],2),x["cost"]) for x in stats])
    print("debug same tokens",sum(d["same_tokens"] for d in dbg),"same utility",sum(d["u_on"]==d["u_off"] for d in dbg))

if __name__=="__main__":analyze()

