"""Run an agent inside an ezbx box, away from this computer's files, keys and logs.

Each box has its own ezbx settings under the harness's folder, so the boxes in
your own ezbx.toml are never touched. A box is up only while a run needs it.
"""

from collections import deque
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import threading
import tomllib

from ..core.model import HarnessError
from ..core.store import default_home, put
from ..process import NO_WINDOW, Process, child_env, find, stop_tree

BOXES = {"claude": "Claude Code with your plan", "codex": "Codex with your plan", "agy": "Antigravity with your plan",
         "local": "Claude Code with your local model"}
SIGN_IN = {"claude": ["auth", "login"], "codex": ["login", "--device-auth"], "agy": ["login", "--no-browser"]}  # these boxes use an account, and how to sign in
NETWORK_MODES = ("airgap", "off", "allow", "on")
CONTRACT = 1
HOST = re.compile(r"^[A-Za-z0-9*][A-Za-z0-9._*:-]{0,252}$")
KEY_NAME = "EZHX_TOOLS_KEY"  # how ezbx is given the key to the gate for connected tools
TOOLS = "http://gateway:8001/mcp"  # where a box finds that gate. ezbx passes it on
MISSING = "Install ezbx, put it in the harness's bin folder, or set EZHX_EZBX to its full path."


def _normalize_hosts(hosts):
    """Clean and lightly validate allowlist hostnames (ezbx enforces the full rule)."""
    out = []
    for raw in hosts:
        host = str(raw).strip().lower()
        if not host:
            continue
        if any(ch in host for ch in " \t/\\:"):
            raise HarnessError(f"Use a plain host name like registry.npmjs.org, not: {host}")
        if host not in out:
            out.append(host)
    return out


def _check_readonly(entries, store_home):
    """Validate approved read-only paths and block anything overlapping ezhx's own folder."""
    home = Path(store_home).resolve()
    resolved, has_file = [], False
    for raw in entries:
        text = str(raw).strip()
        if not text:
            continue
        path = Path(text)
        if not path.is_absolute():
            raise HarnessError(f"Use a full path for read-only access, not: {text}")
        if path.is_symlink():
            raise HarnessError(f"Use the real file or folder instead of a link: {text}")
        full = path.resolve()
        if not full.exists():
            raise HarnessError(f"That read-only path doesn't exist: {text}")
        if full == home or home in full.parents or full in home.parents:
            raise HarnessError("A box can't read ezhx's own folder, logs, or other agents' boxes.")
        if not full.is_dir():
            has_file = True
        name = str(full)
        if name not in resolved:
            resolved.append(name)
    return resolved, has_file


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
        label = self.home / "label.txt"
        self.label = label.read_text(encoding="utf-8").strip() if label.is_file() else ""
        if self.is_set_up:
            # A Docker home volume belongs to the original ID even after changing its label.
            try:
                saved = tomllib.loads((self.home / "ezbx.toml").read_text(encoding="utf-8"))["box"]
                if len(saved) == 1 and re.fullmatch(self.name + r"-[a-z0-9][a-z0-9-]*", next(iter(saved))):
                    self.name = next(iter(saved))
            except (OSError, ValueError, KeyError, TypeError):
                pass
        elif self.label:
            self.name += "-" + self.slug(self.label)
        self.folder = store.home / "boxes" / kind  # the only folder the box can see
        self.waiting = store.home / "workspaces"  # where copies wait while another chat uses the box. On the same drive, so they can be moved
        self.env = {**child_env(), "EZBX_HOME": str(self.home)}

    @staticmethod
    def slug(label):
        name = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
        if not name or len(name) > 16:
            raise HarnessError("Use 1 to 16 letters or numbers, separated by spaces or dashes.")
        return name

    def set_label(self, label):
        label = label.strip()
        if label:
            self.slug(label)
            if not re.fullmatch(r"[a-zA-Z0-9 -]{1,16}", label):
                raise HarnessError("Use up to 16 letters, digits, spaces or dashes.")
        self.home.mkdir(parents=True, exist_ok=True)
        put(self.home / "label.txt", label)
        return {"message": "Name saved. Existing Docker IDs stay linked to their sign-in."}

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

    def check_version(self, extra=()):
        found = self._ask("version")
        needed = {"lifecycle-v1"} | ({"account-login"} if self.kind in SIGN_IN else set()) | set(extra)
        lacking = needed - set(found.get("features") or [])
        if found.get("contractVersion") != CONTRACT or lacking:
            raise HarnessError(f"This ezbx ({found.get('version')}) can't run this box yet. It needs a version with: {', '.join(sorted(needed))}.")
        return found["version"]

    def settings(self):
        """Read this box's saved network, allowlist, read-only paths and tools from ezbx.toml."""
        default_net = "allow" if self.kind in SIGN_IN else "off"
        if not self.is_set_up:
            return {"network": default_net, "allow": [], "readonly": [], "tools": []}
        try:
            data = tomllib.loads((self.home / "ezbx.toml").read_text(encoding="utf-8"))["box"][self.name]
        except (OSError, ValueError, KeyError, TypeError):
            return {"network": default_net, "allow": [], "readonly": [], "tools": []}
        ro = [str(item["path"]) for item in (data.get("readonly") or []) if isinstance(item, dict) and item.get("path")]
        return {
            "network": str(data.get("network") or default_net),
            "allow": [str(h) for h in (data.get("allow") or [])],
            "readonly": ro,
            "tools": [str(t) for t in (data.get("tools") or [])],
        }

    # Setting up -----------------------------------------------------------------
    def set_up(self, url=None, tools=None, said=None, began=lambda process: None, allow=None, readonly=None, network=None, locked=False):
        """Write the box's settings and build it. Building may download programs.

        "said" gets each line of the build. Without it, they go to the terminal."""
        from contextlib import nullcontext
        saved = self.settings() if self.is_set_up else None
        chosen_net = network if network is not None else (saved["network"] if saved else ("allow" if self.kind in SIGN_IN else "off"))
        if chosen_net not in NETWORK_MODES:
            raise HarnessError(f"Unknown network mode. Use one of: {', '.join(NETWORK_MODES)}")
        if allow is None:
            allow = saved["allow"] if saved and chosen_net == "allow" else ()
        hosts = _normalize_hosts(allow)
        if hosts and chosen_net != "allow":
            raise HarnessError("Extra allowed hosts only apply when network is set to allow.")
        if readonly is None:
            readonly = saved["readonly"] if saved else ()
        ro_paths, has_file = _check_readonly(readonly, self._store.home)
        self.check_version(("readonly-files",) if has_file else ())
        if tools is None:
            tools = (",".join(saved["tools"]) if saved and saved["tools"] else "none")
        if self.kind == "local" and not url:
            raise HarnessError("Add your model server's address, such as --url http://127.0.0.1:8080")
        with (nullcontext() if locked else self.hold()):
            self._stop()
            self.home.mkdir(parents=True, exist_ok=True)
            self.folder.mkdir(parents=True, exist_ok=True)
            settings, before = self.home / "ezbx.toml", self.home / "before.toml"
            if settings.is_file():
                settings.replace(before)  # only the settings. A sign-in is kept in the box's own storage
            using = (["--network", chosen_net, "--account", self.kind] if self.kind in SIGN_IN else ["--network", chosen_net, "--url", url])
            extra = [part for h in hosts for part in ("--allow", h)] + [part for p in ro_paths for part in ("--readonly", p)]
            try:
                self._ask("create", "--box", self.name, "--workspace", str(self.folder), "--harness", self.kind if self.kind in SIGN_IN else "claude", "--tools", tools, *using, *extra)
                self._build(said, began)
            except BaseException:
                settings.unlink(missing_ok=True)
                if before.is_file():
                    before.replace(settings)
                raise
            before.unlink(missing_ok=True)
            from ..maintenance import catalog
            try:
                row = catalog(self._store)[0]["claude" if self.kind == "local" else self.kind]
                put(self.home / "build.json", json.dumps({"version": row["pinned"]}))
            except (OSError, HarnessError):
                pass  # Older runtimes can still build boxes.

    def configure(self, allow=None, add_allow=(), remove_allow=(), readonly=None, tools=None, network=None):
        """Update this box's folders, network allowlist, mode or tools without losing its sign-in."""
        if not self.is_set_up:
            raise HarnessError(f"Set the box up first: ezhx box {self.kind}")
        if allow is not None and (add_allow or remove_allow):
            raise HarnessError("Pass either a full allow list or hosts to add/remove, not both.")
        args = ["box", "update", "--box", self.name]
        if network is not None:
            if network not in NETWORK_MODES:
                raise HarnessError(f"Unknown network mode. Use one of: {', '.join(NETWORK_MODES)}")
            args += ["--network", network]
        if allow is not None:
            hosts = _normalize_hosts(allow)
            args += [part for h in hosts for part in ("--allow", h)] if hosts else ["--clear-allow"]
        else:
            for h in _normalize_hosts(add_allow):
                args += ["--add-allow", h]
            for h in _normalize_hosts(remove_allow):
                args += ["--remove-allow", h]
        extra_features = ()
        if readonly is not None:
            ro_paths, has_file = _check_readonly(readonly, self._store.home)
            if has_file:
                extra_features = ("readonly-files",)
            args += [part for p in ro_paths for part in ("--readonly", p)] if ro_paths else ["--clear-readonly"]
        if tools is not None:
            cleaned = [str(t).strip() for t in ([tools] if isinstance(tools, str) else tools) if str(t).strip()]
            args += ["--tools", ",".join(cleaned) if cleaned else "none"]
        self.check_version(extra_features)
        with self.hold():
            self._stop()
            self._ask(*args)
        return self.settings()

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
        """Check a running box in place. Only stop a box started for this check."""
        with self.up(diagnostic=True):
            try:
                done = subprocess.run([*program(), "doctor", "--box", self.name, "--json"], env=self.env, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", stdin=subprocess.DEVNULL, timeout=300, creationflags=NO_WINDOW)
                checks = json.loads(done.stdout)["checks"]
                if not isinstance(checks, list) or not checks or any(
                    not isinstance(row, dict) or row.get("status") not in ("pass", "warn", "fail", "skip")
                    for row in checks
                ):
                    raise HarnessError("ezbx returned an incomplete diagnostic report.")
                if not any(row["status"] != "skip" for row in checks):
                    raise HarnessError("ezbx skipped every diagnostic check.")
                if done.returncode and not any(row["status"] == "fail" for row in checks):
                    raise HarnessError("ezbx diagnostics did not finish successfully.")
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
    def up(self, gate=None, *, diagnostic=False):
        """The box, started fresh and stopped at the end whatever happens."""
        if not self.is_set_up:
            raise HarnessError(f"Set the box up first: ezhx box {self.kind}")
        self.check_version()
        with self.hold():
            if diagnostic:
                state = self.state()
                if state == "running":
                    yield self
                    return
                if state != "stopped":
                    raise HarnessError(f"Cannot verify box in state {state}.")
            else:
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

    def status(self):
        return self._ask("status", "--box", self.name)["data"]

    def state(self):
        return self.status()["state"]

    def net_status(self):
        """Return live network status, allowed hosts, recently blocked hosts, and gateway-events capability."""
        if not self.is_set_up:
            raise HarnessError(f"Set the box up first: ezhx box {self.kind}")
        features = set(self._ask("version").get("features") or [])
        info = self.status()
        state = str(info.get("state") or "unknown")
        cfg = self.settings()
        base = {
            "box": self.kind,
            "state": state,
            "running": state == "running",
            "networkMode": str(info.get("networkMode") or cfg["network"]),
            "configNetworkMode": cfg["network"],
            "boardRoute": info.get("boardRoute"),
            "allow": list(cfg["allow"]),
            "proxy": None,
            "recentlyBlocked": [],
            "logAvailable": False,
            "gatewayEvents": "gateway-events-jsonl" in features,
        }
        if state == "running":
            try:
                found = self._ask("net", "--box", self.name)["data"] or {}
                base.update({
                    "networkMode": str(found.get("networkMode") or base["networkMode"]),
                    "configNetworkMode": str(found.get("configNetworkMode") or cfg["network"]),
                    "allow": [str(h) for h in (found.get("allow") or [])],
                    "proxy": found.get("proxy"),
                    "recentlyBlocked": list(found.get("recentlyBlocked") or []),
                    "logAvailable": bool(found.get("logAvailable")),
                })
            except HarnessError:
                pass
        return base

    def _net_cmd(self, *args):
        """Run an ezbx net mutation command (ezbx net rejects --json with positional arguments)."""
        if not self.is_set_up:
            raise HarnessError(f"Set the box up first: ezhx box {self.kind}")
        try:
            done = subprocess.run([*program(), "net", "--box", self.name, *args], env=self.env, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            raise HarnessError("ezbx took too long to update the network.") from None
        except OSError:
            raise HarnessError("ezbx didn't answer as expected. Check it with: ezbx doctor") from None
        if done.returncode:
            detail = (done.stderr or done.stdout or "couldn't update network rules").strip()
            raise HarnessError(f"ezbx: {detail[:300]}")

    def net_mode(self, mode):
        mode = str(mode or "").strip()
        if mode not in NETWORK_MODES:
            raise HarnessError("Choose airgap, off, allow, or on.")
        self._net_cmd(mode)
        return self.net_status()

    def net_allow(self, host):
        host = str(host or "").strip()
        if not HOST.fullmatch(host):
            raise HarnessError("Enter a valid hostname (for example, registry.npmjs.org).")
        self._net_cmd("allow", host)
        return self.net_status()

    def net_remove(self, host):
        host = str(host or "").strip()
        if not HOST.fullmatch(host):
            raise HarnessError("Enter a valid hostname.")
        self._net_cmd("remove", host)
        return self.net_status()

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


class GatewayWatch:
    """Follow one box's `ezbx events --jsonl --gateway` stream until closed."""

    def __init__(self, box: Box, on_event, on_ended, since=None):
        self.box = box
        self._on_event, self._on_ended = on_event, on_ended
        self._closed, self._process, self._thread = False, None, None
        self._seen, self._seen_order = set(), deque(maxlen=512)
        self._since = str(since).strip() if since else None

    def start(self):
        if not self.box.is_set_up:
            raise HarnessError(f"Set the box up first: ezhx box {self.box.kind}")
        features = set(self.box._ask("version").get("features") or [])
        if "gateway-events-jsonl" not in features:
            raise HarnessError("This ezbx version doesn't support live gateway events (needs gateway-events-jsonl).")
        cmd = [*program(), "events", "--jsonl", "--gateway", "--box", self.box.name]
        if self._since:
            cmd += ["--since", self._since]
        self._process = Process(cmd, self.box.home, self.box.env)
        self._process.close_input()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self):
        problem = ""
        try:
            for line in self._process.lines():
                if self._closed:
                    break
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                event_id = record.get("id")
                if event_id:
                    if event_id in self._seen:
                        continue
                    if len(self._seen_order) == self._seen_order.maxlen:
                        self._seen.discard(self._seen_order[0])
                    self._seen.add(event_id)
                    self._seen_order.append(event_id)
                self._on_event(record)
            code = self._process._process.wait(timeout=2)
            if not self._closed and code:
                problem = self._process.last_error()[:300] or "The gateway event stream ended."
        except Exception:
            if not self._closed:
                problem = "The gateway event stream stopped."
        finally:
            if self._process:
                try:
                    self._process.stop()
                except HarnessError:
                    pass
            if not self._closed:
                self._on_ended(problem)

    def close(self):
        self._closed = True
        if self._process:
            try:
                self._process.stop()
            except HarnessError:
                pass
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2)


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
        result = []
        for each in found:
            url = str(each["url"])
            models = [{"id": item["id"], "loaded": item.get("loaded")} for item in each.get("models") or []
                      if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()]
            result.append({"name": str(each["name"]), "url": url, "models": models,
                           "configured": url.rstrip("/") == saved.rstrip("/") if saved else None})
        return sorted(result, key=lambda each: not each["configured"])
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError):
        raise HarnessError("ezbx couldn't look for model servers.") from None


def git_env(where):
    return ["GIT_DIR=/home/agent/run.git", f"GIT_WORK_TREE={where}"]


def set_up_boxes(store):
    return [box for box in (Box(store, kind) for kind in BOXES) if box.is_set_up]
