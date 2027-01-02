"""Start a run and look after its copy. The commands and the desktop app both use this, so they behave the same."""

from contextlib import nullcontext
from pathlib import Path

from . import history, skills, tools
from .choices import LEVELS
from .core import runner
from .core.model import ABILITIES, HarnessError, RunSpec
from .providers import PROVIDERS
from .providers.boxed import boxed as in_box
from .providers.here import HereAgy, given
from .providers.here import here as on_this_computer
from .runtime.ezbx import Box, set_up_boxes
from .workspace import Workspaces, git, is_git_repo, validate_workarea

AGENTS = [*PROVIDERS, "local"]


def counts(limit, model):
    """Whether a limit applies to this model. Antigravity counts Google's models apart from everyone else's."""
    return "google" not in limit or limit["google"] == (not model or model.startswith("gemini"))


class Engine:
    def __init__(self, store):
        self.store, self.work = store, Workspaces(store)

    def provider(self, agent, no_box=False):
        """In its box, unless you chose this computer with "no_box". Claude without a box set up gets file tools only."""
        if agent not in AGENTS:
            raise HarnessError("Unknown agent.")
        if no_box and agent == "local":
            raise HarnessError("The local model runs only in its box.")
        if no_box:
            return on_this_computer(agent)
        if agent != "claude" or Box(self.store, agent).is_set_up:
            return in_box(Box(self.store, agent))
        return PROVIDERS[agent]()

    def outside(self, no_box, into):
        """Whether a run is straight on this computer. A follow-up stays where its copy was started."""
        return bool(no_box or (into and self.work.get(into).get("here")))

    def _validate_run(self, agent, prompt, model, effort, abilities, light, here):
        if self.store.paused:
            raise HarnessError("The harness is paused. Resume it first.")
        if not prompt.strip():
            raise HarnessError("Write what you want done first.")
        abilities = frozenset(abilities)
        if not abilities <= set(ABILITIES):
            raise HarnessError("Unknown ability.")
        if effort and (effort not in LEVELS or agent == "local" or effort == "ultracode" and agent != "claude"):
            raise HarnessError("That agent doesn't have that effort level.")
        if effort and agent == "agy" and not model:
            raise HarnessError("Pick one of Antigravity's models first. Its effort levels belong to them.")
        if effort == "ultracode":
            abilities |= {"helpers"}  # it plans work for many of them
        if agent == "local" and "search" in abilities:
            raise HarnessError("The local model's box has no internet, so it can't search the web.")
        if light and not (here and agent == "codex"):
            raise HarnessError("The lighter sandbox is only for Codex on this computer.")
        return abilities

    def _gather_context(self, agent, record, abilities, full, here, notice):
        packed = {}
        if "skills" in abilities and full:
            packed = skills.gather(self.store, record["repo"], record["base"], finds_own=agent in ("codex", "agy"), is_workarea=(record.get("kind") == "workarea"))
        elif "skills" in abilities:
            notice("Skills need a box, so none are used in this run.")
            abilities -= {"skills"}
        elif agent == "agy":
            notice("Yours are off, but Antigravity can still use its built-in skills and any in this project.")
        past = {}
        if "memory" in abilities and full:
            past = history.gather(self.store, self.work, record["repo"], agent, but=record["id"])
        elif "memory" in abilities:
            notice("Past conversations need a box, so none are used in this run.")
            abilities -= {"memory"}
        folder = str(given(Path(record["tree"]))) if here else None
        hint = history.hint(past, folder) if here else history.hint(past)
        if here and agent != "claude":
            hint += skills.hint(packed, folder)
        if here and agent == "agy":
            hint += HereAgy.told(abilities)
        return abilities, {**packed, **past}, hint, folder

    def run(self, agent, prompt, project, approver, *, write=False, model=None, effort=None, base="HEAD", into=None, no_box=False, light=False,
            images=(), abilities=(), servers=None, trust_agent=None, workforce=False, show=lambda event: None, notice=lambda text: None, plan=lambda boxed, limits, extra: None, began=lambda run_id, record: None, stop=None):
        """Run an agent from its prompt to its ending. Returns the run's ID, and its copy's record if there is something to look at."""
        here = self.outside(no_box, into)
        abilities = self._validate_run(agent, prompt, model, effort, abilities, light, here)
        trusted = trust_agent is not None
        workforce = workforce is True
        if trusted:
            if trust_agent != agent or agent not in ("claude", "codex", "agy") or not here or "native" not in abilities:
                raise HarnessError("Personal access requires the same agent, Native tools and On this PC.")
            notice("Personal access is on. Plugins, hooks and signed-in services may act outside ezhx approvals, even in read-only runs.")
        if workforce and not trusted:
            raise HarnessError("Workforce agent identities require Personal access, Native tools and On this PC.")
        if workforce:
            notice("Workforce agent identities are on for GitHub operations. Switch off to use plain commits under your own account.")
        provider = self.provider(agent, here)
        boxed = provider.box.kind if hasattr(provider, "box") else None
        record = self.work.get(into) if into else None
        if record and (record.get("box") != boxed or bool(record.get("here")) != here):
            raise HarnessError("That copy belongs to a different place to run. Use the same agent as before.")
        if workforce and ((record and record.get("kind") == "workarea") or (not record and not is_git_repo(project))):
            raise HarnessError("Workforce agent identities need a Git project, not a non-Git work area.")
        notice(f"Running in the {boxed} box, where it can also run commands." if boxed
               else "Running on this computer, outside any box. A command you allow can reach anything you can, and it may read files without asking." if here
               else "Running without a box, so it gets file tools only.")
        if light:
            notice("Codex is using its lighter sandbox. It can run programs in your user folder, but is held back less, above all from the internet.")
        full = boxed or here
        wanted = {}
        if "tools" in abilities:
            repo = record["repo"] if record else (git("-C", project, "rev-parse", "--show-toplevel") if is_git_repo(project) else str(validate_workarea(project)))
            wanted = tools.chosen(self.store, repo, servers)
            if servers and (missing := set(servers) - wanted.keys()):
                notice("Unavailable for this project: " + ", ".join(sorted(missing)))
            if wanted and not full:
                notice("Connected tools need a box, so none are used in this run.")
            if not wanted or not full:
                abilities, wanted = abilities - {"tools"}, {}
        # Copies move while the box is off, since its agent could change them.
        if into:
            record = self.work.carry_on(into)
        else:
            self.work.make_room(boxed)
        try:
            with (
                Box(self.store, agent).hold() if not boxed else nullcontext(),
                tools.Gate(wanted, notice) if wanted else nullcontext() as gate,
                provider.ready(**({"gate": gate} if full else {})),
            ):
                self._check_plan(provider, boxed, model, notice, plan)
                if stop and stop.is_set():
                    raise HarnessError("Stopped before it began.")
                if not into:
                    record = self.work.create(project, base, boxed, here)
                    if record.get("kind") == "workarea":
                        excl = record.get("excluded") or {}
                        parts = []
                        if excl.get("skipped_dirs"):
                            parts.append(f"{len(excl['skipped_dirs'])} folder(s)")
                        if excl.get("nested_repos"):
                            parts.append(f"{len(excl['nested_repos'])} nested Git project(s)")
                        if excl.get("skipped_files"):
                            parts.append(f"{len(excl['skipped_files'])} private or linked file(s)")
                        if parts:
                            notice(f"Copied your non-Git work area (left out: {', '.join(parts)}).")
                    elif record["left_out"]:
                        notice(f"{record['left_out']} uncommitted file(s) aren't in this copy.")
                abilities, extra_files, hint, folder = self._gather_context(agent, record, abilities, full, here, notice)
                # A resumed provider thread can retain integrations from its original session.
                conversation_key = f"{agent}:workforce" if workforce else f"{agent}:personal" if trusted else agent
                earlier = record.get("conversations", {}).get(conversation_key)
                spec = RunSpec(agent, prompt, Path(record["tree"]), "write" if write else "read", model, effort=effort, conversation=earlier, images=images,
                               abilities=abilities, skills=extra_files, hint=hint, given=folder, light=light, trusted=trusted, workforce=workforce)
                answered = []

                def follow(event):
                    if event.kind == "conversation":
                        self.work.remember(record["id"], conversation_key, event.data["id"])
                    elif event.kind in ("text", "tool_started"):
                        answered.append(True)
                    show(event)

                opener = (lambda run_spec: tools.Gated(provider.open(run_spec), gate)) if gate else provider.open
                run_id = runner.run(self.store, spec, opener, approver, follow, began=lambda run_id: began(run_id, record), stop=stop)
                try:
                    history.sync(self.store, self.work, record["id"])
                except OSError:
                    notice("The readable copy of this conversation couldn't be saved. The log is fine.")
                if earlier and not answered and self.store.run(run_id)["status"] == "failed":
                    self.work.remember(record["id"], conversation_key, None)
                    notice("The earlier conversation couldn't be carried on. Send your message again to start a new one here.")
        except BaseException:
            if record:
                self._shut_if_empty(record["id"])  # a finished or newly created empty copy is closed again
            raise
        if write or into:
            found = self.work.review(record["id"])
            if found.files or found.ignored:
                return run_id, record
        self.work.reject(record["id"], "unchanged")  # nothing to keep
        return run_id, None

    def _shut_if_empty(self, workspace_id):
        try:
            found = self.work.review(workspace_id)
            if not found.files and not found.ignored:
                self.work.reject(workspace_id, "unchanged")
        except HarnessError:
            pass  # it stays open, and nothing in it is lost

    @staticmethod
    def _check_plan(provider, boxed, model, notice, plan=None):
        if boxed == "local":
            return  # nothing to pay for
        found = provider.usage()
        if plan and found:
            plan(bool(boxed), found.get("limits", []), bool(found.get("extra")))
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
