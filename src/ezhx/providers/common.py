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

    TAIL = 512

    def __init__(self):
        self._safe, self._tail = [], ""

    def add(self, piece):
        if not piece:
            return None
        self._tail += str(piece)
        if len(self._tail) > self.TAIL * 2:
            cut = len(self._tail) - self.TAIL
            split = self._tail.rfind("\n", 0, cut)
            if split > 0:
                cut = split + 1
            self._safe.append(redact(self._tail[:cut]))
            self._tail = self._tail[cut:]
        return Event("text_delta", {"text": "".join(self._safe) + redact(self._tail)})

    def reset(self):
        self._safe.clear()
        self._tail = ""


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
