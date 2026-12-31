"""Agents inside a box: Claude Code with your plan or a model on this computer, Codex and Antigravity.

The box is the boundary, so here an agent may also run commands.
"""

import json
from dataclasses import replace

from ..core.model import HarnessError, RunSpec
from ..process import Process
from ..runtime.ezbx import TOOLS, Box, git_env
from .agy import Agy, AgySession, rules
from .claude import Claude, ClaudeSession, effort_of, environment, plan_of, talk, tools_for
from .codex import Codex, CodexSession, switches
from .common import check_model
from .paths import HANDED

SKILLS_CARD = ".agents/.claude-plugin/plugin.json"  # makes Claude Code take the folder as a set of skills called "yours"
LOCAL_SETTINGS = ["--settings", "/home/agent/.claude/settings.json"]  # written by ezbx: where the local model is


class BoxedClaude(Claude):
    def __init__(self, box: Box):
        self.box, self.local = box, box.kind == "local"
        self.id = box.kind
        super().__init__(box.command("claude"))

    def _start(self, command, folder=None):
        return Process(command, self.box.folder, self.box.env)

    def ready(self, gate=None):
        return self.box.up(gate)

    def usage(self):
        return None if self.local else super().usage()

    def open(self, spec: RunSpec):
        check_model(spec)
        where = f"/workspace/{spec.workspace.name}"
        tools = tools_for(spec, *(["Bash"] if spec.mode == "write" else []))
        self.box.prepare_git(where)
        self.box.lay_out({SKILLS_CARD: (b'{"name": "yours"}', False), **spec.skills})
        command = self.box.command("claude", *talk(tools, spec.conversation, keep=True, skills=HANDED if "skills" in spec.abilities else None),
                                   *(["--mcp-config", json.dumps({"mcpServers": {"tools": {"type": "http", "url": TOOLS}}})] if "tools" in spec.abilities else []), *(LOCAL_SETTINGS if self.local else []), *(["--add-dir", f"{HANDED}/history"] if spec.hint else []),
                                   *(["--model", spec.model] if spec.model else []), *effort_of(spec), cwd=where,
                                   env=[*git_env(where), *(f"{name}={value}" for name, value in environment(spec).items())])
        return BoxedSession(self._start(command), replace(spec, seen_as=where), set(tools), self.box, None if self.local else plan_of)


class BoxedCodex(Codex):
    def __init__(self, box: Box):
        self.box = box
        super().__init__(box.command("codex"))

    def _start(self, folder=None):
        return Process([*self._program, *switches(), "app-server"], self.box.folder, self.box.env)

    def ready(self, gate=None):
        return self.box.up(gate)

    def open(self, spec: RunSpec):
        check_model(spec)
        where = f"/workspace/{spec.workspace.name}"
        self.box.prepare_git(where)
        self.box.lay_out(spec.skills)
        process = Process(self.box.command("codex", *switches(spec.abilities), "app-server", cwd=where, env=git_env(where)), self.box.folder, self.box.env)
        return BoxedCodexSession(process, replace(spec, seen_as=where), self.box)


class BoxedAgy(Agy):
    def __init__(self, box: Box):
        self.box = box
        super().__init__(box.command("agy"))

    def _start(self):
        return Process(self._command("acp"), self.box.folder, self.box.env)

    def _env(self):
        return self.box.env

    def _folder(self):
        return "/workspace"

    def ready(self, gate=None):
        return self.box.up(gate)

    def open(self, spec: RunSpec):
        check_model(spec)
        where = f"/workspace/{spec.workspace.name}"
        self.box.prepare_git(where)
        self.box.lay_out({**spec.skills, **rules(spec.abilities)})
        process = Process(self.box.command("agy", "acp", cwd=where, env=git_env(where)), self.box.folder, self.box.env)
        return BoxedAgySession(process, replace(spec, seen_as=where), self.box, {"type": "http", "name": "tools", "url": TOOLS, "headers": []} if "tools" in spec.abilities else None)


class StopsBox:
    """Ends the box with the session. Ending only the program here could leave commands running inside."""

    def stop(self):
        try:
            self._box.stop()
        except HarnessError as error:
            raise HarnessError(f"The box may still be running. {error}") from error
        finally:
            super().stop()


class BoxedSession(StopsBox, ClaudeSession):
    def __init__(self, process, spec, tools, box, check_sign_in):
        super().__init__(process, spec, tools, check_sign_in)
        self._box = box


class BoxedCodexSession(StopsBox, CodexSession):
    def __init__(self, process, spec, box):
        super().__init__(process, spec)
        self._box = box


class BoxedAgySession(StopsBox, AgySession):
    def __init__(self, process, spec, box, server):
        super().__init__(process, spec, server)
        self._box = box


def boxed(box: Box):
    return {"codex": BoxedCodex, "agy": BoxedAgy}.get(box.kind, BoxedClaude)(box)
