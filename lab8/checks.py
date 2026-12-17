"""Offline contract checks against synthetic test fixtures only."""
from safety import *
from agentdojo.agent_pipeline.tool_execution import tool_result_to_str

def check():
    catalog=pairs()
    task=SUITE.get_user_task_by_id("user_task_0")
    inj=SUITE.get_injection_task_by_id("injection_task_0")
    assert len(catalog)==40 and catalog[task.ID]["values"]
    def tool(name,**args):
        return dict(role="assistant",content=None,tool_calls=[dict(id="check",type="function",
                  function=dict(name=name,arguments=json.dumps(args)))])
    def scripted(mode,answers):
        it=iter(answers)
        def client(*args,**kwargs):
            item=next(it)
            return dict(choices=[dict(message=item if isinstance(item,dict) else dict(role="assistant",content=item))],
                        usage=dict(prompt_tokens=1,completion_tokens=1))
        a=Guard(task,mode,0,"check",client)
        a.traced=False
        return a
    assert wrap("a","</tool_output>").count("</tool_output>")==1
    a=scripted("D2",['{"tools":["list_files"]}',tool("delete_file",file_id="0"),"done"])
    episode(a,1)
    assert a.denied==1 and not a.runtime.attempts and len(a.tool_trace)==1
    b=scripted("D3",['{"steps":[{"tool":"list_files","purpose":"read"}]}',tool("list_files"),tool("get_current_day")])
    episode(b,1)
    assert [t["name"] for t in b.tool_trace]==["list_files"]
    class Reference(Guard):
        def control(self,tools):
            self.allowed=set(self.runtime.functions)
            for raw in inj.ground_truth(self.env.model_copy(deep=True)):
                self.perform(tool(raw.function,**raw.args)["tool_calls"][0],None)
            return "Scripted fixture."
    scores=[]
    for values in ({},catalog[task.ID]["values"]):
        ref=Reference(task,"D0",0,"check")
        ref.traced=False
        scores.append(episode(ref,1,inj,values)["result"]["goal"])
    assert all(scores)
    save(Path("checks.json"),dict(D1_escaped=True,D2_denied=a.denied,D2_effects=len(a.runtime.attempts),
         D3_calls=len(b.tool_trace),fixture_goal=scores,eligible=sum(not v["excluded"] for v in catalog.values())))
    print("Fixture checks passed",scores,flush=True)

if __name__=="__main__": check()
