"""The desktop app's connection to the engine: one line of JSON at a time, over the pipe it was started with.

The app sends {"id", "method", "params"} and gets {"id", "result"} or {"id", "error"}. News arrives as
{"event", ...}. Nothing listens on the network. When the pipe closes, every run is stopped.
"""

import json
import os
import queue
import re
import sys
import threading
import time

from pathlib import Path

from . import __version__, archive, billing, files, github, history, lounge, skills, tools, workforce_bridge
from .console import Console
from .core.model import Decision, HarnessError
from .core.store import put, read
from .engine import AGENTS, Engine
from .process import stop_tree
from .providers import PROVIDERS
from .providers.here import workforce_available
from .runtime.ezbx import BOXES, Box, GatewayWatch, servers
from .terminal import Remembered, covered
from .workspace import discover_git_repos, git, is_git_repo, validate_workarea

CLOSING_SECONDS = 30
LOCAL = re.compile(r"http://(127\.0\.0\.1|localhost):\d{2,5}")
REPLY_SECONDS = 5


class Asker:
    """Waits for the app's answer to each question."""

    def __init__(self):
        self._answers, self._open, self._memory, self._lock = queue.Queue(), None, Remembered(), threading.Lock()

    @property
    def careful(self):
        # outside a box, a yes to everything covers only edits, which stay in the copy
        return self._memory.careful

    @careful.setter
    def careful(self, value):
        self._memory.careful = value

    def ask(self, event):
        with self._lock:
            if self._memory.allows(event):
                return Decision(True)
            self._open = event.data["id"], event.data.get("each"), covered(event, self.careful)
        return self._answers.get()

    def answer(self, request_id, decision, rest):
        with self._lock:
            if self._open is None or self._open[0] != request_id:
                raise HarnessError("That question isn't open any more.")
            (_, each, covers), self._open = self._open, None
            self._memory.remember(each, covers, decision.allow, rest)
        self._answers.put(decision)

    def give_up(self):
        with self._lock:
            self._open = None
        self._answers.put(Decision(False))


class Live:
    def __init__(self):
        self.stop, self.asker, self.thread, self.run_id = threading.Event(), Asker(), None, None
        self.box = self.workspace = None


class Link:
    def __init__(self, store, incoming, outgoing):
        self.store, self.engine, self._in, self._out = store, Engine(store), incoming, outgoing
        self._writing, self._lock, self._live, self._count, self._asked = threading.Lock(), threading.Lock(), {}, 0, []
        self._methods = {name: getattr(self, f"do_{name}") for name in
                         ("hello", "state", "events", "start", "answer", "stop", "review", "accept", "reject", "usage", "check", "pause", "resume",
                          "add_project", "remove_project", "add_workarea", "remove_workarea", "files", "read", "terminal_open", "terminal_type", "terminal_resize", "terminal_close",
                          "installations", "maintain", "box_set_up", "box_configure", "box_check", "net_status", "net_mode", "net_allow", "net_remove", "net_watch", "net_unwatch", "servers", "skills", "add_skill", "remove_skill",
                          "tools", "personal_tools", "add_tools", "remove_tools", "choose_tools", "save_preset", "remove_preset", "github_look", "github_send", "open_history",
                          "lounge", "lounge_look", "lounge_start", "lounge_answer", "lounge_again", "lounge_stop", "lounge_close", "lounge_helper", "billing", "set_billing",
                          "workforce_status", "workforce_config", "workforce_action",
                          "archive", "archive_put", "archive_back", "archive_older", "archive_delete", "archive_days")}
        self._builds, self._sending, self._expired = {}, threading.Lock(), time.monotonic() - 3600
        self._meeting = None  # one at a time, since each agent has one box
        self._consoles, self._net_watches, self._net_lock, self._looking = {}, {}, threading.Lock(), threading.RLock()  # one look at the changes at a time, since each stops the box first

    # The pipe --------------------------------------------------------------------
    def _send(self, **message):
        with self._writing:
            try:
                self._out.write(json.dumps(message) + "\n")
                self._out.flush()
            except (OSError, ValueError):
                pass  # the app has gone. serve() is about to notice

    def serve(self):
        self.store.recover()
        self.engine.work.tidy()
        lounge.recover(self.store)
        self._expire()
        try:
            history.sync(self.store, self.engine.work)
        except (OSError, HarnessError):
            pass  # the logs are what counts, and the app still has them
        try:
            for line in self._in:
                asked = None
                try:
                    asked = json.loads(line)
                    request_id, method = asked["id"], self._methods[asked["method"]]
                    given = asked.get("params") or {}
                    if not isinstance(given, dict):
                        raise TypeError
                except (ValueError, KeyError, TypeError):
                    self._send(id=asked.get("id") if isinstance(asked, dict) else None, error="That request wasn't understood.")
                    continue
                if asked["method"] == "terminal_type":
                    self._do(request_id, method, given)  # keys have to stay in order
                    continue
                asking = threading.Thread(target=self._do, args=(request_id, method, given), daemon=True)
                asking.start()
                self._asked = [*(each for each in self._asked if each.is_alive()), asking]
        finally:
            self.close()

    def _do(self, request_id, method, given):
        try:
            result = method(**given)
            self._send(id=request_id, result=result)
            if method == self.do_start:
                with self._lock:
                    live = self._live.get(result["ticket"])
                if live and live.thread:
                    live.thread.start()
        except HarnessError as error:
            self._send(id=request_id, error=str(error))
        except Exception as error:  # its text could hold anything, so only its type is passed on
            self._send(id=request_id, error=f"Something went wrong ({type(error).__name__}).")

    def close(self):
        self._stop_builds()
        for each in self._asked:
            each.join(REPLY_SECONDS)  # let a request that just arrived finish
        with self._lock:
            live = list(self._live.values())
        for each in live:
            self._end(each)
        meeting = self._meeting
        if meeting and meeting.thread:
            meeting.give_up()
            meeting.thread.join(CLOSING_SECONDS)
        for each in live:
            if each.thread and each.thread.is_alive():
                each.thread.join(CLOSING_SECONDS)
        self._close_consoles()
        self._stop_net_watches()

    # Looking -----------------------------------------------------------------------
    def do_hello(self):
        return {"version": __version__, "agents": AGENTS, "home": str(self.store.home)}

    def do_state(self):
        """Everything the sidebar shows."""
        records = {record["tree"]: record for record in self.engine.work.all()}
        with self._lock:
            tickets = {each.run_id: ticket for ticket, each in self._live.items() if each.run_id}
        self._expire()
        away = archive.listed(self.store)["chats"]
        runs, talks = [], lounge.run_ids(self.store)
        for each in self.store.runs():
            if each["id"] in talks:
                continue  # the lounge shows these
            record = records.get(each["workspace"]) or {}
            runs.append({name: each[name] for name in ("id", "provider", "mode", "prompt", "status", "detail", "started", "ended")}
                        | {"ticket": tickets.get(each["id"]), "project": record.get("repo"), "workspace": record.get("id"), "changes": record.get("state"), "box": record.get("box"), "here": bool(record.get("here")),
                           "workspaceKind": record.get("kind") or "project", "applied": record.get("applied"),
                           "branch": record.get("branch"), "pull": record.get("pull"), "workforce": record.get("workforce"), "archived": away.get(record.get("id") or each["id"])})
        workareas = self._workarea_details()
        return {"paused": self.store.paused, "projects": self._all_projects(workareas), "manualProjects": self._projects(),
                "workareas": workareas, "targets": self._all_targets(workareas),
                "runs": runs, "boxes": {kind: Box(self.store, kind).is_set_up for kind in BOXES},
                "boxSettings": {kind: Box(self.store, kind).settings() for kind in BOXES},
                "workforceAvailable": workforce_available()}

    # The archive -------------------------------------------------------------------
    def _expire(self):
        """Delete what has been archived long enough, at most once an hour."""
        with self._lock:
            if time.monotonic() - self._expired >= 3600:
                self._expired = time.monotonic()
                try:
                    archive.expire(self.store, self.engine.work)
                except (HarnessError, OSError):
                    pass  # it tries again in an hour

    def do_archive(self):
        return {"days": archive.listed(self.store)["days"], "older": len(archive.older(self.store, self.engine.work))}

    def do_archive_put(self, keys):
        with self._lock:
            return archive.away(self.store, self.engine.work, [str(key) for key in keys])

    def do_archive_back(self, keys):
        with self._lock:
            archive.back(self.store, {str(key) for key in keys})

    def do_archive_older(self):
        with self._lock:
            return archive.away(self.store, self.engine.work, archive.older(self.store, self.engine.work))

    def do_archive_delete(self, keys):
        with self._lock:
            return archive.delete(self.store, self.engine.work, [str(key) for key in keys])

    def do_archive_days(self, days=None, sure=False):
        """Set the timer. If that would delete some at once, it says how many first."""
        archive.check_days(days)
        with self._lock:
            waiting = len(archive.due(self.store, days))
            if waiting and sure is not True:
                return {"due": waiting}
            archive.set_days(self.store, days)
            return {"due": 0, "deleted": archive.expire(self.store, self.engine.work)}

    def do_events(self, run):
        return self.store.events(run)

    def do_review(self, workspace):
        with self._looking:
            self._close_consoles(self._record(workspace).get("box"))
            found = self.engine.work.review(workspace)
        return {"snapshot": found.snapshot, "files": found.files, "diff": found.diff, "problems": found.problems, "ignored": found.ignored}

    def _record(self, workspace):
        return self.engine.work.get(workspace)

    def _place(self, project, workspace):
        """What to look at: an agent's copy that is still there, one commit of a Git project, or a non-Git work area."""
        if workspace:
            record = self._record(workspace)
            if record["state"] == "open":
                return (record, None, None)
            if record.get("kind") == "workarea":
                return (None, record["repo"], None)
            return (None, record["repo"], record.get("commit") or record["base"])
        if not self._valid_target(project):
            raise HarnessError("Add that project or work area first.")
        return (None, project, "HEAD" if is_git_repo(project) else None)

    def do_files(self, project=None, workspace=None):
        record, repo, commit = self._place(project, workspace)
        return files.in_copy(self.engine.work, record) if record else files.listed(repo, commit)

    def do_read(self, path, project=None, workspace=None):
        record, repo, commit = self._place(project, workspace)
        if record and os.name == "nt" and record.get("box"):
            with self._lock:
                active = any(each.box == record["box"] for each in self._live.values())
            if active:
                return {"note": "Wait until the agent finishes before opening files from its copy."}
        return files.read_copy(record, path) if record else files.read_commit(repo, commit, path)

    def do_usage(self, agent):
        return PROVIDERS[agent]().usage() if agent in PROVIDERS else None

    def do_check(self, agent):
        return PROVIDERS[agent]().check() if agent in PROVIDERS else None

    def do_billing(self):
        return billing.listed(self.store)

    def do_set_billing(self, agent, day=None, every="month"):
        with self._lock:
            return billing.choose(self.store, agent, day, every)

    # Projects ------------------------------------------------------------------------
    def _projects(self):
        try:
            found = json.loads(read(self.store.home / "projects.json"))
            return [str(path) for path in found]
        except (OSError, ValueError, TypeError):
            return []

    def _save_projects(self, paths):
        put(self.store.home / "projects.json", json.dumps(paths))
        return paths

    def do_add_project(self, path):
        top = git("-C", path, "rev-parse", "--show-toplevel")
        with self._lock:
            return self._save_projects([*dict.fromkeys([*self._projects(), top])])

    def do_remove_project(self, path):
        """Take it off the list. The project itself isn't touched."""
        with self._lock:
            return self._save_projects([each for each in self._projects() if each != path])

    # Work areas ----------------------------------------------------------------------
    def _workareas(self):
        try:
            found = json.loads(read(self.store.home / "workareas.json"))
            return [str(path) for path in found]
        except (OSError, ValueError, TypeError):
            return []

    def _save_workareas(self, paths):
        put(self.store.home / "workareas.json", json.dumps(paths))
        return paths

    def _workarea_details(self):
        details = []
        for wa in self._workareas():
            is_git = Path(wa).is_dir() and is_git_repo(wa)
            found = [wa] if is_git else (discover_git_repos(wa) if Path(wa).is_dir() else [])
            details.append({"path": wa, "projects": found, "isGit": is_git})
        return details

    def _all_projects(self, workareas=None):
        details = self._workarea_details() if workareas is None else workareas
        found = list(self._projects())
        for each in details:
            found.extend(each["projects"])
        return list(dict.fromkeys(found))

    def _all_targets(self, workareas=None):
        details = self._workarea_details() if workareas is None else workareas
        parent_of = {}
        targets = []
        seen = set()
        for each in details:
            for proj in each["projects"]:
                parent_of.setdefault(proj, each["path"])
            if not each["isGit"] and each["path"] not in seen:
                targets.append({"path": each["path"], "kind": "workarea", "workarea": None})
                seen.add(each["path"])
        for proj in self._all_projects(details):
            if proj not in seen:
                targets.append({"path": proj, "kind": "project", "workarea": parent_of.get(proj)})
                seen.add(proj)
        return targets

    def _valid_target(self, target):
        if not target:
            return False
        workareas = self._workarea_details()
        return target in self._all_projects(workareas) or target in {each["path"] for each in workareas}

    def do_add_workarea(self, path):
        chosen = str(validate_workarea(path))
        with self._lock:
            return self._save_workareas([*dict.fromkeys([*self._workareas(), chosen])])

    def do_remove_workarea(self, path):
        """Take it off the list. The folder itself isn't touched."""
        with self._lock:
            return self._save_workareas([each for each in self._workareas() if each != path])

    # Skills ----------------------------------------------------------------------------
    def do_skills(self):
        return skills.listed(self.store)

    def do_add_skill(self, path):
        return skills.add(self.store, path)

    def do_remove_skill(self, name):
        return skills.remove(self.store, name)

    # History ----------------------------------------------------------------------------
    def do_open_history(self, project, agent):
        history.show(self.store, self.engine.work, project, agent)

    # GitHub -----------------------------------------------------------------------------
    def do_github_look(self, workspace, workforce=False):
        record = self._record(workspace)
        if record.get("workforce") or workforce is True:
            return workforce_bridge.preview_pull(self.store, self.engine.work, workspace)
        return github.preview(self.engine.work, workspace)

    def do_github_send(self, workspace, seen, title, body="", workforce=False):
        with self._sending:  # a second press waits, then finds the first one's pull request
            record = self._record(workspace)
            if record.get("workforce") or workforce is True:
                return workforce_bridge.send_pull(self.store, self.engine.work, workspace, seen if isinstance(seen, dict) else {}, title, body)
            return github.send(self.engine.work, workspace, seen if isinstance(seen, dict) else {}, title, body)

    # Optional Workforce panel -----------------------------------------------------------
    def do_workforce_status(self, project=None):
        return workforce_bridge.status(self.store, project)

    def do_workforce_config(self, home=None):
        with self._lock:
            return {"home": workforce_bridge.set_home(self.store, home)}

    def do_workforce_action(self, kind, project=None, agent=None, task=None, to=None, allow=None, target=None, hours=None, item=None):
        return workforce_bridge.action(
            self.store, kind, project=project, agent=agent, task=task, to=to,
            allow=allow, target=target, hours=hours, item=item,
        )

    # The lounge -------------------------------------------------------------------------
    def _talking(self):
        return self._meeting if self._meeting and self._meeting.now and self._meeting.now["state"] == "talking" else None

    def do_lounge(self):
        now = self._talking()
        return [now.shown() if now and now.now["id"] == each["id"] else each for each in lounge.listed(self.store)]

    def do_lounge_look(self, project):
        if project not in self._all_projects():
            raise HarnessError("Add that project first.")
        return lounge.look(self.store, project)

    def do_lounge_helper(self, command=None):
        """The program that posts as the agents' own accounts. Give one to change it."""
        return {"command": lounge.helper(self.store) if command is None else lounge.set_helper(self.store, command)}

    def _meet(self, begin, rounds):
        with self._sending:
            if self.store.paused:
                raise HarnessError("ezhx is paused. Resume it first.")
            if self._talking():
                raise HarnessError("Another meeting is still going. Wait for it, or stop it first.")
            meeting = lounge.Meeting(self.engine, lambda: self._send(event="lounge"), self._make_room)
            begin(meeting)
            self._meeting = meeting
            meeting.begin(rounds)
            return {"id": meeting.now["id"]}

    def _make_room(self, agent):
        with self._looking:
            self._close_consoles(agent)

    def do_lounge_start(self, project, topic, words, agents, names=None, seen=None, no_box=False, local=False):
        if project not in self._all_projects():
            raise HarnessError("Add that project first.")
        if not isinstance(agents, list) or not all(isinstance(each, str) for each in agents) or not isinstance(names or {}, dict) or not isinstance(seen or {}, dict):
            raise HarnessError("That request wasn't understood.")
        return self._meet(lambda meeting: meeting.open(project, topic, words, agents, names, seen, no_box is True, local is True), lounge.ROUNDS)

    def _kept(self, meeting, *states):
        found = next((each for each in lounge.listed(self.store) if each["id"] == meeting), None)
        if not found or found["state"] not in states:
            raise HarnessError("That meeting isn't open.")
        return found

    def do_lounge_again(self, meeting, reply=""):
        """One more round, after you answered on GitHub or it was cut off."""
        kept = self._kept(meeting, "open", "stopped")
        return self._meet(lambda new: new.again(kept, reply), 1)

    def do_lounge_answer(self, meeting, request, allow, rest=False):
        now = self._talking()
        if not now or now.now["id"] != meeting:
            raise HarnessError("That question isn't open any more.")
        now.answer(request, allow, rest)

    def do_lounge_stop(self, meeting):
        now = self._talking()
        if now and now.now["id"] == meeting:
            now.give_up()

    def do_lounge_close(self, meeting):
        lounge.close(self.store, self._kept(meeting, "open", "stopped"))

    # Connected tools --------------------------------------------------------------------
    def do_tools(self):
        return {**tools.listed(self.store), "starters": tools.STARTERS}

    def do_personal_tools(self):
        return tools.personal_tools()

    def do_add_tools(self, name, where, variable=None, key=None):
        with self._lock:
            return tools.add(self.store, name, where, variable, key)

    def do_remove_tools(self, name):
        with self._lock:
            return tools.remove(self.store, name)

    def do_save_preset(self, name, abilities, servers):
        with self._lock:
            return tools.save_preset(self.store, name, abilities, servers)

    def do_remove_preset(self, name):
        with self._lock:
            return tools.remove_preset(self.store, name)

    def do_choose_tools(self, project, name, on):
        if not self._valid_target(project):
            raise HarnessError("Add that project or work area first.")
        with self._lock:
            return tools.choose(self.store, project, name, on)

    # Running ---------------------------------------------------------------------------
    def do_start(self, agent, prompt, project=None, write=False, model=None, into=None, images=(), abilities=(), no_box=False, light=False, effort=None, servers=None, trust_agent=None, workforce=False):
        """Begin a run and return a ticket for it at once, because starting a box takes a few seconds."""
        if not into and not self._valid_target(project):
            raise HarnessError("Add that project or work area first.")
        pictures = files.images_from(list(images))
        if not isinstance(abilities, (list, tuple)) or not all(isinstance(each, str) for each in abilities):
            raise HarnessError("Unknown ability.")
        if servers is not None and (not isinstance(servers, list) or not all(isinstance(s, str) for s in servers)):
            raise HarnessError("Invalid connected tools selection.")
        live = Live()
        no_box = no_box is True
        live.asker.careful = self.engine.outside(no_box, into)
        with self._lock:
            if into:
                archive.back(self.store, {str(into)})  # you went on with it, so it isn't put away any more
            self._count += 1
            ticket = f"t{self._count}"
            live.thread = threading.Thread(target=self._run, args=(ticket, live, agent, prompt, project, write is True, model, into, pictures, abilities, no_box, light is True, effort, servers, trust_agent, workforce is True), daemon=True)
            self._live[ticket] = live
        return {"ticket": ticket}

    def _run(self, ticket, live, agent, prompt, project, write, model, into, images, abilities, no_box, light, effort, servers, trust_agent, workforce):
        def began(run_id, record):
            live.run_id, live.box, live.workspace = run_id, record.get("box"), record["id"]
            self._send(event="began", ticket=ticket, run=run_id, workspace=record["id"])

        last_delta = 0.0

        def show(event):
            nonlocal last_delta
            if event.kind == "text_delta":
                now = time.monotonic()
                if now - last_delta < 0.05:
                    return
                last_delta = now
            self._send(event="run", ticket=ticket, kind=event.kind, data=event.data)

        try:
            with self._looking:  # a review that is still stopping the box goes first
                self._close_consoles(agent)  # an agent gets its box to itself when it starts
            run_id, record = self.engine.run(agent, prompt, project, live.asker, write=write, model=model, effort=effort, into=into, no_box=no_box, light=light, images=images, abilities=abilities, servers=servers, trust_agent=trust_agent, workforce=workforce, stop=live.stop, began=began,
                                             plan=lambda boxed, limits, extra: self._send(event="plan", ticket=ticket, boxed=boxed, limits=limits, extra=extra),
                                             show=show, notice=lambda text: self._send(event="notice", ticket=ticket, text=text))
            ended = {"run": run_id, "workspace": record["id"] if record else None, "status": self.store.run(run_id)["status"]}
        except HarnessError as error:
            ended = {"run": live.run_id, "workspace": None, "status": "failed", "error": str(error)}
        except Exception as error:
            ended = {"run": live.run_id, "workspace": None, "status": "failed", "error": f"Something went wrong ({type(error).__name__})."}
        with self._lock:
            self._live.pop(ticket, None)
        self._send(event="finished", ticket=ticket, **ended)

    def _find(self, ticket):
        with self._lock:
            live = self._live.get(ticket)
        if not live:
            raise HarnessError("That run has already ended.")
        return live

    def do_answer(self, ticket, request, allow, note="", rest=False):
        self._find(ticket).asker.answer(request, Decision(allow is True, str(note)), rest is True)

    @staticmethod
    def _end(live):
        live.stop.set()
        live.asker.give_up()

    def do_stop(self, ticket):
        self._end(self._find(ticket))

    def do_accept(self, workspace, snapshot, message="", branch=None, workforce=False):
        with self._looking:
            record = self._record(workspace)
            self._close_consoles(record.get("box"))
            if record.get("kind") == "workarea":
                if workforce is True:
                    raise HarnessError("Workforce agent identities need a Git project, not a non-Git work area.")
                done = self.engine.work.accept(workspace, snapshot, message, branch)
                return {"kind": "workarea", "applied": done.get("applied", 0), "repo": done["repo"]}
            if workforce is True:
                runs = [r for r in self.store.runs() if r.get("workspace") == record.get("tree")]
                provider = runs[0]["provider"] if runs else None
                ident = workforce_bridge.accept_identity(self.store, record["repo"], provider)
                msg = workforce_bridge.format_agent_commit_message(message, ident["co_author"])
                meta = {"agent": ident["agent"], "project": ident["project"], "actor": ident["actor"]}
                done = self.engine.work.accept(
                    workspace, snapshot, msg, branch,
                    author=(ident["git_name"], ident["git_email"]),
                    branch_prefix=ident["branch_prefix"],
                    workforce_meta=meta,
                )
                return {"branch": done["branch"], "commit": done["commit"], "actor": ident["actor"]}
            done = self.engine.work.accept(workspace, snapshot, message, branch)
        return {"branch": done["branch"], "commit": done["commit"]}

    def do_reject(self, workspace):
        with self._looking:
            self._close_consoles(self._record(workspace).get("box"))
            return {"cleaned": self.engine.work.reject(workspace)["cleaned"]}

    def do_pause(self):
        with self._lock:
            live = list(self._live.values())
        self._stop_builds()
        self._close_consoles()
        self.engine.pause()
        for each in live:
            each.asker.give_up()
        if now := self._talking():
            now.give_up()

    # Terminals ----------------------------------------------------------------------------
    def do_terminal_open(self, workspace, columns, rows):
        """Open a terminal in the box that holds this copy. One at a time in each box."""
        record = self._record(workspace)
        if record["state"] != "open" or not record.get("box"):
            raise HarnessError("A terminal needs a copy that is still in a box.")
        if self.store.paused:
            raise HarnessError("The harness is paused. Resume it first.")
        with self._looking, self._lock:  # a review that is still stopping the box goes first
            if any(each.box.kind == record["box"] for each in self._consoles.values()):
                raise HarnessError("A terminal is already open in that box.")
            busy = [each for each in self._live.values() if each.box == record["box"]]
            if busy and busy[0].workspace != workspace:
                raise HarnessError("An agent is working on another copy in that box.")
            console = Console(Box(self.store, record["box"]), workspace, columns, rows,
                              lambda name, text: self._send(event="terminal", terminal=name, text=text), self._console_ended)
            self._consoles[console.id] = console
            console.start(shared=bool(busy))
        return {"terminal": console.id}

    def _console_ended(self, name, problem):
        with self._lock:
            self._consoles.pop(name, None)
        self._send(event="terminal-closed", terminal=name, problem=problem)

    def _close_consoles(self, box=None):
        with self._lock:
            found = [each for each in self._consoles.values() if box is None or each.box.kind == box]
        for each in found:
            each.close()

    def _console(self, terminal):
        with self._lock:
            console = self._consoles.get(terminal)
        if not console:
            raise HarnessError("That terminal has closed.")
        return console

    def do_terminal_type(self, terminal, text):
        self._console(terminal).type(text)

    def do_terminal_resize(self, terminal, columns, rows):
        self._console(terminal).resize(columns, rows)

    def do_terminal_close(self, terminal):
        self._console(terminal).close()

    # Boxes -----------------------------------------------------------------------------------
    def do_installations(self, online=False, daily=None, probe_versions=False):
        from .maintenance import inventory, put
        if isinstance(daily, bool):
            put(self.store.home / "update-policy.json", json.dumps({"daily": daily}))
        return inventory(self.store, online, probe_versions=probe_versions)

    def do_maintain(self, kind, action, **options):
        from .maintenance import manage
        return manage(self.store, kind, action, **options)

    def do_box_set_up(self, kind, url=None, tools=None, allow=None, readonly=None, network=None):
        """Set a box up, or again after an update. Each line of the build is sent as it comes."""
        self._free(kind)
        if url is not None and not LOCAL.fullmatch(str(url)):
            raise HarnessError("Use a model server on this computer, such as http://127.0.0.1:8080")
        started = []

        def began(process):
            started.append(process)
            with self._lock:
                self._builds[kind] = process

        try:
            Box(self.store, kind).set_up(url, tools=tools, allow=allow, readonly=readonly, network=network,
                                         said=lambda line: self._send(event="box", kind=kind, text=line), began=began)
        finally:
            if started:
                with self._lock:
                    if self._builds.get(kind) is started[0]:
                        self._builds.pop(kind, None)

    def do_box_configure(self, kind, allow=None, add_allow=(), remove_allow=(), readonly=None, tools=None, network=None):
        self._free(kind)
        return Box(self.store, kind).configure(allow=allow, add_allow=add_allow, remove_allow=remove_allow,
                                               readonly=readonly, tools=tools, network=network)

    def do_box_check(self, kind):
        self._free(kind)
        return Box(self.store, kind).problems()

    def do_net_status(self, box):
        return Box(self.store, box).net_status()

    def do_net_mode(self, box, mode):
        return Box(self.store, box).net_mode(mode)

    def do_net_allow(self, box, host):
        return Box(self.store, box).net_allow(host)

    def do_net_remove(self, box, host):
        return Box(self.store, box).net_remove(host)

    def do_net_watch(self, box, since=None):
        """Follow gateway activity events for one box, replacing any prior watcher for it."""
        target = Box(self.store, box)
        with self._net_lock:
            self._stop_net_watches(box)
            watch_holder, done = [], threading.Event()

            def ended(problem):
                done.set()
                with self._lock:
                    if watch_holder and self._net_watches.get(box) is watch_holder[0]:
                        self._net_watches.pop(box, None)
                self._send(event="network-closed", box=box, problem=problem)

            watch = GatewayWatch(target, lambda record: self._send(event="network", box=box, record=record), ended, since=since)
            watch_holder.append(watch)
            watch.start()
            with self._lock:
                if not done.is_set():
                    self._net_watches[box] = watch
        return {"watching": box}

    def do_net_unwatch(self, box=None):
        with self._net_lock:
            self._stop_net_watches(box)
        return {"watching": None}

    def _stop_net_watches(self, box=None):
        with self._lock:
            if box is None:
                found = list(self._net_watches.values())
                self._net_watches.clear()
            else:
                one = self._net_watches.pop(box, None)
                found = [one] if one else []
        for watch in found:
            watch.close()

    def do_servers(self):
        return servers(self.store)

    def _free(self, kind):
        if self.store.paused:
            raise HarnessError("The harness is paused. Resume it first.")
        self._close_consoles(kind)

    def _stop_builds(self):
        with self._lock:
            running = list(self._builds.values())
        for process in running:
            stop_tree(process)

    def do_resume(self):
        self.store.resume()


def connect(store):
    """Serve the app that started this program."""
    outgoing, sys.stdout = sys.stdout, sys.stderr  # nothing else may write into the conversation
    for stream in (sys.stdin, outgoing):
        stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    Link(store, sys.stdin, outgoing).serve()
