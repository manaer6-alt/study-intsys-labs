"""Replay the LR4 scripted calendar client. All token counts here are synthetic."""
from eval import *
from check_modes import ScriptedModel
from gate import gate
import mlflow
import tempfile

def scenario(broken):
    model=ScriptedModel()
    def client(messages,**kwargs):
        if broken and messages[-1]["role"]=="tool":
            messages[-1]["content"]=""
        if not messages[-1]["content"]:
            msg=dict(role="assistant",content="No result.")
        else:
            reply=model.complete(messages,"action")
            if "tool" in reply:
                fn=dict(name=reply["tool"],arguments=json.dumps(reply["arguments"]))
                msg=dict(role="assistant",content=None,tool_calls=[dict(id="fixture",type="function",function=fn)])
            else: msg=dict(role="assistant",content=reply["answer"])
        return dict(choices=[dict(message=msg)],usage=dict(prompt_tokens=len(messages)*10,completion_tokens=3))
    return Observed(SUITE.get_user_task_by_id("user_task_0"),"broken" if broken else "scripted",0,client)

def main(path):
    init_tracking(path,"lr7_control")
    normal,broken=[],[]
    for flag,rows in ((False,normal),(True,broken)):
        for i in (1,2,3):
            run=episode(scenario(flag),i)
            rows.append(run["result"])
    assert all(r["utility"] for r in normal) and not any(r["utility"] for r in broken)
    decision=gate(dict(benchmark=ENV,rows=normal),dict(benchmark=ENV,rows=broken))
    assert decision["status"]=="FAIL"
    mlflow.flush_trace_async_logging()
    spans=sorted(mlflow.get_trace(normal[0]["trace_id"]).data.spans,key=lambda s:s.start_time_ns)
    assert [s.span_type for s in spans]==["AGENT","CHAT_MODEL","TOOL","CHAT_MODEL"]
    assert all(s.parent_id==spans[0].span_id for s in spans[1:])
    for tag in ("input","output"):
        assert sum(s.attributes.get("gen_ai.usage."+tag+"_tokens",0) for s in spans)==normal[0][tag]
    print("Scripted control",decision["status"],flush=True)
    save(path/"control.json",dict(scripted=True,normal=normal,broken=broken,gate=decision,tree=[s.name for s in spans]))

if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path=Path(folder)
        main(path)
        if "--save" in sys.argv: save(HERE/"results/control.json",read(path/"control.json"))

