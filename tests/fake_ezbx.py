"""A pretend ezbx. It notes each call, keeps a box's state in a file and runs the pretend Claude in the right folder."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
import tomllib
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


def values(flag):
    return [args[i + 1] for i, part in enumerate(args) if part == flag and i + 1 < len(args)]


def read_cfg(box_name):
    path = home / "ezbx.toml"
    if not path.is_file():
        return {}, None
    raw = path.read_text(encoding="utf-8")
    try:
        parsed = tomllib.loads(raw)
        return dict((parsed.get("box") or {}).get(box_name) or {}), (parsed.get("engine") or {}).get("url")
    except ValueError:
        return {"workspace": raw.strip()}, None


def write_cfg(box_name, cfg, engine_url=None):
    lines = []
    if engine_url:
        lines += ["[engine]", f"url = {json.dumps(engine_url)}"]
    lines += [f"[box.{box_name}]"]
    if cfg.get("workspace"):
        lines.append(f"workspace = {json.dumps(cfg['workspace'])}")
    if cfg.get("network"):
        lines.append(f"network = {json.dumps(cfg['network'])}")
    lines.append(f"allow = {json.dumps(list(cfg.get('allow') or []))}")
    tools = list(cfg.get("tools") or [])
    lines.append(f"tools = {json.dumps(tools)}")
    ro = [item["path"] if isinstance(item, dict) else str(item) for item in (cfg.get("readonly") or [])]
    if ro:
        lines.append("readonly = [" + ", ".join(f"{{ path = {json.dumps(p)} }}" for p in ro) + "]")
    else:
        lines.append("readonly = []")
    if cfg.get("board"):
        board = cfg["board"] if isinstance(cfg["board"], dict) else {"url": str(cfg["board"])}
        lines += [f"[box.{box_name}.board]", f"url = {json.dumps(board.get('url', ''))}"]
    home.mkdir(parents=True, exist_ok=True)
    (home / "ezbx.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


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
        if claude_mode != "old-ezbx":
            features.extend(["box-inspect", "cleanup-plan"])
        answer(version="9.9.9", contractVersion=1, features=features)
    case "create":
        box_name = value("--box")
        tools_arg = value("--tools") if "--tools" in args else "none"
        tools_list = [] if tools_arg == "none" else [t.strip() for t in tools_arg.split(",") if t.strip()]
        cfg = {
            "workspace": value("--workspace"),
            "network": value("--network") if "--network" in args else "allow",
            "allow": values("--allow"),
            "readonly": [{"path": p} for p in values("--readonly")],
            "tools": tools_list,
        }
        write_cfg(box_name, cfg, value("--url") if "--url" in args else None)
        answer({})
    case "box":  # handles both board updates and box settings updates
        box_name = value("--box")
        cfg, engine_url = read_cfg(box_name)
        if "--clear-board" in args or "--board-url" in args:
            known["board"] = None if "--clear-board" in args else value("--board-url")
            cfg["board"] = {"url": known["board"]} if known["board"] else None
            (home / "board").write_text(known["board"] or "")
        if "--network" in args:
            cfg["network"] = value("--network")
            known["networkMode"] = cfg["network"]
        if "--clear-allow" in args:
            cfg["allow"] = []
        elif "--allow" in args:
            cfg["allow"] = values("--allow")
        else:
            allow = list(cfg.get("allow") or [])
            for host in values("--add-allow"):
                if host not in allow:
                    allow.append(host)
            for host in values("--remove-allow"):
                allow = [h for h in allow if h != host]
            cfg["allow"] = allow
        if "--clear-readonly" in args:
            cfg["readonly"] = []
        elif "--readonly" in args:
            cfg["readonly"] = [{"path": p} for p in values("--readonly")]
        if "--tools" in args:
            t_arg = value("--tools")
            cfg["tools"] = [] if t_arg == "none" else [t.strip() for t in t_arg.split(",") if t.strip()]
        known["allow"] = list(cfg.get("allow") or [])
        write_cfg(box_name, cfg, engine_url)
        answer({})
    case "harness":
        if len(args) >= 2 and args[1] == "updates":
            if "--offline" in args:
                rows = [{"id": k, "package": k, "pinned": v, "status": "bundled"} for k, v in
                        (("claude", "2.1.330"), ("codex", "0.171.0"), ("agy", "1.6.4"))]
            else:
                rows = [{"id": "claude", "package": "@anthropic-ai/claude-code", "pinned": "2.1.330", "latest": "2.1.335", "status": "update_available"},
                        {"id": "codex", "package": "@openai/codex", "pinned": "0.171.0", "latest": "0.171.0", "status": "up_to_date"},
                        {"id": "agy", "package": "antigravity-cli", "pinned": "1.6.4", "latest": "1.6.4", "status": "up_to_date"}]
            notes.write_text(json.dumps(known))
            print(json.dumps(rows))
            raise SystemExit(0)
        if len(args) >= 2 and args[1] == "update":
            box_name = value("--box")
            answer(prepared=True, rebuild="--rebuild" in args, harnesses=[box_name], pins={"claude": "2.1.330", "codex": "0.171.0", "agy": "1.6.4"}, restartRequired=known["state"] == "running")
        raise SystemExit(2)
    case "destroy":
        box_name = value("--box")
        flags = [a for a in args if a in ("--containers-only", "--home-only", "--builds-only",
                                           "--remove-config", "--keep-images")]
        scope = "-".join(a[2:] for a in flags) or "full"
        resources = {
            "containers-only": ["container", "network"],
            "home-only": ["volume"],
            "builds-only": ["image"],
            "remove-config-keep-images": ["container", "network", "volume", "file"],
            "remove-config": ["container", "network", "volume", "file", "image"],
        }.get(scope, ["volume"])
        items = known.get("destroy_items", [f"{kind:9} ezbx-{box_name}" for kind in resources])
        plan_id = hashlib.sha256(json.dumps([box_name, scope, items]).encode()).hexdigest()
        before = {"itemCount": len(items), "stateBytes": 1024 if "file" in resources else 0}
        if "--plan" in args:
            answer(data=dict(items=items, planId=plan_id, scope=scope, busy=known.get("busy") or [],
                             kept=[], before=before))
        if "--yes" in args:
            if "--plan-id" in args and value("--plan-id") != plan_id:
                answer(error="cleanup changed; preview again")
            known["destroy_items"] = []
            answer(data=dict(removed=items, kept=[], scope=scope, failed=0, before=before,
                             after={"stateBytes": 0 if "file" in resources else 1024}))
        raise SystemExit(2)
    case "build":
        notes.write_text(json.dumps(known))
        print("built <b>one</b>", flush=True)
        if claude_mode == "slow-build":
            time.sleep(60)
        raise SystemExit(claude_mode == "no-build")
    case "engine":
        urls = ["http://127.0.0.1:8080", *([value("--url")] if "--url" in args else [])]
        print(json.dumps({"engines": [{"name": "llama.cpp", "url": url, "models": [{"id": "demo-7b", "loaded": True}]} for url in urls] if claude_mode != "no-model" else None}, indent=2))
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
        box_name = value("--box")
        cfg, engine_url = read_cfg(box_name)
        words = [a for i, a in enumerate(args[1:], 1) if not a.startswith("-") and args[i - 1] not in ("--box", "--config")]
        if not words and "--json" in args:
            answer({"networkMode": known.get("networkMode", cfg.get("network", "allow")), "configNetworkMode": cfg.get("network", "allow"),
                    "allow": known.get("allow", list(cfg.get("allow") or [])), "proxy": {"allowed": 2, "blocked": 1, "failed": 0, "open": 0},
                    "recentlyBlocked": [{"host": "registry.npmjs.org", "count": 2, "reason": "not_allowed"}], "logAvailable": True})
        if "--json" in args:
            answer(error="--json is only supported when showing network status", code="invalid_args")
        if len(words) == 1 and words[0] in ("airgap", "off", "allow", "on"):
            known["networkMode"] = words[0]
            notes.write_text(json.dumps(known))
            raise SystemExit(0)
        if len(words) >= 2 and words[0] == "allow":
            allow = list(dict.fromkeys([*(cfg.get("allow") or []), *known.get("allow", []), *words[1:]]))
            known["allow"] = cfg["allow"] = allow
            write_cfg(box_name, cfg, engine_url)
            notes.write_text(json.dumps(known))
            raise SystemExit(0)
        if len(words) >= 2 and words[0] == "remove":
            allow = [h for h in list(dict.fromkeys([*(cfg.get("allow") or []), *known.get("allow", [])])) if h not in words[1:]]
            known["allow"] = cfg["allow"] = allow
            write_cfg(box_name, cfg, engine_url)
            notes.write_text(json.dumps(known))
            raise SystemExit(0)
        raise SystemExit(2)
    case "events":
        notes.write_text(json.dumps(known))
        if "--gateway" in args:
            if claude_mode == "loud-stderr":
                sys.stderr.write("warn\n" * 20000)
                sys.stderr.flush()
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
        box_name = value("--box")
        cfg, _ = read_cfg(box_name)
        workspace = Path(cfg["workspace"])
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
            folder = workspace / Path(value("--cwd")).relative_to("/workspace")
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
        folder = workspace / Path(where).relative_to("/workspace")
        fake = [sys.executable, str(Path(__file__).with_name(f"fake_{command[0]}.py")), claude_mode, str(notes.with_name(f"{command[0]}.json")), *command[1:]]
        raise SystemExit(subprocess.run(fake, cwd=folder, env={**os.environ, "FAKE_BOX_PATH": where, "FAKE_GATE": f"{known.get('board') or ''}|{os.environ.get('EZHX_TOOLS_KEY', '')}"}).returncode)
