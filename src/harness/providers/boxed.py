"""Claude Code inside a box, with your plan or with a model on this computer.

The box is the boundary, so here the agent may also ask to run commands.
"""

from dataclasses import replace

from ..core.model import HarnessError, RunSpec
from ..process import Process
from ..runtime.ezbx import Box, git_env
from .claude import READ, WRITE, Claude, ClaudeSession, check_model, plan_of, talk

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
        command = self.box.command("claude", *talk(tools), *(LOCAL_SETTINGS if self.local else []),
                                   *(["--model", spec.model] if spec.model else []), cwd=where, env=git_env(where))
        return BoxedSession(self._start(command), replace(spec, seen_as=where), set(tools), self.box, None if self.local else plan_of)


class BoxedSession(ClaudeSession):
    def __init__(self, process, spec, tools, box, check_sign_in):
        super().__init__(process, spec, tools, check_sign_in)
        self._box = box

    def stop(self):
        # The box first: ending only the program here could leave commands running inside.
        try:
            self._box.stop()
        except HarnessError as error:
            raise HarnessError(f"The box may still be running. {error}") from error
        finally:
            super().stop()
