"""Agents inside a box: Claude Code with your plan or a model on this computer, Codex and Antigravity.

The box is the boundary, so here an agent may also run commands.
"""

from dataclasses import replace

from ..core.model import HarnessError, RunSpec
from ..process import Process
from ..runtime.ezbx import Box, git_env
from .agy import Agy, AgySession
from .claude import READ, WRITE, Claude, ClaudeSession, check_model, plan_of, talk
from .codex import NO_SEARCH, Codex, CodexSession

LOCAL_SETTINGS = ["--settings", "/home/agent/.claude/settings.json"]  # written by ezbx: where the local model is


class BoxedClaude(Claude):
    def __init__(self, box: Box):
        self.box, self.local = box, box.kind == "local"
        self.id = box.kind
        super().__init__(box.command("claude"))

    def _start(self, command, folder=None):
        return Process(command, self.box.folder, self.box.env)

    def ready(self):
        return self.box.up()

    def usage(self):
        return None if self.local else super().usage()

    def open(self, spec: RunSpec):
        check_model(spec)
        where = f"/workspace/{spec.workspace.name}"
        tools = (*READ, *WRITE, "Bash") if spec.mode == "write" else READ
        self.box.prepare_git(where)
        command = self.box.command("claude", *talk(tools, spec.conversation, keep=True), *(LOCAL_SETTINGS if self.local else []),
                                   *(["--model", spec.model] if spec.model else []), cwd=where, env=git_env(where))
        return BoxedSession(self._start(command), replace(spec, seen_as=where), set(tools), self.box, None if self.local else plan_of)


class BoxedCodex(Codex):
    def __init__(self, box: Box):
        self.box = box
        super().__init__(box.command("codex"))

    def _start(self, folder=None):
        return Process([*self._program, *NO_SEARCH, "app-server"], self.box.folder, self.box.env)

    def ready(self):
        return self.box.up()

    def open(self, spec: RunSpec):
        check_model(spec)
        where = f"/workspace/{spec.workspace.name}"
        self.box.prepare_git(where)
        process = Process(self.box.command("codex", *NO_SEARCH, "app-server", cwd=where, env=git_env(where)), self.box.folder, self.box.env)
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

    def ready(self):
        return self.box.up()

    def open(self, spec: RunSpec):
        check_model(spec)
        where = f"/workspace/{spec.workspace.name}"
        self.box.prepare_git(where)
        process = Process(self.box.command("agy", "acp", cwd=where, env=git_env(where)), self.box.folder, self.box.env)
        return BoxedAgySession(process, replace(spec, seen_as=where), self.box)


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
    def __init__(self, process, spec, box):
        super().__init__(process, spec)
        self._box = box


def boxed(box: Box):
    return {"codex": BoxedCodex, "agy": BoxedAgy}.get(box.kind, BoxedClaude)(box)
