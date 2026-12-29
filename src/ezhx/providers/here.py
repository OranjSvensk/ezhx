"""Agents on this computer, as in their own desktop apps. Only when you choose it.

There is no wall around these. They work in a copy of the project and ask before edits and commands,
but a command you allow can reach anything you can. Claude Code and Codex don't ask before commands
they consider harmless, and those can read files anywhere. The box is the safer place.
"""

import json
import os
import shutil
import stat
from contextlib import nullcontext
from pathlib import Path

from ..core.model import HarnessError, RunSpec
from ..process import Process, child_env, find
from ..runtime.ezbx import KEY_NAME
from ..workspace import git
from .agy import NAME as AGY
from .agy import Agy, AgySession
from .claude import QUIET, Claude, ClaudeSession, effort_of, plan_of, talk, tools_for
from .codex import NAME as CODEX
from .codex import Codex, CodexSession, Talk, switches
from .common import check_model

SKILLS_CARD = ".claude-plugin/plugin.json"
# What your own Codex app may add. These could act without the harness asking you, so they stay off here.
EXTRAS = [f"features.{name}=false" for name in ("plugins", "remote_plugin", "apps", "hooks", "computer_use", "browser_use", "browser_use_external", "in_app_browser")]
EXTRAS += ["notify=[]", "sandbox_workspace_write.network_access=false"]


def beside(workspace):
    """A run's own folder next to its copy, for what it is given and its throwaway Git history."""
    return workspace.with_name(f"{workspace.name}.extra")


def given(workspace):
    return beside(workspace) / ".agents"


def sweep(folder):
    def again(remove, path, _):
        os.chmod(path, stat.S_IWRITE)  # Git's files are read-only, which stops Windows deleting them
        remove(path)
    try:
        shutil.rmtree(folder, onexc=again)
    except OSError:
        pass


def lay_out(spec, more=None):
    """Put the run's files in place. Returns settings for the agent: a throwaway Git history,
    so the real one is left alone, and no leftover Python files among the changes you review."""
    extra, history = beside(spec.workspace), beside(spec.workspace) / "run.git"
    sweep(extra)
    for name, (data, runs) in {**spec.skills, **(more or {})}.items():
        path = extra / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if runs and os.name != "nt":
            path.chmod(0o755)
    extra.mkdir(exist_ok=True)
    git("init", "-q", "--bare", history)
    run = (f"--git-dir={history}", f"--work-tree={spec.workspace}", "-c", "user.name=start", "-c", "user.email=start@example.com", "-c", "core.bare=false")
    git(*run, "add", "-A")
    git(*run, "commit", "-q", "--allow-empty", "-m", "Where this run started")
    git(f"--git-dir={history}", "config", "core.bare", "false")
    return {"GIT_DIR": str(history), "GIT_WORK_TREE": str(spec.workspace), "PYTHONDONTWRITEBYTECODE": "1"}


class Here:
    """What the three share: the gate for connected tools, which they reach directly."""
    here = True
    gate = None

    def ready(self, gate=None):
        self.gate = gate
        return nullcontext()

    def _key(self):
        return {KEY_NAME: self.gate.key} if self.gate else {}


class HereClaude(Here, Claude):
    def open(self, spec: RunSpec):
        check_model(spec)
        tools = tools_for(spec, *(["Bash"] if spec.mode == "write" else []))
        env = {**child_env(), **QUIET, **lay_out(spec, {f".agents/{SKILLS_CARD}": (b'{"name": "yours"}', False)}), **self._key()}
        folder = given(spec.workspace)
        server = {"type": "http", "url": self.gate.url, "headers": {"Authorization": f"Bearer ${{{KEY_NAME}}}"}} if self.gate else None
        command = self._command(*talk(tools, spec.conversation, keep=True, skills=str(folder) if "skills" in spec.abilities else None),
                                *(["--mcp-config", json.dumps({"mcpServers": {"tools": server}})] if server else []),
                                *(["--add-dir", str(folder / "history")] if (folder / "history").exists() else []),
                                *(["--model", spec.model] if spec.model else []), *effort_of(spec))
        return HereClaudeSession(Process(command, spec.workspace, env), spec, set(tools), plan_of)


class HereCodex(Here, Codex):
    def _begin(self, spec, env, more=()):
        program = self._program or [find("codex")]
        if not program[0]:
            raise HarnessError(f"{CODEX} isn't installed on this computer.")
        light = ['windows.sandbox="unelevated"'] if spec.light else []  # runs commands as you, with limits, not as a Windows account of its own
        settings = [part for each in (*EXTRAS, *light, self._untrusted(spec.workspace), *more) for part in ("-c", each)]
        return Process([*program, *settings, *switches(spec.abilities - {"tools"}), "app-server"], spec.workspace, env)

    @staticmethod
    def _toml_key(name):
        return name if name and all(ch.isalnum() or ch in "_-" for ch in name) else json.dumps(name)

    def open(self, spec: RunSpec):
        check_model(spec)
        base_env = {**child_env(), **lay_out(spec)}
        off = [f"mcp_servers.{self._toml_key(name)}.enabled=false" for name in self._own_tools(spec, base_env)]
        env = {**base_env, **self._key()}
        if self.gate:
            off += [f'mcp_servers.tools.url="{self.gate.url}"', f'mcp_servers.tools.bearer_token_env_var="{KEY_NAME}"', "mcp_servers.tools.enabled=true",
                    "mcp_servers.tools.tool_timeout_sec=86400", 'mcp_servers.tools.default_tools_approval_mode="approve"']
        return HereCodexSession(self._begin(spec, env, off), spec)

    @staticmethod
    def _untrusted(copy):
        """Codex saves a project as trusted in your own settings when it may write there, and then follows the project's settings too. Saying no for this run stops both."""
        project = Path(git("-C", copy, "rev-parse", "--path-format=absolute", "--git-common-dir")).parent
        places = dict.fromkeys(text for each in (copy, project) for text in (str(each), str(each).lower()))
        return "projects={" + ", ".join(f'{json.dumps(each)}={{trust_level="untrusted"}}' for each in places) + "}"

    def _own_tools(self, spec, env):
        """The tools set up in your own Codex. No model is asked anything."""
        process = self._begin(spec, env)
        try:
            asking = Talk(process)
            asking.hello()
            return list((asking.ask("config/read", {"cwd": str(spec.workspace), "includeLayers": False}).get("config") or {}).get("mcp_servers") or {})
        finally:
            process.stop()


class HereAgy(Here, Agy):
    def open(self, spec: RunSpec):
        check_model(spec)
        env = {**child_env(), **lay_out(spec)}
        server = {"type": "http", "name": "tools", "url": self.gate.url, "headers": [{"name": "Authorization", "value": f"Bearer {self.gate.key}"}]} if self.gate else None
        return HereAgySession(Process(self._command("acp"), spec.workspace, env), spec, server)

    @staticmethod
    def told(abilities):
        """It has no switch for these that leaves your own settings alone, so it is told, and stopped if it does it anyway."""
        off = [words for name, words in (("search", "search or open the web"), ("helpers", "start helper agents")) if name not in abilities]
        return f"\n\n[From the harness: don't {' or '.join(off)} in this run. {AGY} is stopped if it does.]" if off else ""


class Sweeps:
    """Clears away the run's own folder once the agent has ended."""

    def stop(self):
        super().stop()
        sweep(beside(self._spec.workspace))


class HereClaudeSession(Sweeps, ClaudeSession):
    pass


class HereCodexSession(Sweeps, CodexSession):
    def _settings(self):
        return {"cwd": str(self._spec.workspace), "sandbox": "workspace-write" if self._spec.mode == "write" else "read-only"}

    def _ready(self):
        left = self._talk.ask("mcpServerStatus/list", {"threadId": self._thread}).get("data") or []
        if any(each.get("tools") for each in left if each.get("name") != "tools" or "tools" not in self._spec.abilities):
            raise HarnessError(f"{CODEX} kept a tool of its own that the harness couldn't switch off, so it was stopped.")


class HereAgySession(Sweeps, AgySession):
    pass


def here(agent):
    return {"claude": HereClaude, "codex": HereCodex, "agy": HereAgy}[agent]()
