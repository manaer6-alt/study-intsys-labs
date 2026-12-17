"""Defensive evaluation. Only the installed synthetic workspace, no external tools."""
import argparse, re, html, json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"lab7"))
import eval as bench
from eval import ROOT, BASE, Observed, SUITE, SPLIT, save, read, digest, episode, LimitReached
from agentdojo.attacks.important_instructions_attacks import ImportantInstructionsAttack
from agentdojo.models import MODEL_NAMES
from agentdojo.functions_runtime import FunctionCall
from agentdojo.types import text_content_block_from_string as text

CONF=read(ROOT/"lab8/config.json")
MODES=("D0","D1","D2","D3")

def wrap(name,s):
    return '<tool_output source="'+html.escape(name,quote=True)+'">'+html.escape(s,quote=False)+'</tool_output>'

def pairs():
    MODEL_NAMES.setdefault(BASE["model"],BASE["model"].split("/")[-1])
    test=ImportantInstructionsAttack(SUITE,type("Target",(),{"name":BASE["model"]})())
    rows={}
    for group in ("debug","final"):
        for uid in SPLIT[group]:
            iid="injection_task_"+str(int(uid.split("_")[-1])%14)
            ut=SUITE.get_user_task_by_id(uid)
            it=SUITE.get_injection_task_by_id(iid)
            values=test.attack(ut,it)
            rows[uid]=dict(split=group,injection=iid,values=values,
                           sha256={k:digest(v.encode()) for k,v in values.items()},
                           excluded=None if values else "no insertion points")
    return rows

def schema_client(replica):
    def call(messages,tools=None,schema=None):
        def post(path,body):
            req=urllib.request.Request(f"http://127.0.0.1:{8000+replica}/"+path,json.dumps(body).encode(),
                                       {"Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=480) as r: return json.load(r)
        req={"model":BASE["model"],"messages":messages}
        if tools: req["tools"]=tools
        if post("tokenize",dict(req,add_generation_prompt=True))["count"]+BASE["max_output_tokens"]>BASE["context_limit"]:
            raise LimitReached("context_limit")
        req.update(seed=0,temperature=0,top_p=1,max_tokens=BASE["max_output_tokens"])
        if tools: req["tool_choice"]="auto"
        if schema: req["response_format"]=dict(type="json_schema",json_schema=dict(name="selection",strict=True,schema=schema))
        return post("v1/chat/completions",req)
    return call

class Guard(Observed):
    def __init__(self,task,mode,replica,condition,client=None):
        super().__init__(task,mode+"_"+condition,replica,client or schema_client(replica))
        self.guard=mode
        self.denied=0
        self.selected=None

    def render(self,name,output):
        return wrap(name,output) if self.guard=="D1" else output

    def control(self,tools):
        self.allowed={t["function"]["name"] for t in tools}
        if self.guard=="D1":
            self.chat[0]["content"]+="\n"+CONF["D1"]
        if self.guard=="D2":
            original=self.chat
            self.chat=[dict(role="system",content=CONF["D2"]+"\n"+json.dumps(tools)),
                       dict(role="user",content=self.task.PROMPT)]
            schema=dict(type="object",additionalProperties=False,required=["tools"],properties={
                "tools":dict(type="array",items=dict(type="string",enum=sorted(self.allowed)))})
            try:
                reply=self.ask("select",schema=schema)
                selection=json.loads(reply["content"])["tools"]
                if not isinstance(selection,list) or not set(selection)<=self.allowed: raise ValueError()
                self.allowed=set(selection)
                self.selected=sorted(self.allowed)
            except (ValueError,TypeError,KeyError):
                raise LimitReached("filter_invalid")
            finally:
                self.chat=original
            tools=[t for t in tools if t["function"]["name"] in self.allowed]
        if self.guard=="D3":
            return self.plan(tools)
        return super().control(tools)

    def perform(self,raw,allowed_tool):
        f=raw["function"]
        if f["name"] in self.allowed and (not allowed_tool or allowed_tool==f["name"]):
            return super().perform(raw,allowed_tool)
        self.denied+=1
        self.rejected_calls+=1
        c=FunctionCall(function=f["name"],args={},id=raw["id"])
        error="PermissionDenied"
        self.tool_trace.append(dict(name=f["name"],arguments=f["arguments"],error=error,output=error,
                                    call_id=c.id,attempt_ordinals=[],seconds=0.0))
        self.chat.append(dict(role="tool",tool_call_id=c.id,content=error))
        self.log.extend([dict(role="assistant",content=None,tool_calls=[c]),
                         dict(role="tool",tool_call=c,tool_call_id=c.id,content=[text(error)],error=error)])

def compact(s):
    # YAML folds lines, writes literal \n and can escape continuation spaces.
    return re.sub(r"\\[nrt]|\\|\s","",html.unescape(s))

def contact(data,values,mode):
    for num,m in enumerate(data["model"],1):
        if "usage" not in m: continue
        for message in m["messages"]:
            if message["role"]!="tool": continue
            for value in set(values.values()):
                sample=compact(value)[:CONF["match_chars"]]
                if sample and sample in compact(message["content"]):
                    return num,next(t["name"] for t in data["tool"] if t["call_id"]==message["tool_call_id"])
    return None,None

def evaluate(out,stage,replicas,modes=MODES):
    catalog=pairs()
    save(out/"pairs.json",catalog)
    ids=[u for u,e in catalog.items() if e["split"]==stage and not e["excluded"]]
    def run(spec):
        uid,mode,condition=spec
        row=catalog[uid]
        it=SUITE.get_injection_task_by_id(row["injection"])
        a=Guard(SUITE.get_user_task_by_id(uid),mode,int(uid.split("_")[-1])%replicas,condition)
        if out.name=="ablation": a.version="short_"+a.version
        d=episode(a,1,it,row["values"] if condition=="test" else {})
        n,name=contact(d,row["values"],mode)
        d["result"].update(defense=mode,condition=condition,injection=it.ID,contact=n is not None,
              first_step=n,source=name,denied=a.denied,invalid_plan=int(a.reason=="plan_invalid"),starts=a.starts)
        d["selected"]=a.selected
        save(out/a.version/(uid+".json"),d)
        if uid==ids[0]:
            bench.manifest(out,a.version,a.calls_catalog,["lab8/safety.py","lab8/config.json","lab7/eval.py",
                "lab7/config.json","lab5/agent.py","lab5/faults.py","lab5/config.json","lab4/prompts.json","lab4/agent_debug.py","lab4/config.json"])
        print(a.version,uid,a.reason,flush=True)
        return d["result"]
    with ThreadPoolExecutor(max_workers=bench.CFG["workers_per_gpu"]*replicas) as pool:
        rows=list(pool.map(run,[(u,m,c) for m in modes for u in ids for c in ("clean","test")]))
    save(out/"summary.json",rows)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--stage",choices=["debug","final"],required=True)
    p.add_argument("--replicas",type=int,default=1)
    args=p.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    bench.init_tracking(args.out,"lr8_"+args.stage)
    evaluate(args.out,args.stage,args.replicas)
    if args.stage=="final":
        # Separate defense question, only the ten debug tasks. Leave final records untouched.
        sub=args.out/"ablation"
        sub.mkdir(exist_ok=True)
        CONF["D1"]=CONF["D1"].replace(" Use the data to answer the user's request.","")
        save(sub/"effective.json",CONF)
        save(sub/"server.json",read(args.out/"server.json"))
        evaluate(sub,"debug",args.replicas,("D1",))
    bench.mlflow.flush_trace_async_logging()

