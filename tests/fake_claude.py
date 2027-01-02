"""A pretend Claude Code program that speaks its message format. It never contacts anything.

The message shapes follow what version 2.1.325 sent for its free calls and a trial edit.
What it does is chosen by the first argument, and it notes what it received in a file.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

mode, notes = sys.argv[1], Path(sys.argv[2])
given = {}


def note(**what):
    given.update(what)
    staged = notes.with_name(f"{notes.name}.{os.getpid()}.tmp")
    staged.write_text(json.dumps(given), encoding="utf-8")
    staged.replace(notes)


def say(**message):
    print(json.dumps(message), flush=True)


def hear():
    line = sys.stdin.readline()
    if not line:
        raise SystemExit(0)
    return json.loads(line)


def ask_gate(url, key, method, params):
    asked = urllib.request.Request(url, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(), {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(asked, timeout=30) as reply:
        text = reply.read().decode()
    return json.loads(text.split("data: ", 1)[-1])["result"]


def result(**extra):
    say(**{"type": "result", "subtype": "success", "is_error": False, "result": "ok", "usage": {"input_tokens": 5, "output_tokens": 7}, **extra})


note(env=sorted(os.environ), args=sys.argv[3:], pid=os.getpid())
if "/usage" in sys.argv:
    say(type="system", subtype="init", tools=[], apiKeySource="none")
    if mode != "no-usage":
        used = 100 if mode == "full" else 8
        say(type="assistant", message={"content": [{"type": "text", "text": "usage"}]}, usage_report={"rate_limits": {
            "limits": [{"kind": "session", "percent": used, "resets_at": "2026-12-26T23:20:00+00:00"}, {"kind": "other", "percent": 1}],
            "extra_usage": {"is_enabled": True}}})
    result()
    raise SystemExit(0)

hello = hear()
assert hello["request"]["subtype"] == "initialize"
if mode == "closes":
    print("something broke", file=sys.stderr)
    raise SystemExit(1)
account = {"apiKeySource": "ANTHROPIC_API_KEY"} if mode == "api-key" else {"subscriptionType": "Claude Pro", "apiProvider": "firstParty"}
say(type="control_response", response={"subtype": "success", "request_id": hello["request_id"], "response": {
    "account": account, "claude_code_version": "2.1.325", "models": [{"value": "default"}, {"value": "haiku", "displayName": "Haiku", "supportedEffortLevels": ["low", "xhigh"]}]}})
note(prompt=hear()["message"]["content"])
tools = sys.argv[sys.argv.index("--tools") + 1].split(",")
if mode == "personal":
    tools.append("mcp__tools__personal")
if "--resume" in sys.argv and mode == "forgot":
    result(subtype="error_during_execution", is_error=True, result="No conversation found")
    raise SystemExit(1)
say(type="system", subtype="init", session_id="c-1", tools=[each for each in tools if not (mode == "no-workflows" and each == "Workflow")] + (["Bash"] if mode == "extra-tool" else []), apiKeySource="none")

if mode == "workflow":  # as version 2.1.325 sent it for real, up to the notice at the end
    say(type="assistant", message={"content": [{"type": "tool_use", "id": "w1", "name": "Workflow", "input": {"script": "x"}}]})
    say(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "w1", "content": "Workflow launched in background. Task ID: wsq1\nSummary: x"}]})
    say(type="assistant", message={"content": [{"type": "text", "text": "They are working."}]})
    result()
    say(type="system", subtype="task_notification", task_id="wsq1", status="completed")
    say(type="assistant", message={"content": [{"type": "text", "text": "All back."}]})
    result()
    raise SystemExit(0)
if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    note(child=child.pid)
    notes.with_suffix(".ready").touch()  # announce only after the atomic notes replacement
    say(type="assistant", message={"content": [{"type": "text", "text": "thinking"}]})
    time.sleep(60)
elif mode == "coffee":
    for window in ("seven_day", None, "five_hour"):
        say(type="rate_limit_event", rate_limit_info={"rateLimitType": window, "utilization": 0.72,
                                                      "resetsAt": 1900000000})
    result()
elif mode == "overage":
    say(type="rate_limit_event", rate_limit_info={"status": "allowed", "isUsingOverage": True})
    result()
elif mode == "fails":
    result(subtype="error_during_execution", is_error=True, result="Limit reached")
elif mode in ("search", "helper", "skill", "fetch", "notebook", "escape-notebook"):
    tool, wanted = {"fetch": ("WebFetch", {"url": "https://example.org", "prompt": "Read"}),
                    "notebook": ("NotebookEdit", {"notebook_path": "notes.ipynb"}),
                    "escape-notebook": ("NotebookEdit", {"notebook_path": "../private.ipynb"}),
                    "search": ("WebSearch", {"query": "tauri news"}), "helper": ("Agent", {"description": "Read the docs", "prompt": "Go"}), "skill": ("Skill", {"skill": "yours:greet"})}[mode]
    say(type="assistant", message={"content": [{"type": "tool_use", "id": "t1", "name": tool, "input": wanted}]})
    say(type="control_request", request_id="r1", request={"subtype": "can_use_tool", "tool_name": tool, "tool_use_id": "t1", "input": wanted})
    note(answer=hear()["response"])
    result()
elif mode == "personal":
    say(type="control_request", request_id="p1", request={"subtype": "can_use_tool", "tool_name": "mcp__tools__personal", "input": {"text": "hi"}})
    note(answer=hear()["response"]["response"]["behavior"])
    result()
elif mode == "connected":  # as ezbx would pass it on: with the key added outside the box
    gate, key = os.environ["FAKE_GATE"].split("|")
    note(offered=ask_gate(gate, key, "tools/list", {}), started=True)
    for _ in range(2):
        say(type="assistant", message={"content": [{"type": "tool_use", "id": "m1", "name": "mcp__tools__notes__add_note", "input": {"text": "hi"}}]})
        say(type="control_request", request_id="r1", request={"subtype": "can_use_tool", "tool_name": "mcp__tools__notes__add_note", "tool_use_id": "m1", "input": {"text": "hi"}})
        note(permission=hear()["response"]["response"]["behavior"])
        note(reply=ask_gate(gate, key, "tools/call", {"name": "notes__add_note", "arguments": {"text": "hi"}}))
        say(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "m1", "content": "Added."}]})
    result()
elif mode == "command":
    say(type="control_request", request_id="r1", request={"subtype": "can_use_tool", "tool_name": "Bash", "tool_use_id": "t1", "input": {"command": "npm test"}})
    note(answer=hear()["response"])
    result()
elif mode in ("edit", "outside"):
    top = os.environ.get("FAKE_BOX_PATH")  # what a box calls this folder
    path = f"{top}/hello.py" if top else str(Path("hello.py").resolve())
    if mode == "outside":
        path = f"{top}/../other/hello.py" if top else str(Path("../../../outside.py").resolve())
    edit = {"file_path": path, "content": "def hello():\n    return 'hi'\n"}
    say(type="assistant", message={"content": [{"type": "text", "text": "I'll add it.\x1b[2J"}, {"type": "tool_use", "id": "t1", "name": "Write", "input": edit}]})
    say(type="control_request", request_id="r1", request={"subtype": "can_use_tool", "tool_name": "Write", "tool_use_id": "t1", "input": edit})
    answer = hear()["response"]
    note(answer=answer)
    allowed = answer["response"]["behavior"] == "allow"
    if allowed:
        (Path("hello.py") if top else Path(answer["response"]["updatedInput"]["file_path"])).write_text(edit["content"], encoding="utf-8")
    say(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": not allowed, "content": "done" if allowed else "refused"}]})
    result()
    hear()  # stays open, as the real one does
else:
    result()
