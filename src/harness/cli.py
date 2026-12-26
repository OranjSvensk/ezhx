"""The harness command."""

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .core import runner
from .core.model import HarnessError, RunSpec
from .core.store import Store
from .process import find
from .providers import PROVIDERS
from .providers.boxed import boxed as in_box
from .runtime.ezbx import BOXES, SIGN_IN, Box, program, set_up_boxes
from .terminal import TerminalApprover, plain, show
from .workspace import Workspaces


def home():
    return Path(os.environ.get("HARNESS_HOME") or Path.home() / ".oranj-harness")


def when(stamp):
    return datetime.fromisoformat(stamp).astimezone().strftime("%a %b %d, %H:%M") if stamp else "unknown"


def provider_for(args, store):
    """Claude runs in its box once that is set up, and the others always do. Nothing falls back to running outside by itself."""
    if args.no_box and args.provider != "claude":
        raise HarnessError("Only Claude can run without a box.")
    if args.provider != "claude" or (Box(store, args.provider).is_set_up and not args.no_box):
        return in_box(Box(store, args.provider))
    return PROVIDERS[args.provider]()


def pick(work, wanted):
    """One open workspace, from the end of its ID. With no ID, the only one that is open."""
    found = [r for r in work.all() if r["state"] == "open" and r["id"].endswith(wanted or "")]
    if len(found) != 1:
        raise HarnessError("Nothing is waiting for you." if not found and not wanted else "No open workspace has that ID." if not found
                           else "More than one is open. Add an ID from: harness runs")
    return found[0]["id"]


def show_changes(work, workspace_id):
    found, short = work.review(workspace_id), workspace_id[-8:]
    print(f"\n{plain(found.diff)}" if found.files else "\nNothing was changed.")
    if found.ignored:
        print(f"\nLeft out by .gitignore, so accept won't keep them: {plain(', '.join(found.ignored[:20]))}")
    for problem in found.problems:
        print(f"\nBlocked: {plain(problem)}")
    work.mark_seen(workspace_id, found.snapshot)
    if found.files and not found.problems:
        print(f'\nKeep it:    harness accept {short} -m "What changed"')
    print(f"Discard it: harness reject {short}")


def doctor(args, store, work):
    good = bool(find("git"))
    print(f"harness {__version__}, files in {store.home}")
    print("Git: found" if good else "Git: not installed")
    if store.paused:
        print("Paused. Nothing will start until: harness resume")
    for name, provider in PROVIDERS.items():
        try:
            found = provider().check()
            print(f"{found['name']} {found['version']}: signed in with {plain(found['plan'])}")
            if found["newer_than_tested"]:
                print("  Newer than the version I tested, so watch the first run closely.")
            print(f"  Models: {plain(', '.join(found['models']))}")
        except HarnessError as error:
            good = good and name != "claude"  # the others are optional here
            print(f"{name}: {plain(error)}")
    for each in set_up_boxes(store):
        try:
            print(f"{each.kind} box: set up, using ezbx {each.check_version()}, {each.state()}")
        except HarnessError as error:
            good = False
            print(f"{each.kind} box: {plain(error)}")
    return 0 if good else 1


def show_usage(name, found):
    if not found or not found["limits"]:
        print(f"{name}: usage isn't available right now.")
        return
    for each in found["limits"]:
        print(f"{name} {each['label']}: {round(each['used'])}% used, resets {when(each['resets'])}")
    if found["extra"]:
        print(f"{name}: paid extra usage is switched on in your account. The harness won't start a run once a limit is full.")


def usage(args, store, work):
    for name, provider in PROVIDERS.items():
        try:
            show_usage(name, provider().usage())
        except HarnessError as error:
            print(f"{name}: {plain(error)}")


def run(args, store, work):
    if store.paused:
        raise HarnessError("The harness is paused. Resume it first.")
    if not args.prompt.strip():
        raise HarnessError("Write what you want done first.")
    provider = provider_for(args, store)
    boxed = provider.box.kind if hasattr(provider, "box") else None
    record = work.open_record(pick(work, args.into)) if args.into else None
    if record and record.get("box") != boxed:
        raise HarnessError("That copy belongs to a different place to run. Use the same agent as before.")
    print(f"Running in the {boxed} box, where it can also run commands." if boxed else "Running without a box, so it gets file tools only.")
    with provider.ready():
        record, run_id = start(args, store, work, provider, boxed, record)
    if args.write or args.into:
        found = work.review(record["id"])
        if found.files or found.ignored or args.into:
            show_changes(work, record["id"])
        else:
            work.reject(record["id"])
            print("\nNothing was changed.")
    else:
        work.reject(record["id"])  # a read-only run has nothing to keep
    return 0 if store.run(run_id)["status"] == "done" else 1


def counts(limit, model):
    """Whether a limit applies to this model. Antigravity counts Google's models apart from everyone else's."""
    return "google" not in limit or limit["google"] == (not model or model.startswith("gemini"))


def start(args, store, work, provider, boxed, record):
    """Check the plan, make the copy and run the agent. Returns the copy's record and the run's ID."""
    found = provider.usage()
    if boxed == "local":
        pass  # nothing to pay for
    elif not found or not found["limits"]:
        print("Your plan's usage couldn't be checked, so watch for extra charges.")
    elif any(each["used"] >= 100 and counts(each, args.model) for each in found["limits"]):
        show_usage(args.provider, found)
        raise HarnessError("Your plan's limit is used up, so nothing was started.")
    if not record:
        record = work.create(args.repo, args.base, boxed)
        if record["left_out"]:
            print(f"{record['left_out']} uncommitted file(s) aren't in this copy.")
    spec = RunSpec(args.provider, args.prompt, Path(record["tree"]), "write" if args.write else "read", args.model)
    return record, runner.run(store, spec, provider.open, TerminalApprover(), show)


def box(args, store, work):
    chosen = Box(store, args.kind)
    chosen.set_up(args.url, args.tools)
    print(f"The {args.kind} box is ready.")
    if args.kind in SIGN_IN:
        print(f"Sign in inside it once: harness sign-in {args.kind}")


def sign_in(args, store, work):
    chosen = Box(store, args.kind)
    with chosen.up():
        # You type into the box directly, so the harness never sees the sign-in.
        code = subprocess.run([*program(), "shell", args.kind, "--box", chosen.name, "--no-snapshot", "--", *SIGN_IN[args.kind]], env=chosen.env).returncode
    return code


def runs(args, store, work):
    store.recover()
    work.tidy()
    records = {r["tree"]: r for r in work.all()}
    found = store.runs()[:args.limit]
    for each in found:
        record = records.get(each["workspace"], {})
        state = ("read only" if each["mode"] == "read" else "waiting for you" if record.get("state") == "open" and each["status"] != "running"
                 else record.get("state") or "")
        prompt = " ".join(plain(each["prompt"]).split())[:60]
        print(f"{record.get('id', '')[-8:]}  {when(each['started'])}  {each['provider']}  {each['status']}  {state}  {prompt}")
    if not found:
        print("No runs yet.")


def diff(args, store, work):
    show_changes(work, pick(work, args.id))


def accept(args, store, work):
    record = work.get(pick(work, args.id))
    if not record.get("seen"):
        raise HarnessError(f"Look at the changes first: harness diff {record['id'][-8:]}")
    done = work.accept(record["id"], record["seen"], args.message, args.branch)
    print(f"Added {done['commit'][:12]} on the new branch {done['branch']}. Nothing was merged or pushed.")


def reject(args, store, work):
    done = work.reject(pick(work, args.id))
    print("Discarded." if done["cleaned"] else "Discarded. Some files are still in use, so the folder will be removed later.")


def pause(args, store, work):
    store.pause()
    for each in set_up_boxes(store):
        try:
            each.ensure_stopped()  # one left running by a crash. A live run stops its own
        except HarnessError:
            pass
    print("Paused. Running agents stop within a second or so, and nothing new starts.")


def resume(args, store, work):
    store.resume()
    print("Resumed.")


def parser():
    top = argparse.ArgumentParser(prog="harness", description="Run coding agents on your own plans, and keep only the changes you approve.")
    top.add_argument("--version", action="version", version=__version__)
    commands = top.add_subparsers(dest="command", required=True)

    def add(action, text, name=None):
        p = commands.add_parser(name or action.__name__, help=text, description=text)
        p.set_defaults(action=action)
        return p

    add(doctor, "Check what is installed and signed in")
    p = add(run, "Give an agent something to do in its own copy of a project")
    p.add_argument("provider", choices=[*PROVIDERS, "local"])
    p.add_argument("--no-box", action="store_true", help="run Claude outside its box, with file tools only")
    p.add_argument("prompt")
    p.add_argument("--write", action="store_true", help="let it suggest edits. Without this it can only read")
    p.add_argument("--model", help="a model from harness doctor")
    where = p.add_mutually_exclusive_group()
    where.add_argument("--repo", default=".", help="the project (default: this folder)")
    where.add_argument("--in", dest="into", metavar="ID", help="carry on in a copy that is waiting for you. The agent sees the files, not the earlier chat")
    p.add_argument("--base", default="HEAD", help="the commit or branch to start from")
    add(runs, "List runs, newest first").add_argument("--limit", type=int, default=20)
    for action, text in ((diff, "Show what an agent changed"), (accept, "Keep the changes you looked at, as one commit on a new branch"),
                         (reject, "Throw an agent's changes away")):
        p = add(action, text)
        p.add_argument("id", nargs="?", help="from harness runs. Not needed when only one is waiting")
        if action is accept:
            p.add_argument("-m", "--message", required=True)
            p.add_argument("--branch")
    p = add(box, "Set up a box for agents to run in. This may download programs")
    p.add_argument("kind", choices=BOXES, help="; ".join(f"{kind}: {text}" for kind, text in BOXES.items()))
    p.add_argument("--url", help="your model server's address, for the local box")
    p.add_argument("--tools", default="none", help="extra programs for the box, such as pack:coding (see ezbx tools list)")
    add(sign_in, "Sign in to an agent inside its box", "sign-in").add_argument("kind", nargs="?", choices=SIGN_IN, default="claude")
    add(usage, "Show how much of each plan is used")
    add(pause, "Stop every running agent and start nothing new")
    add(resume, "Allow runs again")
    return top


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = parser().parse_args(argv)
    try:
        store = Store(home())
        return args.action(args, store, Workspaces(store)) or 0
    except (HarnessError, ValueError) as error:
        print(plain(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
