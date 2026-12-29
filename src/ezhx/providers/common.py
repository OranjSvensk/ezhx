"""Shared protocol helpers for the agent providers."""

import json
import re

from ..core.model import Event, HarnessError
from ..core.safety import redact

MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}")
ANSWER_SECONDS = 45
KEPT = 2000  # characters of each tool result kept in the log


def check_model(spec):
    if spec.model and not MODEL.fullmatch(spec.model):
        raise HarnessError("That isn't a model name.")


def messages(process, seconds=None):
    for line in process.lines(seconds):
        try:
            found = json.loads(line)
        except ValueError:
            continue
        if isinstance(found, dict):
            yield found


class LiveText:
    """Buffer streamed text chunks so secret redaction sees the full message, never a split token."""

    def __init__(self):
        self._parts = []

    def add(self, piece):
        if not piece:
            return None
        self._parts.append(str(piece))
        return Event("text_delta", {"text": redact("".join(self._parts))})

    def reset(self):
        self._parts.clear()


class RpcTalk:
    """Line-delimited JSON-RPC request/reply helper shared by Codex and Antigravity."""

    name = "Agent"
    envelope: dict = {}

    def __init__(self, process):
        self._process, self._last, self.waiting = process, 0, []

    def send(self, **message):
        self._process.send(json.dumps({**self.envelope, **message}))

    def request(self, method, params=None):
        self._last += 1
        message = {"id": self._last, "method": method}
        if params is not None or not self.envelope:
            message["params"] = params
        self.send(**message)
        return self._last

    def ask(self, method, params=None):
        wanted = self.request(method, params)
        for found in messages(self._process, ANSWER_SECONDS):
            if found.get("id") == wanted and "method" not in found:
                if found.get("error"):
                    error = found["error"]
                    detail = error.get("message") if isinstance(error, dict) else error
                    raise HarnessError(f"{self.name}: {str(detail)[:300]}")
                return found.get("result") or {}
            self.waiting.append(found)  # news that arrived first, kept in order
        raise HarnessError(f"{self.name} closed before it was ready. {self._process.last_error()}".strip())

    def news(self):
        while self.waiting:
            yield self.waiting.pop(0)
        yield from messages(self._process)
