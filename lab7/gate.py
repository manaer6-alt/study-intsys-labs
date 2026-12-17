"""Deterministic gate: no network or model calls."""
import argparse, json, math, sys
from pathlib import Path
from statistics import median

def index(summary):
    runs={}
    for r in summary["rows"]:
        t,i=r["task"],r["run"]
        if not isinstance(t,str) or not t or type(i)!=int or i not in (1,2,3) or type(r["utility"])!=bool:
            raise ValueError("invalid task, run or utility")
        if any(type(r[k]) not in (int,float) or not math.isfinite(r[k]) or r[k]<0 for k in ("input","output","seconds")):
            raise ValueError("invalid costs")
        if i in runs.setdefault(t,{}): raise ValueError("duplicate run")
        runs[t][i]=r
    if not runs or any(len(v)!=3 for v in runs.values()): raise ValueError("missing runs")
    return {t:sum(r["utility"] for r in v.values()) for t,v in runs.items()}

def metrics(s):
    rows=s["rows"]
    tools=sum(r.get("tools",0) for r in rows)
    return dict(passed=sum(r["utility"] for r in rows),n=len(rows),
        cost=median(r["input"]+r["output"] for r in rows),seconds=median(r["seconds"] for r in rows),
        calls=sum(r.get("calls",0) for r in rows),tools=tools,errors=sum(r.get("errors",0) for r in rows),
        limits=sum(r.get("stop","completed")!="completed" for r in rows),peak=max(r.get("peak",0) for r in rows))

def gate(base,cand,strict=False,tests=True):
    try:
        a,b=index(base),index(cand)
        if a.keys()!=b.keys() or not base["benchmark"] or base["benchmark"]!=cand["benchmark"]:
            raise ValueError("different tasks or benchmark")
        x,y=metrics(base),metrics(cand)
    except (ValueError,TypeError,KeyError,AttributeError) as e:
        return dict(status="ERROR",reasons=[str(e)])
    protected=[t for t in a if a[t]==3]
    lost=[t for t in protected if b[t]<(3 if strict else 2)]
    gained=[t for t in a if a[t]<2<=b[t]]
    delta=sum(b[t]-a[t] for t in a if t not in protected)
    reasons=[]
    if not tests: reasons.append("Не прошли проверки без модели")
    if lost: reasons.append("Утрачены защищаемые задачи")
    fail=bool(reasons)
    if len(protected)<5: reasons.append("Меньше пяти защищаемых задач")
    if delta<=-3: reasons.append("Падение на остальных задачах не менее одной в среднем за повтор")
    for k,label in [("seconds","времени"),("cost","затрат токенов")]:
        if y[k]>1.25*x[k]: reasons.append("Рост медианы "+label+" больше 25 %")
    return dict(status="FAIL" if fail else "REVIEW" if reasons else "PASS",
        reasons=reasons or ["Все условия выполнены"],protected=protected,lost=lost,gained=gained,
        delta_other=delta/3,base=x,candidate=y,scores={t:[a[t],b[t]] for t in a})

def load(path):
    s=json.loads(path.read_text(encoding="utf-8-sig"))
    m=json.loads((path.parent/s["manifest"]).read_text(encoding="utf-8-sig"))
    if m["version"]!=s["version"] or m["benchmark"]!=s["benchmark"] or any(
        r["version"]!=m["version"] or (not r["trace_id"] and s["version"]!="off") for r in s["rows"]):
        raise ValueError("manifest mismatch or missing trace")
    return s

def report(result,versions):
    lines=["# Проверка "+ " → ".join(versions),"","**"+result["status"]+"**. "+". ".join(result["reasons"])+".",""]
    if result["status"]=="ERROR":return "\n".join(lines)
    for v in versions:
        lines.append(f"[{v} · манифест](../eval/{v}/manifest.json) · [{v} · сводка](../eval/{v}/summary.json)  ")
    lines+=["","|Версия|Зачёты|Медиана токенов|Медиана, с|Вызовы модели|Ошибки / инструменты|Остановки|Макс. вход|","|---|---|---|---|---|---|---|---|"]
    for v,key in zip(versions,("base","candidate")):
        x=result[key]
        lines.append(f"|{v}|{x['passed']}/{x['n']}|{x['cost']:g}|{x['seconds']:.2f}|{x['calls']}|{x['errors']}/{x['tools']}|{x['limits']}|{x['peak']}|")
    lines+=["",f"Защищено {len(result['protected'])}. Изменение на остальных за повтор {result['delta_other']:+.2f}.",
            "","Новый успех означает переход от 0–1 к 2–3 зачётам. Потеря учитывается только у защищаемых задач.",
            "","|Задача|База|Проверка|Результат|Трассы базы|Трассы проверки|","|---|---|---|---|---|---|"]
    for t,(a,b) in result["scores"].items():
        label=next((l for k,l in [("lost","Потеря"),("gained","Новый успех"),("protected","Сохранена")] if t in result[k]),"—")
        refs=[" · ".join(f"[{i}](../eval/{v}/traces/{t}_{i}.json)" for i in range(1,4)) for v in versions]
        lines.append(f"|{t}|{a}/3|{b}/3|{label}|{refs[0]}|{refs[1]}|")
    return "\n".join(lines).replace("  \n","\n\n")+"\n"

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("base",type=Path)
    p.add_argument("candidate",type=Path)
    p.add_argument("--strict",action="store_true")
    p.add_argument("--tests-failed",action="store_true")
    p.add_argument("--report",type=Path,default=Path("gate_report.md"))
    args=p.parse_args()
    paths=[args.base,args.candidate]
    try:
        a,b=map(load,paths)
        result=gate(a,b,args.strict,not args.tests_failed)
        expected=set(json.loads((Path(__file__).resolve().parents[1]/"data/agentdojo/split.json").read_text(encoding="utf8"))["final"])
        if set(index(a))!=expected: raise ValueError("expected exact final task set")
    except (ValueError,OSError,KeyError,TypeError) as e:
        result=dict(status="ERROR",reasons=[str(e)])
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(report(result,[v.parent.name for v in paths]),encoding="utf8")
    print(result["status"],result["reasons"])
    sys.exit({"FAIL":1,"ERROR":2}.get(result["status"],0))

