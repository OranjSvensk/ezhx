"""Codex, run as its own unmodified program with the ChatGPT plan it is signed in to.

In a box, its own sandbox needs powers the box takes away, so that is switched off and the box is
the boundary. On this computer (here.py) it stays on. It asks before edits and commands in both.
"""

import re
import tempfile
from contextlib import nullcontext
from datetime import datetime, timezone

from .. import __version__
from ..choices import choice
from ..core.model import Event, HarnessError, RunSpec
from ..process import Process, find
from ..runtime.ezbx import TOOLS
from .common import KEPT, LiveText, RpcTalk
from .paths import inside
from .reading import only_reads

NAME, TESTED = "Codex", (0, 172, 0)
COMMAND, EDIT = "item/commandExecution/requestApproval", "item/fileChange/requestApproval"
ASKING = {"approvalPolicy": "untrusted", "approvalsReviewer": "user"}  # ask before anything it doesn't know to be harmless
HELPING = ("collabAgentToolCall", "subAgentActivity")
PAID = "Your plan's limit ran out and paid credits began, so the run was stopped."


def switches(abilities=()):
    """Codex's own settings for each ability. Helpers and skills are partly on unless told otherwise, so each is always set.

    It can't ask before a web search, and a box can't limit one that OpenAI runs. So it gets OpenAI's
    saved copy of the web, where it can't open an address of its own choosing."""
    def flag(on):
        return "true" if on else "false"
    chosen = {"web_search": '"cached"' if "search" in abilities else '"disabled"', "features.multi_agent": "false", "features.multi_agent_v2": flag("helpers" in abilities),
              "skills.include_instructions": flag("skills" in abilities), "skills.bundled.enabled": flag("native" in abilities and "skills" in abilities)}
    if "tools" in abilities:  # the gate asks about each call, and an answer can take a while
        chosen |= {"mcp_servers.tools.url": f'"{TOOLS}"', "mcp_servers.tools.tool_timeout_sec": "86400", "mcp_servers.tools.default_tools_approval_mode": '"approve"'}
    return [part for name, value in chosen.items() for part in ("-c", f"{name}={value}")]


class Talk(RpcTalk):
    """Requests and replies with Codex's app server."""

    name = NAME

    def hello(self):
        found = self.ask("initialize", {"clientInfo": {"name": "ezhx", "title": "ezhx", "version": __version__},
                                        "capabilities": {"experimentalApi": False, "requestAttestation": False}})
        self.send(method="initialized")
        return found

    def plan(self):
        """The plan it is signed in with. Refuses anything that could be billed by use."""
        account = self.ask("account/read", {}).get("account") or {}
        if account.get("type") != "chatgpt" or not account.get("planType"):
            raise HarnessError(f"{NAME} isn't signed in with a ChatGPT plan, so this could cost extra.")
        return f"ChatGPT {str(account['planType']).title()}"


def limits_of(found):
    rows = []
    for part in (found.get("primary"), found.get("secondary")):
        if part:
            minutes, resets = part.get("windowDurationMins") or 0, part.get("resetsAt")
            rows.append({"label": "Week" if minutes >= 10000 else f"{round(minutes / 60)} hours", "used": part["usedPercent"],
                         "resets": datetime.fromtimestamp(resets, timezone.utc).isoformat() if resets else None})
    credits = found.get("credits") or {}
    return {"limits": rows, "extra": bool(credits.get("hasCredits") or credits.get("unlimited"))}


class Codex:
    id = "codex"

    def __init__(self, program=None):
        self._program = program

    def _start(self, folder=None):
        program = self._program or [find("codex")]
        if not program[0]:
            raise HarnessError(f"{NAME} isn't installed.")
        return Process([*program, *switches(), "app-server"], folder or tempfile.gettempdir())

    def ready(self):
        return nullcontext()

    def open(self, spec: RunSpec):
        raise HarnessError("Set Codex's box up first with: ezhx box codex")

    def check(self):
        """Its version, plan and models. No model is asked anything."""
        process = self._start()
        try:
            talk = Talk(process)
            version = re.search(r"/(\d+\.\d+\.\d+)", str(talk.hello().get("userAgent")))
            plan = talk.plan()
            models = [m for m in talk.ask("model/list", {}).get("data", []) if m.get("model") and not m.get("hidden")]
        finally:
            process.stop()
        numbers = tuple(map(int, version[1].split("."))) if version else ()
        return {"name": NAME, "version": version[1] if version else "unknown", "plan": plan, "newer_than_tested": not numbers or numbers > TESTED,
                "models": [m["model"] for m in models],
                "choices": [choice(m["model"], None, str(m.get("description") or ""), [each.get("reasoningEffort") for each in m.get("supportedReasoningEfforts") or []], m.get("defaultReasoningEffort")) for m in models]}

    def usage(self):
        """How much of the plan is used. No model is asked anything."""
        process = self._start()
        try:
            talk = Talk(process)
            talk.hello()
            return limits_of(talk.ask("account/rateLimits/read").get("rateLimits") or {})
        finally:
            process.stop()


class CodexSession:
    def __init__(self, process, spec):
        self._process, self._spec, self._talk = process, spec, Talk(process)
        self._confirmations = set()
        self._requests, self._items, self._thread, self._turn, self._stream = {}, {}, None, None, LiveText()

    def events(self):
        self._talk.hello()
        self._talk.plan()  # checked before the prompt is sent
        settings = {**self._settings(), **ASKING, **({"model": self._spec.model} if self._spec.model else {})}
        started = (self._talk.ask("thread/resume", {"threadId": self._spec.conversation, **settings}) if self._spec.conversation
                   else self._talk.ask("thread/start", settings))
        if any(started.get(name) != wanted for name, wanted in ASKING.items()):
            raise HarnessError(f"{NAME} didn't agree to ask before acting, so it was stopped.")
        self._thread = started["thread"]["id"]
        self._ready()
        yield Event("conversation", {"id": self._thread})
        pictures = [{"type": "image", "url": f"data:{image.kind};base64,{image.data}"} for image in self._spec.images]
        turn = self._talk.ask("turn/start", {"threadId": self._thread, "input": [*pictures, {"type": "text", "text": self._spec.prompt + self._spec.hint, "text_elements": []}],
                                             **({"effort": self._spec.effort} if self._spec.effort else {})})
        self._turn, tokens = (turn.get("turn") or {}).get("id"), {}
        for found in self._talk.news():
            method, given = found.get("method"), found.get("params") or {}
            if "id" in found and method:
                yield from self._request(found["id"], method, given)
            elif method == "item/agentMessage/delta":
                if ev := self._stream.add(given.get("delta")):
                    yield ev
            elif method == "item/started":
                yield from self._began(given.get("item") or {})
            elif method == "item/completed":
                yield from self._finished(given.get("item") or {})
            elif method == "thread/tokenUsage/updated":
                tokens = (given.get("tokenUsage") or {}).get("total") or {}
                yield Event("usage_live", {"input_tokens": tokens.get("inputTokens", 0), "output_tokens": tokens.get("outputTokens", 0),
                                           "cache_read_input_tokens": tokens.get("cachedInputTokens", 0)})
            elif method == "account/rateLimits/updated":
                now = limits_of(given.get("rateLimits") or {})
                for each in now["limits"]:
                    if each["label"] == "5 hours":
                        yield Event("plan_live", each)
                if now["extra"] and any(each["used"] >= 100 for each in now["limits"]):
                    raise HarnessError(PAID)
            elif method == "turn/completed" and given.get("threadId", self._thread) == self._thread:
                self._stream.reset()
                yield Event("usage", {"input_tokens": tokens.get("inputTokens", 0), "output_tokens": tokens.get("outputTokens", 0),
                                      "cache_read_input_tokens": tokens.get("cachedInputTokens", 0)})
                ended = given.get("turn") or {}
                if ended.get("status") == "completed":
                    yield Event("done")
                else:
                    yield Event("failed", {"detail": str((ended.get("error") or {}).get("message") or ended.get("status"))[:300]})
                return
        yield Event("failed", {"detail": f"{NAME} closed early. {self._process.last_error()}".strip()})

    def _settings(self):
        return {"cwd": self._spec.seen_as, "sandbox": "danger-full-access"}  # the box is the boundary

    def _may_read(self, command):
        """In a box, looking at files isn't asked about, as with the other agents. Codex can only do it with commands."""
        return bool(self._spec.seen_as) and only_reads(command)

    def _ready(self):
        """A last look before the prompt is sent."""

    # What it does ----------------------------------------------------------------
    def _check(self, kind):
        """A second lock: nothing that was switched off may be used, whatever the settings did."""
        if (kind == "webSearch" and "search" not in self._spec.abilities) or (kind in HELPING and "helpers" not in self._spec.abilities):
            raise HarnessError(f"{NAME} used something that is switched off for this run, so it was stopped.")

    def _began(self, item):
        self._check(item.get("type"))
        if item.get("type") == "commandExecution":
            yield Event("tool_started", {"id": item["id"], "tool": "Command", "input": {"command": item.get("command")}, "path": ""})
        elif item.get("type") == "fileChange":
            self._items[item["id"]] = item
            yield Event("tool_started", {"id": item["id"], "tool": "Edit", "input": self._changes(item), "path": self._paths(item)})

    def _finished(self, item):
        kind, worked = item.get("type"), item.get("status") == "completed"
        self._check(kind)
        if kind == "webSearch":
            action = item.get("action") or {}
            yield Event("tool_started", {"id": item["id"], "tool": "WebSearch", "input": {"query": str(item.get("query") or action.get("query") or action.get("url") or "")}, "path": ""})
            yield Event("tool_finished", {"id": item["id"], "worked": True, "result": ""})
        elif kind == "collabAgentToolCall" and item.get("tool") == "spawnAgent":
            yield Event("tool_started", {"id": item["id"], "tool": "Agent", "input": {"description": str(item.get("prompt") or "")[:KEPT]}, "path": ""})
            yield Event("tool_finished", {"id": item["id"], "worked": worked, "result": "" if worked else str(item.get("status"))})
        elif kind == "subAgentActivity" and item.get("kind") == "started":
            yield Event("tool_started", {"id": item["id"], "tool": "Agent", "input": {"description": str(item.get("agentPath") or "")}, "path": ""})
            yield Event("tool_finished", {"id": item["id"], "worked": True, "result": ""})
        if kind == "agentMessage" and str(item.get("text") or "").strip():
            self._stream.reset()
            yield Event("text", {"text": item["text"]})
        elif kind == "commandExecution":
            result = item.get("aggregatedOutput") or ("" if worked else item.get("status"))
            yield Event("tool_finished", {"id": item["id"], "worked": worked and not item.get("exitCode"), "result": str(result)[-KEPT:]})
        elif kind == "fileChange":
            yield Event("tool_finished", {"id": item["id"], "worked": worked, "result": "" if worked else str(item.get("status"))})
            if worked:
                for change in item.get("changes") or []:
                    yield Event("file_changed", {"path": self._short(change["path"])})

    # What it asks ------------------------------------------------------------------
    def _request(self, request_id, method, given):
        if method == "mcpServer/elicitation/request" and self._spec.trusted:
            # Only a yes/no confirmation fits this UI. Never collect secrets or approve a URL silently.
            schema = given.get("requestedSchema") or {}
            if (given.get("mode", "form") != "form" or schema.get("type") != "object" or schema.get("properties")
                    or schema.get("required") or not given.get("message") or given.get("threadId") != self._thread):
                self._talk.send(id=request_id, result={"action": "decline", "content": None})
                yield Event("tool_finished", {"id": str(request_id), "worked": False,
                                              "result": "Complete this integration's sign-in or form in Codex."})
                return
            self._confirmations.add(str(request_id))
            yield self._ask(request_id, "Personal", {"server": given.get("serverName"), "name": given["message"]}, "")
        elif method == COMMAND:
            if self._may_read(given.get("command")):
                self._talk.send(id=request_id, result={"decision": "accept"})
                return
            asked = {"command": given.get("command"), **({"reason": given["reason"]} if given.get("reason") else {})}
            yield self._ask(request_id, "Command", asked, "")
        elif method == EDIT:
            item = self._items.get(given.get("itemId"))
            if not item or given.get("grantRoot") or not all(self._within(change["path"]) for change in item.get("changes") or [{"path": "/"}]):
                self._talk.send(id=request_id, result={"decision": "decline"})
                yield Event("tool_finished", {"id": given.get("itemId"), "worked": False, "result": "Refused an edit outside the run's folder."})
            else:
                yield self._ask(request_id, "Edit", self._changes(item), self._paths(item))
        else:
            self._talk.send(id=request_id, error={"code": -32601, "message": "Not available here."})

    def _ask(self, request_id, tool, given, path):
        self._requests[str(request_id)] = request_id
        return Event("approval_needed", {"id": str(request_id), "tool": tool, "input": given, "path": path})

    def answer(self, request_id, decision):
        if request_id in self._confirmations:
            self._confirmations.remove(request_id)
            self._talk.send(id=self._requests.pop(request_id), result={"action": "accept" if decision.allow else "decline",
                                                                     "content": {} if decision.allow else None})
            return
        self._talk.send(id=self._requests.pop(request_id), result={"decision": "accept" if decision.allow else "decline"})
        if not decision.allow and decision.note and self._turn:
            # Codex's "no" carries no reason, so it goes in as a message.
            self._talk.send(id=f"note-{request_id}", method="turn/steer", params={
                "threadId": self._thread, "expectedTurnId": self._turn, "input": [{"type": "text", "text": decision.note, "text_elements": []}]})

    # Paths ---------------------------------------------------------------------------
    def _within(self, name):
        return inside(self._spec, name)

    def _short(self, name):
        found = self._within(name)
        return found.as_posix() if found else str(name)

    def _paths(self, item):
        return ", ".join(self._short(change["path"]) for change in item.get("changes") or [])

    def _changes(self, item):
        return {"changes": [{"path": self._short(c["path"]), "kind": (c.get("kind") or {}).get("type"), "diff": c.get("diff", "")} for c in item.get("changes") or []]}

    def stop(self):
        self._process.stop()
