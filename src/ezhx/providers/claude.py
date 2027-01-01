"""Claude Code, run as its own unmodified program with whatever plan it is signed in to.

It gets file tools, and whichever abilities you switched on. Started from here it has no terminal and no extra
tool servers. boxed.py and here.py add those.
"""

import json
import re
import tempfile
from contextlib import nullcontext

from ..choices import choice
from ..core.model import Event, HarnessError, RunSpec
from ..privacy import claude_env
from ..process import Process, child_env, find
from .common import ANSWER_SECONDS, KEPT, LiveText, check_model, messages
from .paths import handed, inside, within

NAME, TESTED = "Claude Code", (2, 1, 325)
READ, WRITE = ("Read", "Grep", "Glob"), ("Edit", "Write")
# The tools behind each ability. The helper tool goes by two names. None of them can change a file by itself.
ABILITY_TOOLS = {"search": ("WebSearch",), "helpers": ("Agent", "Task"), "skills": ("Skill",)}
# A helper left working in the background would be cut off when the run ends.
QUIET = {"MCP_TOOL_TIMEOUT": "86400000", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1", "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1"}
CONNECTED = "mcp__tools__"  # how it names connected tools. The gate asks about those, so they aren't asked about here too
SENT = re.compile(r"launched in background\. Task ID: ([\w-]+)")  # how Claude Code says a workflow has begun
LIMITS = {"session": "5 hours", "weekly_all": "Week"}


def environment(spec):
    if {"native", "skills"} <= spec.abilities:
        return {key: value for key, value in QUIET.items() if key != "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS"}
    return QUIET


def tools_for(spec, *more):
    if spec.trusted:
        more = (*more, "ToolSearch")
    if "native" in spec.abilities:
        if "search" in spec.abilities and spec.provider != "local":
            more = (*more, "WebFetch")
        if spec.mode == "write":
            more = (*more, "NotebookEdit")
    more = (*more, *(["Workflow"] if spec.effort == "ultracode" else []))
    return (*READ, *(WRITE if spec.mode == "write" else ()), *more, *(tool for name in ABILITY_TOOLS if name in spec.abilities for tool in ABILITY_TOOLS[name]))


def talk(tools, conversation=None, keep=False, skills=None, trusted=False):
    """How to start it. With "keep", it saves the conversation in its own folder so it can be carried on.

    For trusted runs only load user settings. In print mode project .mcp.json files
    can otherwise launch programs without a prompt."""
    sources = ["--setting-sources", "user", "--chrome"] if trusted else ["--restricted", "--strict-mcp-config"]
    return ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--include-partial-messages", "--verbose", *sources, "--tools", ",".join(tools),
            "--permission-mode", "manual", "--permission-prompt-tool", "stdio",
            *(["--plugin-dir", skills] if skills else ["--disable-slash-commands"]),
            *([] if keep else ["--no-session-persistence"]), *(["--resume", conversation] if conversation else [])]


def connect(process):
    """Say hello. No model is asked anything. Returns what the program says about itself."""
    process.send(json.dumps({"type": "control_request", "request_id": "hello", "request": {"subtype": "initialize"}}))
    for found in messages(process, ANSWER_SECONDS):
        if found.get("type") == "control_response":
            response = found.get("response") or {}
            if response.get("subtype") == "error":
                detail = response.get("error") or "couldn't start"
                raise HarnessError(f"{NAME}: {str(detail)[:300]}")
            return response.get("response") or {}
    raise HarnessError(f"{NAME} closed before it was ready. {process.last_error()}".strip())


def plan_of(hello):
    """The plan it is signed in with. Refuses anything that could be billed by use."""
    account = hello.get("account") or {}
    plan = account.get("subscriptionType")
    if not plan or account.get("apiKeySource") not in (None, "none") or account.get("apiProvider") not in (None, "firstParty"):
        raise HarnessError(f"{NAME} isn't signed in with a plan, so this could cost extra. Run: claude auth login")
    return plan


def effort_of(spec):
    """Ultracode plans work for many helpers at once. Its switch is only for this run, so your own Claude Code stays as it is."""
    if not spec.effort:
        return []
    return ["--effort", spec.effort, *(["--settings", '{"enableWorkflows":true}'] if spec.effort == "ultracode" else [])]


class Claude:
    id = "claude"

    def __init__(self, program=None):
        self._program = program

    def _command(self, *args):
        program = self._program or [find("claude")]
        if not program[0]:
            raise HarnessError(f"{NAME} isn't installed.")
        return [*program, *args]

    def open(self, spec: RunSpec):
        tools = tools_for(spec)
        check_model(spec)
        command = self._command(*talk(tools, spec.conversation, keep=True), *(["--model", spec.model] if spec.model else []), *effort_of(spec))
        return ClaudeSession(self._start(command, spec.workspace), spec, set(tools))

    def _start(self, command, folder=None):
        return Process(command, folder or tempfile.gettempdir(), {**child_env(), **QUIET, **claude_env()})

    def ready(self):
        """Whatever has to be running first. Nothing, outside a box."""
        return nullcontext()

    def check(self):
        """Its version, plan and models. No model is asked anything."""
        process = self._start(self._command(*talk(())))
        try:
            hello = connect(process)
        finally:
            process.stop()
        version = str(hello.get("claude_code_version") or "unknown")
        numbers = tuple(int(part) for part in re.findall(r"\d+", version)[:3])
        return {"name": NAME, "version": version, "plan": plan_of(hello), "newer_than_tested": not numbers or numbers > TESTED,
                "models": [m["value"] for m in hello.get("models", []) if m.get("value")],
                "choices": [choice(m["value"], m.get("displayName"), str(m.get("description") or ""), levels + (["ultracode"] if "xhigh" in levels else []))
                            for m in hello.get("models", []) if m.get("value") for levels in [list(m.get("supportedEffortLevels") or [])]]}

    def usage(self):
        """How much of the plan is used, or None if it can't say. No model is asked anything."""
        process = self._start(self._command("-p", "/usage", "--output-format", "stream-json", "--verbose", "--restricted", "--tools", "",
                                        "--strict-mcp-config", "--no-session-persistence"))
        try:
            process.close_input()
            for found in messages(process, ANSWER_SECONDS):
                limits = (found.get("usage_report") or {}).get("rate_limits")
                if limits:
                    return {"limits": [{"label": LIMITS[each["kind"]], "used": each["percent"], "resets": each.get("resets_at")}
                                       for each in limits.get("limits", []) if each.get("kind") in LIMITS],
                            "extra": bool((limits.get("extra_usage") or {}).get("is_enabled"))}
        finally:
            process.stop()
        return None


class ClaudeSession:
    def __init__(self, process, spec, tools, check_sign_in=plan_of):
        self._process, self._spec, self._tools, self._check_sign_in = process, spec, tools, check_sign_in
        self._requests, self._started, self._quiet, self._away, self._stream = {}, {}, set(), set(), LiveText()

    def events(self):
        hello = connect(self._process)
        if self._check_sign_in:  # a local model has no sign-in
            self._check_sign_in(hello)  # before the prompt is sent
        self._process.send(json.dumps({"type": "user", "message": {"role": "user", "content": self._content()}}))
        for found in messages(self._process):
            kind = found.get("type")
            if kind == "system" and found.get("subtype") == "init":
                extra = {tool for tool in found.get("tools") or [] if not self._connected(tool)} - self._tools
                if self._spec.trusted:
                    # Only declared MCP integrations join the normal approval path.
                    self._tools.update(name for name in extra if name.startswith("mcp__"))
                    extra -= self._tools
                if extra or (self._check_sign_in and found.get("apiKeySource") not in (None, "none")):
                    raise HarnessError(f"{NAME} started with tools or a sign-in this run doesn't allow, so it was stopped.")
                if self._spec.effort == "ultracode" and "Workflow" not in (found.get("tools") or []):
                    raise HarnessError("Ultracode isn't available here, so this was stopped. It needs dynamic workflows, which your plan or this version of Claude Code may not have.")
                if found.get("session_id"):
                    yield Event("conversation", {"id": str(found["session_id"])})
            elif kind == "rate_limit_event":
                info = found.get("rate_limit_info") or {}
                if info.get("isUsingOverage"):
                    raise HarnessError("Your plan's limit ran out and paid extra usage began, so the run was stopped.")
                # Never infer a five-hour quota from tokens or an unspecified window.
                used, reset = info.get("utilization"), info.get("resetsAt")
                if info.get("rateLimitType") == "five_hour" and type(used) in (int, float) and 0 <= used <= 1:
                    data = {"label": "5 hours", "used": used * 100}
                    if type(reset) in (int, float) and 0 < reset < 10**11:
                        data["resets"] = reset * 1000
                    yield Event("plan_live", data)
            elif kind == "control_request":
                yield from self._request(found)
            elif kind == "stream_event":
                inner = found.get("event") or {}
                if inner.get("type") == "content_block_start" and (inner.get("content_block") or {}).get("type") == "text":
                    self._stream.reset()
                elif inner.get("type") == "content_block_delta" and (inner.get("delta") or {}).get("type") == "text_delta":
                    if ev := self._stream.add(inner["delta"].get("text")):
                        yield ev
            elif kind in ("assistant", "user"):
                yield from self._message(kind, found.get("message") or {})
            elif kind == "system" and found.get("subtype") == "task_notification":
                self._away.discard(str(found.get("task_id")))
            elif kind == "result" and self._away and found.get("subtype") == "success" and not found.get("is_error"):
                pass  # helpers it sent off are still working, and it answers again when they are back
            elif kind == "result":
                self._stream.reset()
                yield Event("usage", {name: (found.get("usage") or {}).get(name, 0) for name in
                                      ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")})
                if found.get("is_error") or found.get("subtype") != "success":
                    yield Event("failed", {"detail": str(found.get("result") or found.get("subtype"))[:300]})
                else:
                    yield Event("done")
                return
        yield Event("failed", {"detail": f"{NAME} closed early. {self._process.last_error()}".strip()})

    def _connected(self, tool):
        return "tools" in self._spec.abilities and str(tool).startswith(CONNECTED)

    def _content(self):
        pictures = [{"type": "image", "source": {"type": "base64", "media_type": image.kind, "data": image.data}} for image in self._spec.images]
        return [*pictures, {"type": "text", "text": self._spec.prompt + self._spec.hint}] if pictures else self._spec.prompt + self._spec.hint

    def _message(self, kind, message):
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if kind == "assistant" and block.get("type") == "text" and block.get("text", "").strip():
                self._stream.reset()
                yield Event("text", {"text": block["text"]})
            elif kind == "assistant" and block.get("type") == "tool_use" and self._connected(block.get("name")):
                self._quiet.add(block.get("id"))  # the gate reports these
            elif kind == "user" and block.get("type") == "tool_result" and block.get("tool_use_id") in self._quiet:
                pass
            elif kind == "assistant" and block.get("type") == "tool_use":
                self._started[block["id"]] = block
                given = block.get("input") or {}
                if block["name"].startswith("mcp__ezhx_browser__"):
                    yield Event("tool_started", {"id": block["id"], "tool": "Browser",
                                                "input": {"description": block["name"].split("__")[-1]}, "path": ""})
                else:
                    yield Event("tool_started", {"id": block["id"], "tool": block["name"], "input": given, "path": self._shown(given)})
            elif kind == "user" and block.get("type") == "tool_result":
                worked, started = not block.get("is_error"), self._started.pop(block.get("tool_use_id"), {})
                result = "" if started.get("name", "").startswith("mcp__ezhx_browser__") else block.get("content")
                if isinstance(result, list):
                    result = "\n".join(str(part.get("text", "")) for part in result if isinstance(part, dict))
                if worked and started.get("name") == "Workflow" and (sent := SENT.search(str(result))):
                    self._away.add(sent[1])
                yield Event("tool_finished", {"id": block.get("tool_use_id"), "worked": worked, "result": str(result or "")[:KEPT]})
                if worked and started.get("name") in (*WRITE, "NotebookEdit"):
                    yield Event("file_changed", {"path": self._shown(started.get("input") or {})})

    def _request(self, found):
        request, request_id = found.get("request") or {}, found.get("request_id")
        if request.get("subtype") != "can_use_tool":
            self._respond({"subtype": "error", "request_id": request_id, "error": "Not supported."})
            return
        tool, given = request.get("tool_name"), request.get("input") or {}
        if self._connected(tool):
            self._allow(request_id, given, True, "")
            return
        if tool in READ and tool in self._tools and self._given(given):
            self._allow(request_id, given, True, "")
            return
        if tool not in self._tools or (not str(tool).startswith("mcp__") and not self._inside(given)) or (tool == "NotebookEdit" and not given.get("notebook_path")):
            self._allow(request_id, given, False, "That is outside what this run may do.")
            yield Event("tool_finished", {"id": request.get("tool_use_id"), "worked": False, "result": f"Refused {tool} outside the run's folder or tools."})
            return
        self._requests[request_id] = given
        yield Event("approval_needed", {"id": request_id, "tool": tool, "input": given, "path": self._shown(given),
                                       **({"reads": True} if tool in ("Workflow", "WebFetch", "ToolSearch") or any(tool in tools for tools in ABILITY_TOOLS.values()) else {})})

    def _inside(self, given):
        return all(inside(self._spec, given[name]) is not None for name in ("file_path", "path", "notebook_path") if given.get(name))

    def _given(self, given):
        """Whether it only looks at what the harness gave it: skills and its own past conversations."""
        names = [given[name] for name in ("file_path", "path") if given.get(name)]
        return bool(names) and all(handed(self._spec, name) for name in names)

    def _shown(self, given):
        """The short path to show, or the full one when it's outside the workspace."""
        name = given.get("notebook_path") or given.get("file_path") or given.get("path") or ""
        path = within(self._spec, name) if name else None
        return path.as_posix() if path is not None else str(name)

    def answer(self, request_id, decision):
        self._allow(request_id, self._requests.pop(request_id), decision.allow, decision.note or "The answer was no.")

    def _allow(self, request_id, given, allow, note):
        answer = {"behavior": "allow", "updatedInput": given} if allow else {"behavior": "deny", "message": note}
        self._respond({"subtype": "success", "request_id": request_id, "response": answer})

    def _respond(self, response):
        self._process.send(json.dumps({"type": "control_response", "response": response}))

    def stop(self):
        self._process.stop()
