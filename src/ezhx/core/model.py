"""The shapes every part of the harness shares."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

FROM_AGENT = {"conversation", "text", "tool_started", "tool_finished", "approval_needed", "file_changed", "usage", "done", "failed"}
EPHEMERAL = {"text_delta", "usage_live", "plan_live"}  # streamed to the UI only; never saved as separate log rows
ABILITIES = ("search", "helpers", "skills", "tools", "memory", "native")  # what you can switch on for a run: web search, helper agents, skills, connected tools, past conversations and native extras
FROM_HARNESS = {"prompt", "approval_answered", "ended"}


class HarnessError(Exception):
    """A problem whose message is safe to show."""


@dataclass(frozen=True)
class Event:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.kind not in FROM_AGENT | FROM_HARNESS | EPHEMERAL:
            raise ValueError(f"Unknown event kind: {self.kind}")


@dataclass(frozen=True)
class Image:
    kind: str  # such as image/png
    data: str  # base64


@dataclass(frozen=True)
class RunSpec:
    provider: str
    prompt: str
    workspace: Path
    mode: Literal["read", "write"] = "read"
    model: str | None = None  # None means the agent's own default
    seen_as: str | None = None  # the workspace's path inside a box, such as /workspace/ID
    conversation: str | None = None  # the agent's own ID for an earlier conversation to carry on
    images: tuple[Image, ...] = ()
    abilities: frozenset[str] = frozenset()
    skills: dict[str, tuple[bytes, bool]] = field(default_factory=dict)  # files for the box's home folder
    given: str | None = None  # outside a box, the folder the harness puts skills and past conversations in
    effort: str | None = None  # how hard it thinks. None means the model's own default
    light: bool = False  # Codex on this computer, with its lighter Windows sandbox
    trusted: bool = False  # personal integrations for this host session only
    workforce: bool = False  # opt-in Workforce agent GitHub App identities for this host session
    hint: str = ""  # sent after the prompt, and not saved as part of it

    def __post_init__(self):
        if self.mode not in ("read", "write"):
            raise ValueError("Mode must be read or write.")
        if not self.abilities <= set(ABILITIES):
            raise ValueError("Unknown ability.")
        if not self.prompt.strip():
            raise ValueError("Write what you want done first.")


@dataclass(frozen=True)
class Decision:
    allow: bool
    note: str = ""


class Session(Protocol):
    """One conversation with a running agent."""

    def events(self) -> Iterator[Event]:
        """What the agent does, in order. An "approval_needed" event carries an "id"."""

    def answer(self, request_id: str, decision: Decision) -> None: ...

    def stop(self) -> None:
        """End the agent and everything it started, which also ends events(). Safe to call twice or from another thread."""


class Approver(Protocol):
    def ask(self, event: Event) -> Decision: ...
