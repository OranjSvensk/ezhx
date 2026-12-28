"""Run an agent inside an ezbx box, away from this computer's files, keys and logs.

Each box has its own ezbx settings under the harness's folder, so the boxes in
your own ezbx.toml are never touched. A box is up only while a run needs it.
"""

import io
import json
import os
import subprocess
import tarfile
import tomllib
from contextlib import contextmanager
from pathlib import Path

from ..core.model import HarnessError
from ..core.store import default_home
from ..process import NO_WINDOW, child_env, find, stop_tree

BOXES = {"claude": "Claude Code with your plan", "codex": "Codex with your plan", "agy": "Antigravity with your plan",
         "local": "Claude Code with your local model"}
SIGN_IN = {"claude": ["auth", "login"], "codex": ["login", "--device-auth"], "agy": ["login", "--no-browser"]}  # these boxes use an account, and how to sign in
CONTRACT = 1
KEY_NAME = "EZHX_TOOLS_KEY"  # how ezbx is given the key to the gate for connected tools
TOOLS = "http://gateway:8001/mcp"  # where a box finds that gate. ezbx passes it on
MISSING = "Install ezbx, put it in the harness's bin folder, or set EZHX_EZBX to its full path."


def program():
    """How to start ezbx, as the first part of a command."""
    chosen, own = os.environ.get("EZHX_EZBX"), default_home() / "bin" / ("ezbx.exe" if os.name == "nt" else "ezbx")
    if chosen:
        path = chosen if Path(chosen).is_absolute() and Path(chosen).is_file() else None
    else:
        path = str(own) if own.is_file() else find("ezbx")
    if not path:
        raise HarnessError(f"ezbx wasn't found. {MISSING}")
    return [path]


class Box:
    def __init__(self, store, kind):
        if kind not in BOXES:
            raise HarnessError("Unknown box.")
        self.kind, self.name, self._store = kind, f"harness-{kind}", store  # a sign-in is kept under this name, so it can't change
        self.home = store.home / "ezbx" / kind  # settings and state, never mounted
        self.folder = store.home / "boxes" / kind  # the only folder the box can see
        self.waiting = store.home / "workspaces"  # where copies wait while another chat uses the box. On the same drive, so they can be moved
        self.env = {**child_env(), "EZBX_HOME": str(self.home)}

    @property
    def is_set_up(self):
        return (self.home / "ezbx.toml").is_file()

    # Talking to ezbx ----------------------------------------------------------
    def _ask(self, *args, seconds=120):
        """Run one ezbx command and return its data. Its messages are safe to show."""
        try:
            done = subprocess.run([*program(), *args, "--json"], env=self.env, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", stdin=subprocess.DEVNULL, timeout=seconds, creationflags=NO_WINDOW)
            found = json.loads(done.stdout.strip().splitlines()[-1])
        except subprocess.TimeoutExpired:
            raise HarnessError("ezbx took too long to answer.") from None
        except (OSError, ValueError, IndexError):
            raise HarnessError("ezbx didn't answer as expected. Check it with: ezbx doctor") from None
        if not found.get("ok"):
            error = found.get("error") or {}
            if error.get("code") == "image_mismatch":  # what goes into a box can change with an ezbx update
                raise HarnessError("This box has to be set up again, because ezbx was updated. Your sign-in is kept.")
            raise HarnessError(f"ezbx: {error.get('message') or 'something went wrong'}")
        return found

    def check_version(self):
        found = self._ask("version")
        needed = {"lifecycle-v1"} | ({"account-login"} if self.kind in SIGN_IN else set())
        lacking = needed - set(found.get("features") or [])
        if found.get("contractVersion") != CONTRACT or lacking:
            raise HarnessError(f"This ezbx ({found.get('version')}) can't run this box yet. It needs a version with: {', '.join(sorted(needed))}.")
        return found["version"]

    # Setting up -----------------------------------------------------------------
    def set_up(self, url=None, tools="none", said=None, began=lambda process: None):
        """Write the box's settings and build it. Building may download programs.

        "said" gets each line of the build. Without it, they go to the terminal."""
        self.check_version()
        if self.kind == "local" and not url:
            raise HarnessError("Add your model server's address, such as --url http://127.0.0.1:8080")
        with self.hold():
            self._stop()
            self.home.mkdir(parents=True, exist_ok=True)
            self.folder.mkdir(parents=True, exist_ok=True)
            settings, before = self.home / "ezbx.toml", self.home / "before.toml"
            if settings.is_file():
                settings.replace(before)  # only the settings. A sign-in is kept in the box's own storage
            using = (["--network", "allow", "--account", self.kind] if self.kind in SIGN_IN else ["--network", "off", "--url", url])
            try:
                self._ask("create", "--box", self.name, "--workspace", str(self.folder), "--harness", self.kind if self.kind in SIGN_IN else "claude", "--tools", tools, *using)
                self._build(said, began)
            except BaseException:
                settings.unlink(missing_ok=True)
                if before.is_file():
                    before.replace(settings)
                raise
            before.unlink(missing_ok=True)

    def _build(self, said, began):
        with subprocess.Popen([*program(), "build", "--box", self.name], env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if said else None,
                              stderr=subprocess.STDOUT if said else None, text=True, encoding="utf-8", errors="replace", start_new_session=bool(said), creationflags=NO_WINDOW) as process:
            began(process)
            try:
                for line in process.stdout or ():
                    said(line.rstrip())
            except BaseException:
                stop_tree(process)
                raise
        if process.returncode:
            raise HarnessError("The box couldn't be built.")

    def problems(self):
        """Start the box, have ezbx check it, and stop it again. Returns what needs attention."""
        with self.up():
            try:
                done = subprocess.run([*program(), "doctor", "--box", self.name, "--json"], env=self.env, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", stdin=subprocess.DEVNULL, timeout=300, creationflags=NO_WINDOW)
                checks = json.loads(done.stdout)["checks"]
                return [{name: str(each.get(name) or "") for name in ("status", "name", "detail", "fix")} for each in checks if each["status"] in ("warn", "fail")]
            except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
                raise HarnessError("ezbx couldn't check the box.") from None

    # Using it -------------------------------------------------------------------
    @contextmanager
    def hold(self):
        """Keep other harness windows away from this box. Lets go by itself if this program dies."""
        with self._store.lock(f"box-{self.kind}") as held:
            if not held:
                raise HarnessError("An agent is still working in that box. Wait for it, or stop it first.")
            yield

    def _route(self, gate):
        """Open the box's one way to the gate for connected tools, or close it. The key goes to ezbx's gateway, not the box."""
        try:
            before = tomllib.loads((self.home / "ezbx.toml").read_text(encoding="utf-8"))["box"][self.name].get("board")
        except (OSError, ValueError, KeyError, TypeError):
            before = None
        if gate:
            if "board-route" not in (self._ask("version").get("features") or []):
                raise HarnessError("This ezbx can't connect tools. It needs a version with: board-route.")
            self.env[KEY_NAME] = gate.key
            self._ask("box", "update", "--box", self.name, "--board-url", gate.url, "--board-key-env", KEY_NAME)
        elif before:
            self._ask("box", "update", "--box", self.name, "--clear-board")

    @contextmanager
    def up(self, gate=None):
        """The box, started fresh and stopped at the end whatever happens."""
        if not self.is_set_up:
            raise HarnessError(f"Set the box up first: ezhx box {self.kind}")
        self.check_version()
        with self.hold():
            self._stop()  # one left behind by a crash
            try:
                self._route(gate)
                self._ask("start", "--box", self.name)
                yield self
            finally:
                self.env.pop(KEY_NAME, None)
                self._stop()

    def ensure_stopped(self):
        """Nothing in the box can change a file after this."""
        with self.hold():
            self._stop()

    def _stop(self):
        if self.is_set_up and self.state() != "stopped":
            self._ask("stop", "--box", self.name)

    def stop(self):
        """End everything in the box, for the run that holds it."""
        self._stop()

    def state(self):
        return self._ask("status", "--box", self.name)["data"]["state"]

    def command(self, *command, cwd="/workspace", env=()):
        given = [part for pair in env for part in ("--env", pair)]
        return [*program(), "exec", "--box", self.name, "--cwd", cwd, *given, "--", *command]

    def lay_out(self, files):
        """Put this run's skills and rules in the box's home folder, and clear away the last run's.

        They go in through a pipe. Writing them to a shared folder from here could follow a link an agent left there."""
        script = 'cd /home/agent && rm -rf .agents .gemini/config/hooks.json && tar -xf - --no-same-owner'
        done = subprocess.run(self.command("sh", "-c", script), env=self.env, capture_output=True, input=bundle(files), creationflags=NO_WINDOW)
        if done.returncode:
            raise HarnessError("The box couldn't be given this run's skills and rules.")

    def prepare_git(self, where):
        """Give the agent a throwaway Git history to compare against. The real one stays on this computer."""
        script = ('rm -rf "$GIT_DIR" && git init -q && git add -A && '
                  'git -c user.name=start -c user.email=start@example.com commit -q --allow-empty -m "Where this run started"')
        done = subprocess.run(self.command("sh", "-c", script, cwd=where, env=git_env(where)), env=self.env, capture_output=True,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        if done.returncode:
            raise HarnessError("The box couldn't read the copy of the project.")


def bundle(files):
    """Pack files for a box, as {path: (data, can be run)}."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as packed:
        for name, (data, runs) in files.items():
            each = tarfile.TarInfo(name)
            each.size, each.mode = len(data), 0o755 if runs else 0o644
            packed.addfile(each, io.BytesIO(data))
    return out.getvalue()


def servers(store):
    """Model servers running on this computer, with the local box's own first. It only asks each one for its list of models.

    ezbx looks at the usual ports, so the address the box was set up with is added."""
    try:
        saved = tomllib.loads((Box(store, "local").home / "ezbx.toml").read_text(encoding="utf-8"))["engine"]["url"]
    except (OSError, ValueError, KeyError, TypeError):
        saved = None
    try:
        done = subprocess.run([*program(), "engine", "detect", "--json", *(["--url", str(saved)] if saved else [])], env=child_env(), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=30, creationflags=NO_WINDOW)
        found = json.loads(done.stdout).get("engines") or []
        return sorted(({"name": str(each["name"]), "url": str(each["url"])} for each in found), key=lambda each: each["url"] != saved)
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError):
        raise HarnessError("ezbx couldn't look for model servers.") from None


def git_env(where):
    return ["GIT_DIR=/home/agent/run.git", f"GIT_WORK_TREE={where}"]


def set_up_boxes(store):
    return [box for box in (Box(store, kind) for kind in BOXES) if box.is_set_up]
