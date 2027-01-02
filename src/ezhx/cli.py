"""The harness command."""

import argparse
import subprocess
import sys
from datetime import datetime

from . import __version__, github, tools
from .choices import LEVELS
from .core.model import ABILITIES, HarnessError
from .core.store import Store, default_home
from .engine import AGENTS, Engine
from .link import connect as serve_app
from .privacy import claude_env
from .process import child_env, find
from .providers import PROVIDERS
from .runtime.ezbx import BOXES, NETWORK_MODES, SIGN_IN, Box, program, set_up_boxes
from .terminal import TerminalApprover, plain, show
from .workspace import Workspaces, check_git


def when(stamp):
    return datetime.fromisoformat(stamp).astimezone().strftime("%a %b %d, %H:%M") if stamp else "unknown"


def pick(work, wanted):
    """One open workspace, from the end of its ID. With no ID, the only one that is open."""
    found = [r for r in work.all() if r["state"] == "open" and r["id"].endswith(wanted or "")]
    if len(found) != 1:
        raise HarnessError("Nothing is waiting for you." if not found and not wanted else "No open workspace has that ID." if not found
                           else "More than one is open. Add an ID from: ezhx runs")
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
        print(f'\nKeep it:    ezhx accept {short} -m "What changed"')
    print(f"Discard it: ezhx reject {short}")


def installations(args, store, work):
    import json
    from .maintenance import inventory, manage
    if args.action_name == "list":
        data = inventory(store, args.check, probe_versions=args.probe_versions)
    else:
        cats = [c.strip() for c in args.categories.split(",") if c.strip()] if args.categories else None
        data = manage(store, args.provider, args.action_name, args.confirm, args.plan_id, args.label,
                      target=args.target, categories=cats)
    print(json.dumps(data, indent=2))


def doctor(args, store, work):
    print(f"ezhx {__version__}, files in {store.home}")
    try:
        print(f"Git: {check_git()}")
        good = True
    except HarnessError as error:
        print(plain(error))
        good = False
    if store.paused:
        print("Paused. Nothing will start until: ezhx resume")
    for name, provider in PROVIDERS.items():
        try:
            found = provider().check()
            print(f"{found['name']} {found['version']}: signed in with {plain(found['plan'])}")
            if found["newer_than_tested"]:
                print("  Newer than the version I tested, so watch the first run closely.")
            print(f"  Models: {plain(', '.join(found['models']))}")
        except HarnessError as error:
            good = good and (name != "claude" or Box(store, "claude").is_set_up)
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
    into = pick(work, args.into) if args.into else None
    engine = Engine(store)
    if args.trust_personal and args.preset != "native":
        raise HarnessError("Use --trust-personal with --preset native and --no-box.")
    if args.workforce and not args.trust_personal:
        raise HarnessError("Use --workforce with --trust-personal --preset native --no-box.")
    abilities = {name for name in ABILITIES if name != "native" and getattr(args, name)}
    servers = None
    if args.preset is not None:
        selected = tools.preset(store, args.preset)
        servers = selected["servers"]
        abilities &= {"search", "helpers"}
        abilities.update(key for key in selected["abilities"] if key in ("native", "search", "helpers") or getattr(args, key))
        if (servers is None or servers) and args.tools:
            abilities.add("tools")
        if args.provider == "local" and not args.search and "search" in abilities:
            print("Skipping native web search for the local model.")
            abilities.remove("search")
    run_id, record = engine.run(args.provider, args.prompt, args.repo, TerminalApprover(engine.outside(args.no_box, into)), write=args.write, model=args.model, effort=args.effort, base=args.base,
                                       into=into, no_box=args.no_box, light=args.light_sandbox, abilities=abilities, servers=servers, trust_agent=args.provider if args.trust_personal else None, workforce=args.workforce, show=show, notice=print)
    if record:
        show_changes(work, record["id"])
    elif args.write:
        print("\nNothing was changed.")
    return 0 if store.run(run_id)["status"] == "done" else 1


def connect(args, store, work):
    serve_app(store)


def box(args, store, work):
    chosen = Box(store, args.kind)
    chosen.set_up(args.url, args.tools, allow=args.allow, readonly=args.readonly, network=args.network)
    print(f"The {args.kind} box is ready.")
    if args.kind in SIGN_IN:
        print(f"Sign in inside it once: ezhx sign-in {args.kind}")


def box_config(args, store, work):
    chosen = Box(store, args.kind)
    if args.show:
        info = chosen.net_status() if chosen.is_set_up else {"recentlyBlocked": []}
        saved = chosen.settings()
        print(f"{args.kind} box ({chosen.name}):")
        print(f"  network:  {saved['network']}")
        print(f"  allow:    {', '.join(saved['allow']) or 'none (built-in maker domains only)'}")
        print(f"  readonly: {', '.join(saved['readonly']) or 'none'}")
        print(f"  tools:    {', '.join(saved['tools']) or 'none'}")
        if info["recentlyBlocked"]:
            hosts = ", ".join(str(b.get("host") or b) for b in info["recentlyBlocked"])
            print(f"  blocked:  {hosts}")
        return
    if args.clear_allow and (args.allow is not None or args.add_allow or args.remove_allow):
        raise HarnessError("--clear-allow can't be used with --allow, --add-allow or --remove-allow.")
    if args.clear_readonly and args.readonly is not None:
        raise HarnessError("--clear-readonly can't be used with --readonly.")
    allow = [] if args.clear_allow else args.allow
    readonly = [] if args.clear_readonly else args.readonly
    updated = chosen.configure(allow=allow, add_allow=args.add_allow, remove_allow=args.remove_allow,
                               readonly=readonly, tools=args.tools, network=args.network)
    print(f"Updated {args.kind} box settings (your sign-in is kept).")
    print(f"  network:  {updated['network']}")
    print(f"  allow:    {', '.join(updated['allow']) or 'none'}")
    print(f"  readonly: {', '.join(updated['readonly']) or 'none'}")
    print(f"  tools:    {', '.join(updated['tools']) or 'none'}")
    if args.tools is not None:
        print(f"Run ezhx box {args.kind} to rebuild the box with the new tools.")


def sign_in(args, store, work):
    if args.no_box:
        with Box(store, args.kind).hold():
            exe = find(args.kind)
            if not exe:
                raise HarnessError(f"{args.kind} CLI isn't installed on Windows. Install it first in Settings -> Agent installations.")
            # You type into the provider CLI directly, so ezhx never sees the sign-in.
            env = child_env()
            if args.kind == "claude":
                env.update(claude_env())
            return subprocess.run([exe, *SIGN_IN[args.kind]], env=env).returncode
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
        raise HarnessError(f"Look at the changes first: ezhx diff {record['id'][-8:]}")
    done = work.accept(record["id"], record["seen"], args.message, args.branch)
    if record.get("kind") == "workarea":
        print(f"Applied changes to {done['repo']}.")
    else:
        print(f"Added {done['commit'][:12]} on the new branch {done['branch']}. Nothing was merged or pushed.")


def pull(args, store, work):
    found = [r for r in work.all() if r["state"] == "accepted" and r["id"].endswith(args.id)]
    if len(found) != 1:
        raise HarnessError("Give the ID of one change you kept, from: ezhx runs")
    seen = github.preview(work, found[0]["id"])
    print(f"To:      {seen['repository']} ({'private' if seen['private'] else 'PUBLIC'}), as {seen['account']}\nBranch:  {plain(seen['branch'])}, for {plain(seen['base'])}\nCommits:")
    for each in seen["commits"]:
        print(f"  {each['id']} {plain(each['title'])} ({plain(each['author'])})")
    for each in seen["warnings"]:
        print(f"Note:    {plain(each)}")
    if seen["problems"]:
        raise HarnessError("These need fixing first: " + "; ".join(seen["problems"]))
    title = args.title or seen["title"]
    print(f"Title:   {plain(title)}")
    try:
        if input("Push this and open a draft pull request? Type yes: ").strip().casefold() != "yes":
            print("Nothing was sent.")
            return 1
    except EOFError:
        print("Nothing was sent.")
        return 1
    done = github.send(work, found[0]["id"], seen, title, args.body if args.body is not None else seen["body"])
    print(f"{'Draft pull request' if done['new'] else 'Added to the pull request that was already open'}: {done['url']}")


def reject(args, store, work):
    done = work.reject(pick(work, args.id))
    print("Discarded." if done["cleaned"] else "Discarded. Some files are still in use, so the folder will be removed later.")


def pause(args, store, work):
    Engine(store).pause()
    print("Paused. Running agents stop within a second or so, and nothing new starts.")


def resume(args, store, work):
    store.resume()
    print("Resumed.")


def workforce_cmd(args, store, work):
    from .workforce.cli import main as wf_main
    return wf_main(args.workforce_args)


def parser():
    top = argparse.ArgumentParser(prog="ezhx", description="Run coding agents on your own plans, and keep only the changes you approve.")
    top.add_argument("--version", action="version", version=__version__)
    commands = top.add_subparsers(dest="command", required=True)

    def add(action, text, name=None):
        p = commands.add_parser(name or action.__name__, help=text, description=text)
        p.set_defaults(action=action)
        return p

    p = add(installations, "Inspect and manage private CLIs and boxes")
    p.add_argument("action_name", nargs="?", default="list",
                   choices=["list", "inspect", "verify", "name", "stop", "rebuild", "update", "repair",
                            "reinstall", "home", "builds", "remove", "install", "uninstall",
                            "cleanup_preview", "cleanup_apply"])
    p.add_argument("provider", nargs="?", choices=["claude", "codex", "agy", "local"])
    p.add_argument("--check", action="store_true", help="Check upstream releases")
    p.add_argument("--probe-versions", action="store_true", help="Probe running Docker boxes for live versions")
    p.add_argument("--target", default="", choices=["", "windows", "docker", "both"])
    p.add_argument("--categories", default="", help="Comma-separated cleanup categories")
    p.add_argument("--label", default="")
    p.add_argument("--confirm", default="")
    p.add_argument("--plan-id", default="")
    add(doctor, "Check what is installed and signed in")
    p = add(run, "Give an agent something to do in its own copy of a project")
    p.add_argument("provider", choices=AGENTS)
    p.add_argument("--no-box", action="store_true", help="run it on this computer, in a copy of the project but with no wall around it")
    p.add_argument("--trust-personal", action="store_true", help="with --no-box --preset native, allow this agent's personal integrations and hooks outside ezhx approvals")
    p.add_argument("--workforce", action="store_true", help="with --trust-personal, enable assigned Workforce GitHub App identities instead of plain commits under your account")
    p.add_argument("--light-sandbox", action="store_true", help="with codex --no-box on Windows: let it run programs in your user folder, with weaker protection")
    p.add_argument("prompt")
    p.add_argument("--write", action="store_true", help="let it suggest edits. Without this it can only read")
    p.add_argument("--model", help="a model from ezhx doctor")
    p.add_argument("--effort", choices=LEVELS, help="how hard it thinks. What a model has differs, and ultracode is only for Claude")
    where = p.add_mutually_exclusive_group()
    where.add_argument("--repo", default=".", help="the project (default: this folder)")
    where.add_argument("--in", dest="into", metavar="ID", help="carry on in a copy that is waiting for you")
    p.add_argument("--search", action="store_true", help="let it search the web")
    p.add_argument("--helpers", action="store_true", help="let it start helper agents, which use up a plan faster")
    p.add_argument("--preset", help="use native, development, research, none or a saved tool preset")
    p.add_argument("--no-tools", dest="tools", action="store_false", help="leave out the connected tools chosen for this project")
    p.add_argument("--no-skills", dest="skills", action="store_false", help="leave out your skills and the project's")
    p.add_argument("--no-memory", dest="memory", action="store_false", help="don't let it read its own past conversations about this project")
    p.add_argument("--base", default="HEAD", help="the commit or branch to start from")
    add(runs, "List runs, newest first").add_argument("--limit", type=int, default=20)
    for action, text in ((diff, "Show what an agent changed"), (accept, "Keep the changes you looked at, as one commit on a new branch"),
                         (reject, "Throw an agent's changes away")):
        p = add(action, text)
        p.add_argument("id", nargs="?", help="from ezhx runs. Not needed when only one is waiting")
        if action is accept:
            p.add_argument("-m", "--message", default="")
            p.add_argument("--branch")
    p = add(pull, "Send a change you kept to GitHub, as a draft pull request. It shows you everything first")
    p.add_argument("id", help="from ezhx runs")
    p.add_argument("--title")
    p.add_argument("--body")
    p = add(box, "Set up a box for agents to run in. This may download programs")
    p.add_argument("kind", choices=BOXES, help="; ".join(f"{kind}: {text}" for kind, text in BOXES.items()))
    p.add_argument("--url", help="your model server's address, for the local box")
    p.add_argument("--tools", default=None, help="extra programs for the box, such as pack:coding (see ezbx tools list)")
    p.add_argument("--network", choices=NETWORK_MODES, help="network mode (default: allow for plan boxes, off for local)")
    p.add_argument("--allow", action="append", default=None, metavar="HOST", help="extra host allowed in allow mode (repeatable)")
    p.add_argument("--readonly", action="append", default=None, metavar="PATH", help="folder or file the box may read only (repeatable)")
    p = add(box_config, "View or change a box's approved folders, files, network hosts and tools", "box-config")
    p.add_argument("kind", choices=BOXES)
    p.add_argument("--show", action="store_true", help="show saved settings and recently blocked hosts")
    p.add_argument("--network", choices=NETWORK_MODES)
    p.add_argument("--allow", action="append", default=None, metavar="HOST", help="replace the extra allowlist (repeatable)")
    p.add_argument("--add-allow", action="append", default=[], metavar="HOST", help="add a host to the allowlist (repeatable)")
    p.add_argument("--remove-allow", action="append", default=[], metavar="HOST", help="remove a host from the allowlist (repeatable)")
    p.add_argument("--clear-allow", action="store_true")
    p.add_argument("--readonly", action="append", default=None, metavar="PATH", help="replace read-only folders and files (repeatable)")
    p.add_argument("--clear-readonly", action="store_true")
    p.add_argument("--tools", help="comma-separated tool packs or tools, or none")
    p = add(sign_in, "Sign in to an agent inside its box or on Windows", "sign-in")
    p.add_argument("kind", nargs="?", choices=SIGN_IN, default="claude")
    p.add_argument("--no-box", action="store_true", help="Sign in to the standalone Windows CLI instead of the Docker box")
    add(usage, "Show how much of each plan is used")
    add(connect, "Used by the desktop app. It talks to the engine through this")
    add(pause, "Stop every running agent and start nothing new")
    add(resume, "Allow runs again")
    wf = add(workforce_cmd, "Run GitHub App, team queue, audit and companion commands", "workforce")
    wf.add_argument("workforce_args", nargs=argparse.REMAINDER)
    return top


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    raw = sys.argv[1:] if argv is None else list(argv)
    if raw[:1] == ["workforce"]:
        from .workforce.cli import main as wf_main
        return wf_main(raw[1:])
    args = parser().parse_args(argv)
    try:
        store = Store(default_home())
        return args.action(args, store, Workspaces(store)) or 0
    except (HarnessError, ValueError) as error:
        print(plain(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
