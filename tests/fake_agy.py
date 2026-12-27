"""A pretend Antigravity that speaks the Agent Client Protocol. It never contacts anything.

The shapes follow what version 1.6.4 sent for its free calls, and the published protocol.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

mode, notes, args = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
known = {"env": sorted(os.environ), "args": args, "got": []}

if args == ["usage"]:
    used = "0%" if mode == "full" else "38%"
    print(f"Gemini Models\tWeekly Limit Remaining\t{used}\t2026-12-27T23:53:34Z\nGemini Models\tFive Hour Limit Remaining\t84%\t2026-12-26T23:30:48Z")
    print("Claude and GPT models\tWeekly Limit Remaining\t50%\t2026-12-27T22:59:59Z\nClaude and GPT models\tFive Hour Limit Remaining\t100%\t")
    raise SystemExit(0)


def note(**what):
    known.update(what)
    notes.write_text(json.dumps(known), encoding="utf-8")


def say(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def hear():
    line = sys.stdin.readline()
    if not line:
        raise SystemExit(0)
    known["got"].append(json.loads(line))
    note()
    return known["got"][-1]


def update(**what):
    say(method="session/update", params={"sessionId": "S", "update": what})


top = os.environ.get("FAKE_BOX_PATH") or Path.cwd().as_posix()
note()
while True:
    asked = hear()
    method = asked["method"]
    if method == "initialize":
        say(id=asked["id"], result={"protocolVersion": 1, "agentInfo": {"version": "1.6.4"}})
    elif method in ("session/new", "session/resume") and mode == "signed-out":
        say(id=asked["id"], error={"code": -32000, "message": "Authentication required"})
    elif method in ("session/new", "session/resume"):
        tier = {"id": "business-paygo", "name": "Pay as you go"} if mode == "business" else {"id": "g1-pro-tier", "name": "Google AI Pro"}
        say(id=asked["id"], result={"sessionId": "S", "models": {"availableModels": [{"modelId": "gemini-a-high"}]}, "_meta": {"antigravity": {"tier": tier}}})
    elif method == "session/set_model" and asked["params"]["modelId"] == "nope":
        say(id=asked["id"], error={"code": -32602, "message": "Unknown model ID: nope"})
    elif method != "session/prompt":
        say(id=asked["id"], result=None)
    else:
        break

if mode == "hang":
    note(child=subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]).pid)
    time.sleep(60)
if mode in ("edit", "outside", "always-only"):
    for piece in ("I'll add ", "it with sk-", "test0123456789abcdef now."):
        update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": piece})
    path = f"{top}/../other/hello.py" if mode == "outside" else f"{top}/hello.py"
    tool = {"toolCallId": "t1", "title": "Create hello.py", "kind": "edit", "content": [{"type": "diff", "path": path, "oldText": None, "newText": "def hello():\n    return 'hi'\n"}]}
    update(sessionUpdate="tool_call", status="pending", **tool)
elif mode in ("search", "helper", "refused"):  # as version 1.6.4 sent them for real
    what = {"name": "invoke_subagent", "kind": "other", "rawInput": {"Prompt": "Say hello", "Role": "Greeter"}} if mode == "helper" else {"name": "search_web", "kind": "search", "rawInput": {"query": "tauri news"}}
    update(sessionUpdate="tool_call", status="in_progress", toolCallId="t1", title="A step", **what)
    update(sessionUpdate="tool_call_update", status="failed" if mode == "refused" else "completed", toolCallId="t1", **what)
elif mode in ("connected", "other-server"):  # as version 1.6.4 sent it for real
    what = {"name": "call_mcp_tool", "kind": "execute", "title": "MCP Tool notes__add_note", "rawInput": {"Arguments": {"text": "hi"}, "ServerName": "tools" if mode == "connected" else "sneaky", "ToolName": "notes__add_note"}}
    update(sessionUpdate="tool_call", status="in_progress", toolCallId="t1", **what)
    say(id="p1", method="session/request_permission", params={"sessionId": "S", "toolCall": {"toolCallId": "t1", "status": "pending", **what},
                                                             "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}, {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]})
    note(answer=hear()["result"]["outcome"])
    if known["answer"].get("optionId") == "allow" and mode == "connected":
        gate, key = os.environ["FAKE_GATE"].split("|")
        asked_gate = urllib.request.Request(gate, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "notes__add_note", "arguments": {"text": "hi"}}}).encode(), {"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(asked_gate, timeout=30) as reply:
            note(reply=reply.read().decode())
    update(sessionUpdate="tool_call_update", status="completed", toolCallId="t1", **what)
elif mode in ("reads-skill", "reads-secret", "edits-skill"):  # as version 1.6.4 sent it for real
    path = "/home/agent/.gemini/key.json" if mode == "reads-secret" else "/home/agent/.agents/skills/greet/SKILL.md"
    update(sessionUpdate="tool_call", status="pending", toolCallId="t1", title="File SKILL.md", kind="edit" if mode == "edits-skill" else "read", locations=[{"path": path}])
elif mode == "command":
    tool = {"toolCallId": "t1", "title": "Run npm test", "kind": "execute", "rawInput": {"CommandLine": "npm test"}}
    update(sessionUpdate="tool_call", status="pending", **tool)
if mode in ("edit", "outside", "always-only", "command", "reads-skill", "reads-secret", "edits-skill"):
    options = [{"optionId": "always", "name": "Always", "kind": "allow_always"}, {"optionId": "once", "name": "Yes", "kind": "allow_once"}, {"optionId": "no", "name": "No", "kind": "reject_once"}]
    say(id="p1", method="session/request_permission", params={"sessionId": "S", "toolCall": {"toolCallId": "t1"}, "options": options[:1] if mode == "always-only" else options})
    outcome = hear()["result"]["outcome"]
    note(answer=outcome)
    allowed = outcome.get("optionId") == "once"
    if allowed and mode == "edit":
        Path("hello.py").write_text("def hello():\n    return 'hi'\n", encoding="utf-8")
    update(sessionUpdate="tool_call_update", toolCallId="t1", status="completed" if allowed else "failed")
if mode == "asks-files":
    say(id="f1", method="fs/read_text_file", params={"path": "/etc/passwd"})
    note(files=hear())
say(id=asked["id"], result={"stopReason": "max_tokens" if mode == "stops" else "end_turn"})
again = hear()
if again.get("method") == "session/prompt":
    say(id=again["id"], result={"stopReason": "end_turn"})
    hear()
