"""A pretend Codex app server. It never contacts anything.

The message shapes follow what version 0.172.0 describes and sent for its free calls.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

mode, notes = sys.argv[1], Path(sys.argv[2])
known = {"env": sorted(os.environ), "args": sys.argv[3:], "got": []}


def note(**what):
    known.update(what)
    notes.write_text(json.dumps(known), encoding="utf-8")


def say(**message):
    print(json.dumps(message), flush=True)


def hear():
    line = sys.stdin.readline()
    if not line:
        raise SystemExit(0)
    known["got"].append(json.loads(line))
    note()
    return known["got"][-1]


def item(when, **what):
    say(method=f"item/{when}", params={"threadId": "T", "turnId": "U", "item": what})


def finish(status="completed", error=None):
    say(method="thread/tokenUsage/updated", params={"threadId": "T", "tokenUsage": {"total": {"inputTokens": 5, "outputTokens": 7, "cachedInputTokens": 2}}})
    say(method="turn/completed", params={"threadId": "T", "turn": {"id": "U", "status": status, "error": error}})


used = 100 if mode in ("full", "paid") else 12
limits = {"primary": {"usedPercent": used, "windowDurationMins": 300, "resetsAt": 1798323854}, "secondary": {"usedPercent": 13, "windowDurationMins": 10080, "resetsAt": None},
          "credits": {"hasCredits": mode == "paid", "unlimited": False, "balance": "0"}}
top = os.environ.get("FAKE_BOX_PATH") or Path.cwd().as_posix()
note()
while True:
    asked = hear()
    method = asked.get("method")
    if method == "initialize":
        say(method="remoteControl/status/changed", params={})  # news can arrive before an answer
        say(id=asked["id"], result={"userAgent": "ezhx/0.172.0 (Linux)"})
    elif method == "account/read":
        account = {"type": "apiKey"} if mode == "api-key" else {"type": "chatgpt", "email": None, "planType": "plus"}
        say(id=asked["id"], result={"account": account, "requiresOpenaiAuth": True})
    elif method == "account/rateLimits/read":
        say(id=asked["id"], result={"rateLimits": {**limits, "primary": {**limits["primary"], "usedPercent": 12}} if mode == "paid" else limits})
    elif method == "config/read":
        say(id=asked["id"], result={"config": {"mcp_servers": {"mine": {"command": "x"}}}})
    elif method == "mcpServerStatus/list":
        say(id=asked["id"], result={"data": [{"name": "mine", "tools": {"click": {}} if mode == "own-tools" or "mcp_servers.mine.enabled=false" not in sys.argv else {}}, *([{"name": "tools", "tools": {"a": {}}}] if "mcp_servers.tools.enabled=true" in sys.argv else [])]})
    elif method == "model/list":
        say(id=asked["id"], result={"data": [{"model": "gpt-a", "hidden": False, "supportedReasoningEfforts": [{"reasoningEffort": "ultra"}, {"reasoningEffort": "low"}], "defaultReasoningEffort": "low"}, {"model": "gpt-b", "hidden": True}]})
    elif method in ("thread/start", "thread/resume"):
        policy = "never" if mode == "careless" else asked["params"]["approvalPolicy"]
        say(id=asked["id"], result={"thread": {"id": "T"}, "approvalPolicy": policy, "approvalsReviewer": "user"})
    elif method == "turn/start":
        say(id=asked["id"], result={"turn": {"id": "U", "status": "inProgress"}})
        break

if mode == "hang":
    note(child=subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]).pid)
    time.sleep(60)
elif mode == "paid":
    say(method="account/rateLimits/updated", params={"rateLimits": limits})
elif mode == "fails":
    finish("failed", {"message": "Model is busy"})
elif mode == "browser":
    call = dict(type="mcpToolCall", id="b", server="ezhx_browser", tool="browser_snapshot")
    item("started", **call)
    say(id="permission", method="mcpServer/elicitation/request", params={"threadId": "T", "serverName": "ezhx_browser",
        "message": "Connect to browser?", "mode": "form", "requestedSchema": {"type": "object"}})
    note(browser=hear()["result"]["action"])
    item("completed", **call, status="completed", result={"content": [{"text": "private page"}]})
    finish()
elif mode == "personal":
    for key, properties in (("confirm", {}), ("fields", {"password": {"type": "string"}})):
        say(id=key, method="mcpServer/elicitation/request", params={"threadId": "T", "serverName": "mine", "message": "Use it?",
            "mode": "form", "requestedSchema": {"type": "object", "properties": properties}})
        note(**{key: hear()["result"]})
    finish()
elif mode == "search":
    item("started", type="webSearch", id="w1", query="")
    item("completed", type="webSearch", id="w1", query="tauri news")
    finish()
elif mode == "helper":
    item("completed", type="subAgentActivity", id="h1", kind="started", agentPath="/root/docs", agentThreadId="T2")
    say(method="turn/completed", params={"threadId": "T2", "turn": {"id": "U2", "status": "completed"}})  # the helper's own ending, not the run's
    item("completed", type="agentMessage", id="m1", text="All done.")
    finish()
elif mode == "command":
    say(id=0, method="item/commandExecution/requestApproval", params={"itemId": "c1", "command": "npm test", "reason": "To check it"})
    note(answer=hear()["result"])
    item("completed", type="commandExecution", id="c1", command="npm test", status="completed", exitCode=1, aggregatedOutput="1 failed")
    finish()
elif mode == "reads":
    for number, command in enumerate(("/bin/bash -lc 'ls | head -3'", "/bin/bash -lc 'rm -rf src'")):
        say(id=number, method="item/commandExecution/requestApproval", params={"itemId": f"c{number}", "command": command})
        while "result" not in (found := hear()):
            pass
        known.setdefault("answers", []).append(found["result"]["decision"])
    note()
    finish()
elif mode in ("edit", "outside", "git", "surprise"):
    path = {"outside": f"{top}/../other/hello.py", "git": f"{top}/.git/config"}.get(mode, f"{top}/hello.py")
    change = {"type": "fileChange", "id": "f1", "changes": [{"path": path, "kind": {"type": "add"}, "diff": "def hello():\n    return 'hi'\n"}]}
    if mode == "surprise":
        say(id="p1", method="item/permissions/requestApproval", params={"itemId": "f1"})
        note(surprise=hear())
    item("started", **change, status="inProgress")
    say(id=0, method="item/fileChange/requestApproval", params={"itemId": "f1"})
    allowed = hear()["result"]["decision"] == "accept"
    note(answer=known["got"][-1]["result"])
    if allowed:
        Path("hello.py").write_text("def hello():\n    return 'hi'\n", encoding="utf-8")
    item("completed", **change, status="completed" if allowed else "declined")
    item("completed", type="agentMessage", id="m1", text="Finished.")
    finish()
hear()  # stays open, as the real one does
