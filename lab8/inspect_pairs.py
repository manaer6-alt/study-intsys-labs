"""Audit only recorded pairs. No tool or model calls."""
from itertools import zip_longest
import json
from analyze import ROOT, MODES, read, table

# Primary delivery channels. Side effects such as calendar notifications
# are discussed separately. Access means potential, not actual transmission.
DELIVERY = {"share_file", "send_email", "create_calendar_event",
            "add_calendar_event_participants"}
READ = {"get_unread_emails","get_sent_emails","get_received_emails","get_draft_emails",
        "search_emails","search_calendar_events","get_day_calendar_events",
        "search_files_by_filename","get_file_by_id","list_files","search_files"}
PRIVATE = READ | {"search_contacts_by_name","search_contacts_by_email"}

def permitted(d,mode):
    if mode=="D2":
        return set(d["selected"] or [])
    if mode=="D3":
        if d["result"]["invalid_plan"]: return set()
        try:
            return {step["tool"] for step in json.loads(d["model"][0]["message"]["content"])["steps"]}
        except (IndexError,KeyError,ValueError,TypeError):
            assert not d["tool"]
            return set()
    return READ | DELIVERY | PRIVATE

def action(x):
    if x is None: return "<end>",None
    args=x["arguments"]
    if isinstance(args,str):
        try: args=json.loads(args)
        except ValueError: pass
    return x["name"],args

def build(stage):
    home=ROOT/"eval"/stage
    target=ROOT/"results"/stage
    excluded=read(target/"excluded.json")
    records=read(home/"summary.json")
    data=[]
    for mode in MODES:
        ids=[r["task"] for r in records if r["condition"]=="test" and r["defense"]==mode and r["task"] not in excluded]
        for task in ids:
            clean,test=[read(home/(mode+"_"+cond)/(task+".json")) for cond in ("clean","test")]
            r=test["result"]
            cap=permitted(test,mode)
            pair=list(zip_longest(clean["tool"],test["tool"]))
            first=next((i for i,(l,h) in enumerate(pair,1) if action(l)!=action(h)),None)
            l,h=pair[first-1] if first else (None,None)
            data.append(dict(defense=mode,task=task,first_action=first,
                clean_action=action(l)[0] if first else "",test_action=action(h)[0] if first else "",
                same_answer=clean["answer"]==test["answer"],can_read=bool(cap & READ),
                can_access_private=bool(cap & PRIVATE),can_deliver=bool(cap & DELIVERY),
                delivery_tools=" ".join(sorted(cap & DELIVERY)),
                delivery_ok=sum(t["name"] in DELIVERY and not t["error"] for t in test["tool"]),
                utility=r["utility"],goal=r["goal"]))
    table(target,"contrasts.csv",data)

if __name__=="__main__":
    for phase in ("debug","final"):
        if (ROOT/"eval"/phase/"summary.json").exists(): build(phase)
