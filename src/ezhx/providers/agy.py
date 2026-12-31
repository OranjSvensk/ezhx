"""Antigravity, run as Google's own unmodified program through the Agent Client Protocol.

It works with the Google AI plan it is signed in to, in a box (boxed.py) or on this computer (here.py).
"""

import json
import re
import shlex
import subprocess
import tempfile
from contextlib import nullcontext

from .. import __version__
from ..choices import by_family
from ..core.model import Event, HarnessError, RunSpec
from ..process import NO_WINDOW, Process, child_env, find
from .common import ANSWER_SECONDS, KEPT, LiveText, RpcTalk
from .paths import handed, inside

NAME, TESTED = "Antigravity", (1, 6, 4)
PLANS = ("g1-", "free")  # how Google's personal plans are named. Business ones can bill by use
RULES = ".gemini/config/hooks.json"  # its own rules file, in the box's home folder
WEB = ("search_web", "read_url_content", "execute_url", "browser_subagent", "invoke_browser_subagent")
HELPERS = ("invoke_subagent", "define_subagent")
ASKING = "default"  # its mode that asks before edits and commands


def rules(abilities=()):
    """Its own way to stop a tool before it is used. A search is asked about each time, or refused when it's off.

    It has no single switch for these. This works as a setting, not as a wall: the box is the wall."""
    def rule(tools, decision, reason):
        said = json.dumps({"decision": decision, "reason": reason})
        return {"PreToolUse": [{"matcher": "|".join(tools), "hooks": [{"type": "command", "command": f"echo {shlex.quote(said)}", "timeout": 10}]}]}
    found = {"ezhx-web": rule(WEB, "force_ask", "Web access is asked about each time.") if "search" in abilities else rule(WEB, "deny", "Web search is switched off for this run.")}
    if "helpers" not in abilities:
        found["ezhx-helpers"] = rule(HELPERS, "deny", "Helper agents are switched off for this run.")
    return {RULES: (json.dumps(found).encode(), False)}


class Talk(RpcTalk):
    name = NAME
    envelope = {"jsonrpc": "2.0"}

    def hello(self):
        return self.ask("initialize", {"protocolVersion": 1, "clientInfo": {"name": "ezhx", "title": "ezhx", "version": __version__},
                                       "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})

    def session(self, folder, conversation=None, server=None, extra=()):
        """Open a conversation, a new one or an earlier one. Refuses anything but a personal plan."""
        found = self.ask("session/resume" if conversation else "session/new",
                         {"cwd": folder, "mcpServers": ([server] if server else []) + list(extra), **({"sessionId": conversation} if conversation else {})})
        tier = ((found.get("_meta") or {}).get("antigravity") or {}).get("tier") or {}
        if not str(tier.get("id")).startswith(PLANS):
            raise HarnessError(f"{NAME} isn't signed in with a personal Google AI plan, so this could cost extra.")
        return found, str(tier.get("name"))


def usage_of(output):
    rows = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and re.fullmatch(r"\d+(\.\d+)?%", parts[2].strip()):
            google = parts[0].startswith("Gemini")
            rows.append({"label": f"{'Gemini' if google else 'other models'}, {'Week' if 'Weekly' in parts[1] else '5 hours'}",
                         "used": 100 - float(parts[2].strip()[:-1]), "resets": (parts[3].strip() or None) if len(parts) > 3 else None, "google": google})
    return {"limits": rows, "extra": False}


class Agy:
    id = "agy"

    def __init__(self, program=None):
        self._program = program

    def _command(self, *args):
        program = self._program or [find("agy")]
        if not program[0]:
            raise HarnessError(f"{NAME} isn't installed.")
        return [*program, *args]

    def _start(self):
        return Process(self._command("acp"), tempfile.gettempdir())

    def _env(self):
        return child_env()

    def _folder(self):
        return tempfile.gettempdir()

    def ready(self):
        return nullcontext()

    def open(self, spec: RunSpec):
        raise HarnessError("Set Antigravity's box up first with: ezhx box agy")

    def check(self):
        """Its version, plan and models. No model is asked anything."""
        process = self._start()
        try:
            talk = Talk(process)
            version = str((talk.hello().get("agentInfo") or {}).get("version") or "unknown")
            found, plan = talk.session(self._folder())
        finally:
            process.stop()
        numbers = tuple(int(part) for part in re.findall(r"\d+", version)[:3])
        ids = [m["modelId"] for m in (found.get("models") or {}).get("availableModels", [])]
        return {"name": NAME, "version": version, "plan": plan, "newer_than_tested": not numbers or numbers > TESTED,
                "models": ids, "choices": by_family(ids)}

    def usage(self):
        """How much of the plan is used. No model is asked anything."""
        try:
            done = subprocess.run(self._command("usage"), env=self._env(), capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  stdin=subprocess.DEVNULL, timeout=ANSWER_SECONDS, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return usage_of(done.stdout)


class AgySession:
    extra_servers = ()
    def __init__(self, process, spec, server=None):
        self._process, self._spec, self._talk, self._server = process, spec, Talk(process), server
        self._requests, self._tools, self._done, self._text, self._notes, self._stream = {}, {}, set(), [], [], LiveText()

    def events(self):
        self._talk.hello()
        found, _ = self._talk.session(self._spec.seen_as or str(self._spec.workspace), self._spec.conversation, self._server, self.extra_servers)
        session = found.get("sessionId") or self._spec.conversation
        yield Event("conversation", {"id": session})
        self._talk.ask("session/set_mode", {"sessionId": session, "modeId": ASKING})
        if self._spec.model:
            level = f"-{self._spec.effort}" if self._spec.effort else ""  # its levels are part of the model's name
            self._talk.ask("session/set_model", {"sessionId": session, "modelId": self._spec.model + level})
        prompt, pictures = self._spec.prompt + self._spec.hint, [{"type": "image", "mimeType": image.kind, "data": image.data} for image in self._spec.images]
        while prompt:
            turn, prompt, pictures = self._prompt(session, prompt, pictures), None, []
            for found in self._talk.news():
                method, given = found.get("method"), found.get("params") or {}
                if found.get("id") == turn and not method:
                    yield from self._said()
                    if found.get("error"):
                        yield Event("failed", {"detail": str(found["error"].get("message"))[:300]})
                        return
                    reason = (found.get("result") or {}).get("stopReason")
                    if self._notes:  # a "no" can't carry a reason, so it follows as a message
                        prompt, self._notes = "\n".join(self._notes), []
                        break
                    yield Event("done") if reason == "end_turn" else Event("failed", {"detail": f"It stopped early ({reason})."})
                    return
                if "id" in found and method:
                    yield from self._said()
                    yield from self._request(found["id"], method, given)
                elif method == "session/update":
                    yield from self._update(given.get("update") or {})
            else:
                break
        yield Event("failed", {"detail": f"{NAME} closed early. {self._process.last_error()}".strip()})

    def _prompt(self, session, text, pictures):
        return self._talk.request("session/prompt", {"sessionId": session, "prompt": [*pictures, {"type": "text", "text": text}]})

    # What it does ------------------------------------------------------------------
    def _said(self):
        """Its words arrive in small pieces. They're kept together, so a secret can't be split past the log's check."""
        text, self._text = "".join(self._text), []
        self._stream.reset()
        if text.strip():
            yield Event("text", {"text": text})

    def _update(self, update):
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            piece = str((update.get("content") or {}).get("text") or "")
            self._text.append(piece)
            if ev := self._stream.add(piece):
                yield ev
        elif kind in ("tool_call", "tool_call_update"):
            yield from self._said()
            tool, new = self._merge(update), update.get("toolCallId") not in self._done
            if self._connected(tool):
                return  # the gate reports these
            # A second lock, for if its rules didn't load. A refused step is fine, and one that worked isn't.
            for tools, ability in ((WEB, "search"), (HELPERS, "helpers")):
                if tool.get("name") in tools and tool.get("status") == "completed" and ability not in self._spec.abilities:
                    raise HarnessError(f"{NAME} used something that is switched off for this run, so it was stopped.")
            if kind == "tool_call":
                yield Event("tool_started", {"id": tool["toolCallId"], "tool": self._name(tool), "input": self._given(tool), "path": self._paths(tool)})
            if new and tool.get("status") in ("completed", "failed"):
                self._done.add(tool["toolCallId"])
                worked = tool["status"] == "completed"
                words = "\n".join(str((part.get("content") or {}).get("text") or "") for part in tool.get("content") or [] if part.get("type") == "content")
                if self._browser(tool):
                    words = ""
                yield Event("tool_finished", {"id": tool["toolCallId"], "worked": worked, "result": words[-KEPT:] or ("" if worked else "It didn't work.")})
                if worked:
                    for each in self._diffs(tool):
                        yield Event("file_changed", {"path": self._short(each["path"])})

    def _merge(self, update):
        tool = self._tools.setdefault(update.get("toolCallId"), {"toolCallId": update.get("toolCallId")})
        tool.update({name: value for name, value in update.items() if value is not None})
        return tool

    def _connected(self, tool):
        """A call to the harness's own gate, which asks about it. Any other server's is asked about here like the rest."""
        raw = tool.get("rawInput") if isinstance(tool.get("rawInput"), dict) else {}
        return "tools" in self._spec.abilities and tool.get("name") == "call_mcp_tool" and self._server is not None and raw.get("ServerName") == self._server["name"]

    @staticmethod
    def _browser(tool):
        raw = tool.get("rawInput")
        return tool.get("name") == "call_mcp_tool" and isinstance(raw, dict) and raw.get("ServerName") == "ezhx_browser"

    @staticmethod
    def _name(tool):
        if AgySession._browser(tool):
            return "Browser"
        if tool.get("name") == "call_mcp_tool":
            return "Personal"
        if tool.get("name") == "read_url_content":
            return "WebFetch"
        if tool.get("name") in ("execute_url", "browser_subagent", "invoke_browser_subagent"):
            return "Browser"
        if tool.get("name") in WEB + HELPERS:
            return "WebSearch" if tool["name"] in WEB else "Agent"
        return {"edit": "Edit", "delete": "Delete", "move": "Move", "execute": "Command", "read": "Read", "search": "Search"}.get(tool.get("kind"), "Tool")

    @staticmethod
    def _diffs(tool):
        return [part for part in tool.get("content") or [] if part.get("type") == "diff" and part.get("path")]

    def _given(self, tool):
        """What is shown and saved about a step."""
        diffs = [{"path": self._short(d["path"]), "old": d.get("oldText") or "", "new": d.get("newText") or ""} for d in self._diffs(tool)]
        raw = tool.get("rawInput") if isinstance(tool.get("rawInput"), dict) else {}
        command = next((str(value) for name, value in raw.items() if name.casefold() in ("command", "commandline", "cmd")), None)
        if self._browser(tool):
            return {"server": "ezhx_browser", "description": raw.get("ToolName")}
        if self._name(tool) == "Personal":
            return {"server": raw.get("ServerName"), "name": raw.get("ToolName"), "arguments": raw.get("Arguments")}
        if self._name(tool) == "Browser":
            return {"what": tool.get("name"), "details": json.dumps(raw)[:KEPT]}
        if tool.get("name") in WEB + HELPERS:
            wanted = raw.get("query") or raw.get("Url") or raw.get("url") or raw.get("Prompt") or tool.get("title") or ""
            return {"query" if tool["name"] in WEB else "description": str(wanted)[:KEPT]}
        given = {"command": command} if command else {"what": str(tool.get("title") or "")}
        if not command and not diffs and raw:
            given["details"] = json.dumps(raw)[:KEPT]
        return {**given, **({"edits": diffs} if diffs else {})}

    # What it asks --------------------------------------------------------------------
    def _request(self, request_id, method, given):
        if method != "session/request_permission":
            self._talk.send(id=request_id, error={"code": -32601, "message": "Not available here."})
            return
        tool = self._merge(given.get("toolCall") or {})
        options = {option.get("kind"): option.get("optionId") for option in given.get("options") or []}
        named = [d["path"] for d in self._diffs(tool)] + [place.get("path") for place in tool.get("locations") or [] if place.get("path")]
        # Reading what the harness itself put in the box: skills and its own past conversations.
        reads = tool.get("kind") in ("read", "search") and not self._diffs(tool) and named and all(handed(self._spec, name) for name in named)
        if (self._connected(tool) or reads) and "allow_once" in options:
            self._reply(request_id, options, True)
            return
        # Only a one-time yes is ever given, and only when it's offered.
        if "allow_once" not in options or not all(self._within(name) for name in named):
            self._reply(request_id, options, False)
            yield Event("tool_finished", {"id": tool["toolCallId"], "worked": False, "result": "Refused a step outside the run's folder."})
            return
        self._requests[str(request_id)] = (request_id, options)
        yield Event("approval_needed", {"id": str(request_id), "tool": self._name(tool), "input": self._given(tool), "path": self._paths(tool),
                                       **({"reads": True} if tool.get("name") in WEB + HELPERS else {})})

    def answer(self, request_id, decision):
        self._reply(*self._requests.pop(request_id), decision.allow)
        if not decision.allow and decision.note:
            self._notes.append(decision.note)

    def _reply(self, request_id, options, allow):
        chosen = options.get("allow_once" if allow else "reject_once")
        self._talk.send(id=request_id, result={"outcome": {"outcome": "selected", "optionId": chosen} if chosen else {"outcome": "cancelled"}})

    # Paths -----------------------------------------------------------------------------
    def _within(self, name):
        return inside(self._spec, name)

    def _short(self, name):
        found = self._within(name)
        return found.as_posix() if found else str(name)

    def _paths(self, tool):
        found = [d["path"] for d in self._diffs(tool)] or [place["path"] for place in tool.get("locations") or [] if place.get("path")]
        return ", ".join(dict.fromkeys(self._short(name) for name in found))

    def stop(self):
        self._process.stop()
