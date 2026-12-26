"""A pretend ezbx. It notes each call, keeps a box's state in a file and runs the pretend Claude in the right folder."""
import json
import os
import subprocess
import sys
from pathlib import Path

notes, claude_mode, args = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
home = Path(os.environ["EZBX_HOME"])
known = json.loads(notes.read_text()) if notes.exists() else {"calls": [], "state": "stopped"}
known["calls"].append(args)


def answer(data=None, error=None, **extra):
    notes.write_text(json.dumps(known))
    print(json.dumps({"ok": not error, "data": data, "error": error and {"code": "x", "message": error}, **extra}))
    raise SystemExit(bool(error))


def value(flag):
    return args[args.index(flag) + 1]


match args[0]:
    case "version":
        answer(version="9.9.9", contractVersion=1, features=["lifecycle-v1"] + ([] if claude_mode == "old-ezbx" else ["account-login"]))
    case "create":
        home.mkdir(parents=True, exist_ok=True)
        (home / "ezbx.toml").write_text(value("--workspace"))
        answer({})
    case "build":
        notes.write_text(json.dumps(known))
        raise SystemExit(claude_mode == "no-build")
    case "start":
        if claude_mode == "no-start" or known["state"] == "running":
            answer(error="Docker isn't running")
        known["state"] = "running"
        answer({})
    case "stop":
        known["state"] = "stopped"
        answer({})
    case "status":
        answer({"state": known["state"]})
    case "exec":
        assert known["state"] == "running", "exec needs a running box"
        notes.write_text(json.dumps(known))
        command = args[args.index("--") + 1:]
        if command[0] == "sh":
            raise SystemExit(0)
        if command[0] == "script":  # a very small shell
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
        raise SystemExit(subprocess.run(fake, cwd=folder, env={**os.environ, "FAKE_BOX_PATH": where}).returncode)
