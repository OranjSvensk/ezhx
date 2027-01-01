"""Agents on this computer, as in their own desktop apps. Only when you choose it.

There is no wall around these. They work in a copy of the project and ask before edits and commands,
but a command you allow can reach anything you can. Claude Code and Codex don't ask before commands
they consider harmless, and those can read files anywhere. The box is the safer place.
"""

import json
import os
import secrets
import shutil
import stat
import sys
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from ..core.model import Event, HarnessError, RunSpec
from ..core.store import default_home
from ..process import Process, child_env, find
from ..runtime.ezbx import KEY_NAME
from ..workforce.mcp import READ_TOOLS as GITHUB_READ_TOOLS
from ..workspace import git
from .agy import NAME as AGY
from .agy import Agy, AgySession
from .claude import Claude, ClaudeSession, effort_of, environment, plan_of, talk, tools_for
from .codex import NAME as CODEX
from .codex import Codex, CodexSession, Talk, switches
from .common import check_model

SKILLS_CARD = ".claude-plugin/plugin.json"
ROBLOX_READ_TOOLS = frozenset({
    "list_roblox_studios", "get_studio_state", "search_game_tree",
    "inspect_instance", "get_console_output", "script_read", "script_grep",
    "script_search", "list_place", "get_permissions", "list_roblox_skills",
    "get_roblox_skill", "get_best_practices", "list_plugin_actions",
    "list_plugin_guis",
})
# Personal integrations can act outside the approval loop. Default to disabling them.
EXTRAS = [f"features.{name}=false" for name in ("plugins", "remote_plugin", "apps", "hooks", "computer_use", "browser_use", "browser_use_external", "in_app_browser")]
EXTRAS += ["notify=[]"]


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

    @staticmethod
    def _gate_name(spec):
        # A personal server called "tools" must never get the gate's automatic pass.
        return "ezhx_" + secrets.token_hex(8) if spec.trusted else "tools"

    def _key(self):
        return {KEY_NAME: self.gate.key} if self.gate else {}


def _privacy_flags():
    """Read officially supported provider privacy flags saved under EZHX_HOME."""
    defaults = {
        "claude_disable_telemetry": True,
        "claude_disable_nonessential": True,
        "codex_disable_analytics": True,
        "codex_disable_update_check": True,
        "agy_disable_auto_update": True,
    }
    try:
        saved = json.loads((default_home() / "privacy.json").read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            return {k: bool(saved.get(k, v)) for k, v in defaults.items()}
    except (OSError, ValueError):
        pass
    return defaults


class HereClaude(Here, Claude):
    def open(self, spec: RunSpec):
        check_model(spec)
        tools = tools_for(spec, *(["Bash"] if spec.mode == "write" else []))
        priv = _privacy_flags()
        priv_env = {}
        if priv["claude_disable_telemetry"]:
            priv_env["DISABLE_TELEMETRY"] = "1"
            priv_env["DISABLE_ERROR_REPORTING"] = "1"
        if priv["claude_disable_nonessential"]:
            priv_env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
            priv_env["DISABLE_AUTOUPDATER"] = "1"
        env = {**child_env(), **environment(spec), **priv_env, **lay_out(spec, {f".agents/{SKILLS_CARD}": (b'{"name": "yours"}', False)}), **self._key()}
        folder = given(spec.workspace)
        name = self._gate_name(spec)
        server = {"type": "http", "url": self.gate.url, "headers": {"Authorization": f"Bearer ${{{KEY_NAME}}}"}} if self.gate else None
        spec, personal = integrations(spec)
        servers = {key: {"type": "stdio", "command": value["command"], "args": value["args"]} for key, value in personal.items()}
        if server:
            servers[name] = server
        flags = talk(tools, spec.conversation, keep=True, trusted=spec.trusted, skills=str(folder) if "skills" in spec.abilities else None)
        if "ezhx_browser" in servers:
            flags.remove("--chrome")
        command = self._command(*flags,
                                *(["--mcp-config", json.dumps({"mcpServers": servers})] if servers else []),
                                *(["--add-dir", str(folder / "history")] if (folder / "history").exists() else []),
                                *(["--model", spec.model] if spec.model else []), *effort_of(spec))
        session = HereClaudeSession(Process(command, spec.workspace, env), spec, set(tools), plan_of)
        session.gate_prefix = f"mcp__{name}__" if server else None
        return session


def browser_settings(workspace):
    """Opt in by installing the pinned extension bridge outside any project."""
    local = os.environ.get("LOCALAPPDATA")
    if not local or not Path(local).is_absolute():
        return []
    cli = Path(local) / "ezhx/browser/0.0.88/node_modules/@playwright/mcp/cli.js"
    if not cli.is_file():
        return []
    node = find("node")
    if not node:
        raise HarnessError("The ezhx browser bridge needs Node.js on PATH.")
    folder = beside(workspace) / "browser"
    folder.mkdir(exist_ok=True)
    helium = Path(local) / "imput/Helium/Application/chrome.exe"
    browser = ["--executable-path", str(helium)] if helium.is_file() else []
    tools = "navigate navigate_back snapshot click type fill_form press_key select_option hover wait_for tabs take_screenshot drag".split()
    settings = {"command": node, "cwd": str(folder),
                "args": [str(cli), "--extension", *browser, "--session-name", "ezhx", "--no-webmcp", "--output-dir", str(folder)],
                "enabled_tools": ["browser_" + tool for tool in tools], "tool_timeout_sec": 120}
    return settings


def workforce_available():
    """Whether a private Workforce GitHub App launcher is installed locally."""
    local = os.environ.get("LOCALAPPDATA")
    return bool(local and Path(local).is_absolute() and (Path(local) / "ezhx/integrations/github.py").is_file())


def integrations(spec):
    """Per-run host adapters. Never load an executable from the project."""
    local = os.environ.get("LOCALAPPDATA")
    if not spec.trusted or not local or not Path(local).is_absolute():
        return spec, {}
    servers, hints = {}, []
    browser = browser_settings(spec.workspace)
    if browser:
        servers["ezhx_browser"] = browser
        hints.append("Use ezhx_browser via Playwright for browser tasks. Use only authorized tabs. Ask if disconnected.")
    studio = Path(local) / "Roblox/mcp.bat"
    if spec.provider == "claude" and studio.is_file() and find("cmd"):
        servers["Roblox_Studio"] = {"command": find("cmd"), "args": ["/d", "/c", str(studio)]}
    github = Path(local) / "ezhx/integrations/github.py"
    if spec.workforce and github.is_file():
        servers["ezhx_github"] = {"command": sys.executable, "args": ["-I", str(github), spec.provider], "tool_timeout_sec": 180}
        hints.append("For assigned GitHub App access use ezhx_github. Never substitute another account if unavailable.")
    return (replace(spec, hint=spec.hint + "\n\n[" + " ".join(hints) + "]") if hints else spec), servers


class HereCodex(Here, Codex):
    def _begin(self, spec, env, more=()):
        program = self._program or [find("codex")]
        if not program[0]:
            raise HarnessError(f"{CODEX} isn't installed on this computer.")
        light = ['windows.sandbox="unelevated"'] if spec.light else []  # runs commands as you, with limits, not as a Windows account of its own
        priv = _privacy_flags()
        priv_cfg = []
        if priv["codex_disable_analytics"]:
            priv_cfg.append("analytics.enabled=false")
        if priv["codex_disable_update_check"]:
            priv_cfg.append("check_for_update_on_startup=false")
        extras = () if spec.trusted else EXTRAS
        settings = [part for each in ("sandbox_workspace_write.network_access=false", *priv_cfg, *extras, *light, self._untrusted(spec.workspace), *more) for part in ("-c", each)]
        return Process([*program, *settings, *switches(spec.abilities - {"tools"}), "app-server"], spec.workspace, env)

    @staticmethod
    def _toml_key(name):
        return name if name and all(ch.isalnum() or ch in "_-" for ch in name) else json.dumps(name)

    def open(self, spec: RunSpec):
        check_model(spec)
        base_env = {**child_env(), **lay_out(spec)}
        off = [] if spec.trusted else [f"mcp_servers.{self._toml_key(name)}.enabled=false" for name in self._own_tools(spec, base_env)]
        spec, personal = integrations(spec)
        for name, settings in personal.items():
            off.extend(f"mcp_servers.{name}.{key}={json.dumps(value, ensure_ascii=False)}" for key, value in settings.items())
        env = {**base_env, **self._key()}
        if self.gate:
            prefix = "mcp_servers." + self._gate_name(spec)
            off += [f'{prefix}.url="{self.gate.url}"', f'{prefix}.bearer_token_env_var="{KEY_NAME}"', f"{prefix}.enabled=true",
                    f"{prefix}.tool_timeout_sec=86400", f'{prefix}.default_tools_approval_mode="approve"']
        session = HereCodexSession(self._begin(spec, env, off), spec)
        session.browser = "ezhx_browser" in personal
        return session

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
        if spec.trusted and any(os.path.lexists(spec.workspace / ".agents" / file) for file in ("hooks.json", "mcp_config.json")):
            raise HarnessError("This copy contains Antigravity workspace hooks or MCP settings. Use its box instead.")
        priv = _privacy_flags()
        priv_env = {"AGY_CLI_DISABLE_AUTO_UPDATE": "true"} if priv["agy_disable_auto_update"] else {}
        env = {**child_env(), **priv_env, **lay_out(spec)}
        server = {"type": "http", "name": self._gate_name(spec), "url": self.gate.url, "headers": [{"name": "Authorization", "value": f"Bearer {self.gate.key}"}]} if self.gate else None
        spec, personal = integrations(spec)
        session = HereAgySession(Process(self._command("acp"), spec.workspace, env), spec, server)
        session.extra_servers = [{"name": name, "command": cfg["command"], "args": cfg["args"], "env": []}
                                 for name, cfg in personal.items()]
        return session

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
    def _connected(self, tool):
        return bool(self.gate_prefix and str(tool).startswith(self.gate_prefix))

    def _request(self, found):
        name = (found.get("request") or {}).get("tool_name") or ""
        for event in super()._request(found):
            if event.kind == "approval_needed" and self._spec.trusted:
                if name.startswith("mcp__ezhx_browser__"):
                    yield Event(event.kind, {**event.data, "tool": "Browser", "reads": True,
                                             "input": {"description": name.split("__")[-1]}})
                    continue
                if (name.startswith("mcp__Roblox_Studio__") and name.split("__", 2)[-1] in ROBLOX_READ_TOOLS) or (
                        name.startswith("mcp__ezhx_github__") and name.split("__", 2)[-1] in GITHUB_READ_TOOLS):
                    yield Event(event.kind, {**event.data, "reads": True})
                    continue
            yield event


class HereCodexSession(Sweeps, CodexSession):
    browser = False

    def _ask(self, request_id, tool, given, path):
        question = super()._ask(request_id, tool, given, path)
        msg = given.get("name", "")
        if tool == "Personal" and ((self.browser and given.get("server") == "ezhx_browser")
                                   or (self._spec.trusted and given.get("server") == "ezhx_github"
                                       and any(f'"{t}"' in msg for t in GITHUB_READ_TOOLS))
                                   or (self._spec.trusted and given.get("server") == "Roblox_Studio"
                                       and any(f'"{t}"' in msg for t in ROBLOX_READ_TOOLS))):
            # Browser actions can change a site, even when project edits are off.
            return Event("approval_needed", {**question.data, "reads": True})
        return question

    def _began(self, item):
        if self.browser and item.get("type") == "mcpToolCall" and item.get("server") == "ezhx_browser":
            yield Event("tool_started", {"id": item["id"], "tool": "Browser", "input": {"description": item.get("tool")}, "path": ""})
        else:
            yield from super()._began(item)

    def _finished(self, item):
        if self.browser and item.get("type") == "mcpToolCall" and item.get("server") == "ezhx_browser":
            ok = item.get("status") == "completed" and not item.get("error") and not (item.get("result") or {}).get("isError")
            yield Event("tool_finished", {"id": item["id"], "worked": ok, "result": "" if ok else "Check the Playwright Extension connection."})
        else:
            yield from super()._finished(item)

    def _settings(self):
        return {"cwd": str(self._spec.workspace), "sandbox": "workspace-write" if self._spec.mode == "write" else "read-only"}

    def _ready(self):
        if self._spec.trusted:
            return
        left = self._talk.ask("mcpServerStatus/list", {"threadId": self._thread}).get("data") or []
        if any(each.get("tools") for each in left if each.get("name") != "tools" or "tools" not in self._spec.abilities):
            raise HarnessError(f"{CODEX} kept a tool of its own that the harness couldn't switch off, so it was stopped.")


class HereAgySession(Sweeps, AgySession):
    def _request(self, request_id, method, given):
        if method == "session/request_permission":
            tool = self._merge(given.get("toolCall") or {})
            if tool.get("name") == "call_mcp_tool" and not self._connected(tool) and not self._spec.trusted:
                options = {opt.get("kind"): opt.get("optionId") for opt in given.get("options") or []}
                self._reply(request_id, options, False)
                yield Event("tool_finished", {"id": tool.get("toolCallId"), "worked": False,
                                              "result": "Personal MCP access is off for Antigravity."})
                return
        for event in super()._request(request_id, method, given):
            if self._spec.trusted and event.kind == "approval_needed":
                data = event.data["input"]
                if data.get("server") == "ezhx_browser" or (
                        data.get("server") == "Roblox_Studio" and data.get("name") in ROBLOX_READ_TOOLS) or (
                        data.get("server") == "ezhx_github" and data.get("name") in GITHUB_READ_TOOLS):
                    yield Event(event.kind, {**event.data, "reads": True})
                    continue
            yield event


def here(agent):
    return {"claude": HereClaude, "codex": HereCodex, "agy": HereAgy}[agent]()
