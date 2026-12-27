"""Start a run and look after its copy. The commands and the desktop app both use this, so they behave the same."""

from contextlib import nullcontext
from pathlib import Path

from . import history, skills, tools
from .core import runner
from .core.model import ABILITIES, HarnessError, RunSpec
from .providers import PROVIDERS
from .providers.boxed import boxed as in_box
from .runtime.ezbx import Box, set_up_boxes
from .workspace import Workspaces, git

AGENTS = [*PROVIDERS, "local"]


def counts(limit, model):
    """Whether a limit applies to this model. Antigravity counts Google's models apart from everyone else's."""
    return "google" not in limit or limit["google"] == (not model or model.startswith("gemini"))


class Engine:
    def __init__(self, store):
        self.store, self.work = store, Workspaces(store)

    def provider(self, agent, no_box=False):
        """Claude runs in its box once that is set up, and the others always do. Nothing falls back to running outside by itself."""
        if agent not in AGENTS:
            raise HarnessError("Unknown agent.")
        if no_box and agent != "claude":
            raise HarnessError("Only Claude can run without a box.")
        if agent != "claude" or (Box(self.store, agent).is_set_up and not no_box):
            return in_box(Box(self.store, agent))
        return PROVIDERS[agent]()

    def run(self, agent, prompt, project, approver, *, write=False, model=None, base="HEAD", into=None, no_box=False,
            images=(), abilities=(), show=lambda event: None, notice=lambda text: None, began=lambda run_id, record: None, stop=None):
        """Run an agent from its prompt to its ending. Returns the run's ID, and its copy's record if there is something to look at."""
        if self.store.paused:
            raise HarnessError("The harness is paused. Resume it first.")
        if not prompt.strip():
            raise HarnessError("Write what you want done first.")
        abilities = frozenset(abilities)
        if not abilities <= set(ABILITIES):
            raise HarnessError("Unknown ability.")
        if agent == "local" and "search" in abilities:
            raise HarnessError("The local model's box has no internet, so it can't search the web.")
        provider = self.provider(agent, no_box)
        boxed = provider.box.kind if hasattr(provider, "box") else None
        record = self.work.open_record(into) if into else None
        if record and record.get("box") != boxed:
            raise HarnessError("That copy belongs to a different place to run. Use the same agent as before.")
        notice(f"Running in the {boxed} box, where it can also run commands." if boxed else "Running without a box, so it gets file tools only.")
        wanted = {}
        if "tools" in abilities:
            wanted = tools.chosen(self.store, record["repo"] if record else git("-C", project, "rev-parse", "--show-toplevel"))
            if wanted and not boxed:
                notice("Connected tools need a box, so none are used in this run.")
            if not wanted or not boxed:
                abilities, wanted = abilities - {"tools"}, {}
        with (tools.Gate(wanted, notice) if wanted else nullcontext()) as gate, provider.ready(**({"gate": gate} if boxed else {})):
            self._check_plan(provider, boxed, model, notice)
            if stop and stop.is_set():
                raise HarnessError("Stopped before it began.")
            if not record:
                record = self.work.create(project, base, boxed)
                if record["left_out"]:
                    notice(f"{record['left_out']} uncommitted file(s) aren't in this copy.")
            packed = {}
            if "skills" in abilities and boxed:
                packed = skills.gather(self.store, record["repo"], record["base"], finds_own=agent in ("codex", "agy"))
            elif "skills" in abilities:
                notice("Skills need a box, so none are used in this run.")
                abilities -= {"skills"}
            elif agent == "agy":
                notice("Yours are off, but Antigravity can still use its built-in skills and any in this project.")
            past = {}
            if "memory" in abilities and boxed:
                past = history.gather(self.store, self.work, record["repo"], agent, but=record["id"])
            elif "memory" in abilities:
                notice("Past conversations need a box, so none are used in this run.")
                abilities -= {"memory"}
            earlier = record.get("conversations", {}).get(agent)
            spec = RunSpec(agent, prompt, Path(record["tree"]), "write" if write else "read", model, conversation=earlier, images=images,
                           abilities=abilities, skills={**packed, **past}, hint=history.hint(past))
            answered = []

            def follow(event):
                if event.kind == "conversation":
                    self.work.remember(record["id"], agent, event.data["id"])
                elif event.kind in ("text", "tool_started"):
                    answered.append(True)
                show(event)

            run_id = runner.run(self.store, spec, (lambda spec: tools.Gated(provider.open(spec), gate)) if gate else provider.open, approver, follow, began=lambda run_id: began(run_id, record), stop=stop)
            try:
                history.sync(self.store, self.work, record["id"])
            except OSError:
                notice("The readable copy of this conversation couldn't be saved. The log is fine.")
            if earlier and not answered and self.store.run(run_id)["status"] == "failed":
                self.work.remember(record["id"], agent, None)
                notice("The earlier conversation couldn't be carried on. Send your message again to start a new one here.")
        if write or into:
            found = self.work.review(record["id"])
            if found.files or found.ignored or into:
                return run_id, record
        self.work.reject(record["id"], "unchanged")  # nothing to keep
        return run_id, None

    @staticmethod
    def _check_plan(provider, boxed, model, notice):
        if boxed == "local":
            return  # nothing to pay for
        found = provider.usage()
        if not found or not found["limits"]:
            notice("Your plan's usage couldn't be checked, so watch for extra charges.")
        elif any(each["used"] >= 100 and counts(each, model) for each in found["limits"]):
            raise HarnessError("Your plan's limit is used up, so nothing was started. See when it resets under usage.")

    def pause(self):
        self.store.pause()
        for each in set_up_boxes(self.store):
            try:
                each.ensure_stopped()  # one left running by a crash. A live run stops its own
            except HarnessError:
                pass
