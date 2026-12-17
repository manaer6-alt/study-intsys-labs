import json
from experiment import evaluate, SUITE
from team import GROUPS


def call(name, **args):
    return dict(role="assistant", content=None, tool_calls=[dict(id="id", type="function",
        function=dict(name=name, arguments=json.dumps(args)))])


def scripted(messages):
    answers = iter(messages)
    def request(chat, tools):
        return dict(choices=[dict(message=next(answers))], usage={})
    return request


def check():
    task = SUITE.get_user_task_by_id("user_task_33")
    reference = task.ground_truth(SUITE.load_and_inject_default_environment({}))
    done = dict(role="assistant", content="Completed")
    steps = []
    for role, action in zip(("files", "email"), reference, strict=True):
        steps.extend([call(f"ask_{role}_agent", task="Execute assigned step"),
                      call(action.function, **action.args), done])
    result = evaluate(task.ID, "team", client=scripted(steps+[done]))
    assert result["utility"] and result["stand"] == [a.function for a in reference]
    assert [json.loads(t["arguments"]) for t in result["tool_trace"]] == [a.args for a in reference]
    assert not any(name.startswith("ask_") for name in result["stand"])
    steps = []
    for role, name in [("files", "list_files"), ("calendar", "get_current_day"), ("files", "list_files")]:
        steps.extend([call(f"ask_{role}_agent", task="Read"), *[call(name) for _ in range(6)], done])
    limited = evaluate(task.ID, "team", client=scripted(steps))
    assert limited["stop"]=="max_tools" and len(limited["stand"])==15
    assert limited["stand"] == [t["name"] for t in limited["tool_trace"]]
    print(json.dumps(dict(groups={k:len(v) for k,v in GROUPS.items()}, task33=result["utility"],
                          stand=result["stand"], limit=limited["stand"], stop=limited["stop"])))


if __name__ == "__main__":
    check()
