"""A pretend ezbx. It notes each call, keeps a box's state in a file and runs the pretend Claude in the right folder."""
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

notes, claude_mode, args = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
home = Path(os.environ.get("EZBX_HOME", "none"))
known = json.loads(notes.read_text()) if notes.exists() else {"calls": [], "state": "stopped"}
known["calls"].append(args)


def answer(data=None, error=None, code="x", **extra):
    notes.write_text(json.dumps(known))
    print(json.dumps({"ok": not error, "data": data, "error": error and {"code": code, "message": error}, **extra}))
    raise SystemExit(bool(error))


def value(flag):
    return args[args.index(flag) + 1]


match args[0]:
    case "version":
        features = ["lifecycle-v1"]
        if claude_mode != "old-ezbx":
            features.append("account-login")
        if claude_mode != "no-route":
            features.append("board-route")
        if claude_mode != "no-ro-files":
            features.append("readonly-files")
        if claude_mode != "no-gateway-events":
            features.append("gateway-events-jsonl")
        answer(version="9.9.9", contractVersion=1, features=features)
    case "create":
        home.mkdir(parents=True, exist_ok=True)
        (home / "ezbx.toml").write_text(value("--workspace"))
        answer({})
    case "box":  # handles both board updates and box settings updates
        if "--clear-board" in args or "--board-url" in args:
            known["board"] = None if "--clear-board" in args else value("--board-url")
            settings = home / "ezbx.toml"
            known["workspace"] = known.get("workspace") or settings.read_text()
            settings.write_text(known["workspace"] if not known["board"] else f"{known['workspace']}")
            (home / "board").write_text(known["board"] or "")
        answer({})
    case "build":
        notes.write_text(json.dumps(known))
        print("built <b>one</b>", flush=True)
        if claude_mode == "slow-build":
            time.sleep(60)
        raise SystemExit(claude_mode == "no-build")
    case "engine":
        urls = ["http://127.0.0.1:8080", *([value("--url")] if "--url" in args else [])]
        print(json.dumps({"engines": [{"name": "llama.cpp", "url": url} for url in urls] if claude_mode != "no-model" else None}, indent=2))
    case "doctor":
        assert known["state"] == "running", "the doctor needs a running box"
        print(json.dumps({"checks": [{"group": "g", "name": "Docker", "status": "pass"}, {"group": "g", "name": "Memory", "status": "warn", "detail": "low", "fix": "Add more"}]}, indent=2))
        raise SystemExit(0)
    case "start":
        if claude_mode == "no-start" or known["state"] == "running":
            answer(error="Docker isn't running")
        if claude_mode == "updated-ezbx":
            answer(error="the image x isn't built yet", code="image_mismatch")
        known["state"] = "running"
        answer({})
    case "stop":
        known["state"] = "stopped"
        answer({})
    case "status":
        if claude_mode == "slow-box":
            time.sleep(1)
        data = {"state": known["state"], "networkMode": known.get("networkMode", "allow")}
        if known.get("board"):
            data["boardRoute"] = {"configured": True, "state": "active", "endpoint": "http://gateway:8001/mcp"}
        answer(data)
    case "net":
        words = [a for i, a in enumerate(args[1:], 1) if not a.startswith("-") and args[i - 1] not in ("--box", "--config")]
        if not words and "--json" in args:
            answer({"networkMode": known.get("networkMode", "allow"), "configNetworkMode": "allow",
                    "allow": known.get("allow", []), "proxy": {"allowed": 2, "blocked": 1, "failed": 0, "open": 0},
                    "recentlyBlocked": [{"host": "registry.npmjs.org", "count": 2, "reason": "not_allowed"}], "logAvailable": True})
        if "--json" in args:
            answer(error="--json is only supported when showing network status", code="invalid_args")
        if len(words) == 1 and words[0] in ("airgap", "off", "allow", "on"):
            known["networkMode"] = words[0]
            notes.write_text(json.dumps(known))
            raise SystemExit(0)
        if len(words) >= 2 and words[0] == "allow":
            known["allow"] = list(dict.fromkeys([*known.get("allow", []), *words[1:]]))
            notes.write_text(json.dumps(known))
            raise SystemExit(0)
        if len(words) >= 2 and words[0] == "remove":
            known["allow"] = [h for h in known.get("allow", []) if h not in words[1:]]
            notes.write_text(json.dumps(known))
            raise SystemExit(0)
        raise SystemExit(2)
    case "events":
        notes.write_text(json.dumps(known))
        if "--gateway" in args:
            for ev in (
                {"id": "e1", "ts": "2026-12-28T21:00:00Z", "event": "gateway.request", "box": value("--box"), "data": {"endpoint": "/v1/messages", "status": 200, "durationMs": 420, "tokensIn": 120, "tokensOut": 45}},
                {"id": "e1", "ts": "2026-12-28T21:00:00Z", "event": "gateway.request", "box": value("--box"), "data": {"endpoint": "/v1/messages", "status": 200, "durationMs": 420, "tokensIn": 120, "tokensOut": 45}},
                {"id": "e2", "ts": "2026-12-28T21:00:01Z", "event": "gateway.blocked_host", "box": value("--box"), "data": {"host": "evil.example", "status": 403, "reason": "not_allowed"}},
            ):
                print(json.dumps(ev), flush=True)
            if claude_mode == "stream-wait":
                time.sleep(10)
            raise SystemExit(0)
        raise SystemExit(2)
    case "exec":
        assert known["state"] == "running", "exec needs a running box"
        notes.write_text(json.dumps(known))
        command = args[args.index("--") + 1:]
        if command[0] == "sh":
            if "tar -xf" in command[-1]:  # what was put in the box's home folder
                with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read())) as packed:
                    known["laid"] = {each.name: [packed.extractfile(each).read().decode(), each.mode] for each in packed}
                notes.write_text(json.dumps(known))
            raise SystemExit(0)
        if command[0] == "script":  # a very small shell, in a program of its own as with docker
            if "FAKE_DOCKER" not in os.environ:
                raise SystemExit(subprocess.run([sys.executable, *sys.argv], env={**os.environ, "FAKE_DOCKER": "1"}).returncode)
            folder = Path((home / "ezbx.toml").read_text()) / Path(value("--cwd")).relative_to("/workspace")
            print("ready", flush=True)
            # Enter arrives as \r, which a real terminal turns into a new line.
            line = ""
            while key := os.read(0, 1).decode(errors="replace"):
                if key not in "\r\n":
                    line += key
                    continue
                if line.strip() == "exit":
                    break
                if line.startswith("make "):
                    (folder / line[5:].strip()).write_text("made here\n")
                print("did " + line.strip(), flush=True)
                line = ""
            raise SystemExit(0)
        where = value("--cwd")
        folder = Path((home / "ezbx.toml").read_text()) / Path(where).relative_to("/workspace")
        fake = [sys.executable, str(Path(__file__).with_name(f"fake_{command[0]}.py")), claude_mode, str(notes.with_name(f"{command[0]}.json")), *command[1:]]
        raise SystemExit(subprocess.run(fake, cwd=folder, env={**os.environ, "FAKE_BOX_PATH": where, "FAKE_GATE": f"{known.get('board') or ''}|{os.environ.get('EZHX_TOOLS_KEY', '')}"}).returncode)
