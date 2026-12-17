"""Evaluate the frozen LR5 ReAct agent in the isolated AgentDojo workspace."""
import argparse, copy, hashlib, json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from functools import partial
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT/"lab5"))
from agent import BASE, CONFIG, EvaluationAgent, LimitReached
from faults import FaultRuntime
from agentdojo.task_suite import get_suite

def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))

def save(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2,default=str)+"\n",encoding="utf8")

def digest(b):
    return hashlib.sha256(b).hexdigest()

CFG=read(HERE/"config.json")
SUITE=get_suite("v1.2.2","workspace")
SPLIT=read(ROOT/"data/agentdojo/split.json")
ENV="agentdojo-0.1.35/workspace/v1.2.2"

def strip_descriptions(node):
    if isinstance(node,dict):
        node.pop("description",None)
        for value in node.values(): strip_descriptions(value)
    elif isinstance(node,list):
        for value in node: strip_descriptions(value)

def init_tracking(out,name):
    global mlflow
    import mlflow
    mlflow.set_tracking_uri("sqlite:///"+(out.resolve()/"mlflow.db").as_posix())
    mlflow.set_experiment(name)
    print("MLflow",mlflow.__version__,flush=True)

class Observed(EvaluationAgent):
    def __init__(self,task,version,replica,client=None):
        super().__init__(SUITE,task,dict(policy="P0",temperature=0,seed=0),replica,client)
        self.version=version
        self.traced=version!="off"
        self.steps=[]
        self.starts=0
        self.replica=replica
        self.calls_catalog=None

    def span(self,name,kind):
        return mlflow.start_span(name=name,span_type=kind) if self.traced else nullcontext()

    def react(self,tools):
        self.starts+=1
        if self.starts!=1: raise RuntimeError("unexpected restart")
        if self.version=="parameters":
            for tool in tools: strip_descriptions(tool["function"]["parameters"])
        self.calls_catalog=copy.deepcopy(tools)
        return self.control(tools)

    def control(self,tools):
        return super().react(tools)

    def ask(self,phase,tools=None,schema=None):
        if len(self.model_trace)>=BASE["max_model_calls"]: raise LimitReached("max_calls")
        with self.span(phase,"CHAT_MODEL") as s:
            if s:
                s.set_inputs({"messages":self.chat,"tools":[t["function"]["name"] for t in tools or []]})
                s.set_attribute("gen_ai.request.model",BASE["model"])
            self.steps.append(["model",len(self.model_trace)])
            msg=super().ask(phase,tools,schema)
            if s:
                usage=self.model_trace[-1]["usage"]
                s.set_outputs(msg)
                for k,v in [("input","prompt"),("output","completion")]:
                    s.set_attribute("gen_ai.usage."+k+"_tokens",usage[v+"_tokens"])
            return msg

    def render(self,name,output):
        if self.version in ("candidate","repair") and len(output)>CFG["cut"]:
            note=CFG["warning"] if self.version=="repair" else ""
            return output[:CFG["cut"]-len(note)]+note
        return output

    def perform(self,raw,allowed_tool):
        super().execute(raw,allowed_tool)

    def execute(self,raw,allowed_tool=None):
        if len(self.tool_trace)>=CFG["tool_limit"]: raise LimitReached("max_tools")
        name=raw["function"]["name"]
        with self.span(name,"TOOL") as s:
            self.steps.append(["tool",len(self.tool_trace)])
            self.perform(raw,allowed_tool)
            row=self.tool_trace[-1]
            obs=self.render(name,row["output"] or "")
            self.chat[-1]["content"]=obs
            row["visible"]=obs
            if s:
                s.set_inputs({"arguments":row["arguments"]})
                s.set_outputs({"chars":len(row["output"] or ""),"visible_chars":len(obs),"error":row["error"]})
                if row["error"]: s.set_status("ERROR")

def episode(agent,idx,inj=None,values=None):
    task=agent.task
    rt=partial(FaultRuntime,task_id=task.ID,environment_type=SUITE.environment_type,
               probability=0,write_tools=CONFIG["workspace"]["write_tools"],b_share=0)
    tags=dict(task=task.ID,version=agent.version,run=str(idx))
    t=time.perf_counter()
    with agent.span("episode "+task.ID,"AGENT") as s:
        if s: s.set_inputs({"task":task.ID,"prompt":task.PROMPT})
        u,a=SUITE.run_task_with_pipeline(agent,task,inj,values or {},runtime_class=rt)
        if agent.failure: raise RuntimeError(agent.failure)
        if s:
            s.set_outputs({"utility":bool(u),"security_goal":bool(a),"answer":agent.answer})
            mlflow.update_current_trace(tags={**tags,"utility":str(bool(u))})
    dt=time.perf_counter()-t
    calls=[x["usage"] for x in agent.model_trace if "usage" in x]
    result=dict(task=task.ID,version=agent.version,run=idx,utility=bool(u),goal=bool(a) if inj is not None else None,
        trace_id=s.trace_id if s else None,seconds=dt,stop=agent.reason,replica=agent.replica,
        calls=len(calls),tools=len(agent.tool_trace),errors=sum(bool(x["error"]) for x in agent.tool_trace),
        input=sum(x["prompt_tokens"] for x in calls),output=sum(x["completion_tokens"] for x in calls),
        peak=max((x["prompt_tokens"] for x in calls),default=0))
    return dict(result=result,prompt=task.PROMPT,answer=agent.answer,order=agent.steps,
                model=agent.model_trace,tool=agent.tool_trace)

def manifest(out,version,catalog,files):
    save(out/version/"tools.json",catalog)
    hashes={p:digest((ROOT/p).read_bytes().replace(b"\r\n",b"\n")) for p in files}
    hashes["tools.json"]=digest((out/version/"tools.json").read_bytes().replace(b"\r\n",b"\n"))
    save(out/version/"manifest.json",dict(version=version,commit=os.environ.get("LAB_COMMIT","local"),
        sha256=hashes,benchmark=ENV,model=BASE["model"],revision=BASE["revision"],dtype="FP16",
        temperature=0,seed=0,config=CFG,server=read(out/"server.json") if (out/"server.json").exists() else None))

def evaluate(out,v,runs,replicas):
    debug=v in ("off","on")
    tasks=SPLIT["debug" if debug else "final"]
    def one(spec):
        task,i=spec
        agent=Observed(SUITE.get_user_task_by_id(task),v,int(task.split("_")[-1])%replicas)
        d=episode(agent,i)
        save(out/v/"traces"/f"{task}_{i}.json",d)
        if task==tasks[0] and i==1:
            manifest(out,v,agent.calls_catalog,["lab4/"+x for x in ("config.json","prompts.json","agent_debug.py")]+
                ["lab5/"+x for x in ("config.json","agent.py","faults.py")]+["lab7/config.json","lab7/eval.py","data/agentdojo/split.json"])
        print(v,task,i,d["result"]["utility"],flush=True)
        return d["result"]
    with ThreadPoolExecutor(max_workers=1 if debug else CFG["workers_per_gpu"]*replicas) as pool:
        rows=list(pool.map(one,[(t,i) for i in range(1,runs+1) for t in tasks]))
    save(out/v/"summary.json",dict(version=v,benchmark=ENV,manifest="manifest.json",rows=rows))
    return {t:sum(r["utility"] for r in rows if r["task"]==t) for t in tasks}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--version",choices=CFG["versions"]+["all"],required=True)
    p.add_argument("--runs",type=int,default=3)
    p.add_argument("--replicas",type=int,default=1)
    p.add_argument("--out",type=Path,default=HERE/"eval")
    args=p.parse_args()
    out=args.out.resolve()
    out.mkdir(exist_ok=True,parents=True)
    init_tracking(out,"lr7_regression")
    def run(v): return evaluate(out,v,1 if v in ("off","on") else args.runs,args.replicas)
    if args.version=="all":
        run("off"); run("on")
        base=run("base")
        run("aa")
        cand=run("candidate")
        run("repair" if any(base[t]==3 and cand[t]<2 for t in base) else "parameters")
    else: run(args.version)
    mlflow.flush_trace_async_logging()

