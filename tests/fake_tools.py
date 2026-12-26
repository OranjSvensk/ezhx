"""A pretend tool server that speaks MCP over its input and output. It never contacts anything."""
import json
import os
import sys
from pathlib import Path

notes = Path(sys.argv[1])
known = {"env": {name: os.environ[name] for name in os.environ if "KEY" in name or "TOKEN" in name}, "calls": []}


def note():
    notes.write_text(json.dumps(known), encoding="utf-8")


note()
for line in sys.stdin:
    asked = json.loads(line)
    method = asked.get("method")
    if "id" not in asked or not method:
        continue
    if method == "initialize":
        print("not a message", flush=True)
        result = {"protocolVersion": asked["params"]["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}}
    elif method == "tools/list" and not asked["params"].get("cursor"):
        print(json.dumps({"jsonrpc": "2.0", "id": 99, "method": "sampling/createMessage", "params": {}}), flush=True)
        result = {"tools": [{"name": "add_note", "description": "Adds a note", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}], "nextCursor": "2"}
    elif method == "tools/list":
        result = {"tools": [{"name": "crash"}, {"name": "bad name!"}, {"name": 5}]}
    elif asked["params"]["name"] == "crash":
        raise SystemExit(1)
    else:
        known["calls"].append(asked["params"])
        note()
        result = {"content": [{"type": "text", "text": "Added."}]}
    print(json.dumps({"jsonrpc": "2.0", "id": asked["id"], "result": result}), flush=True)
