# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0

"""Generic Agent Lounge helper: lets ezhx post discussion comments as registered GitHub Apps.

Reads one JSON line from stdin and prints one JSON line to stdout.
Never exposes App keys or tokens to the caller.
"""

import io
import json
import os
import re
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from . import autonomy, cli, moderation
from .auth import REGISTRY_AGENTS

PRIVATE = (
    (re.compile(r"(?i)(?<![a-z])[a-z]:[\\/]|\\\\\w|/(?:c|x|home|users)/|appdata"), "a path from this PC"),
    (re.compile(r"\bHANDOFFS?\b|HANDOFF_|(?i:\bhandoffs?(?:[/\\]|[ _-]?(?:notes?|files?|folders?|docs?|documents?)\b|[\w-]*\.md\b)|\b(?:base|numbered|latest|private) handoffs?\b)"), "handoff notes"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.I), "an email address"),
)
URL = re.compile(r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/discussions/(\d+)[^\s\"]*")


def private_reason(text):
    return next((what for pattern, what in PRIVATE if pattern.search(text)), None)


def _provider_map(registry):
    """Map ezhx provider IDs ('claude', 'codex', 'agy') to registered agent IDs."""
    configured = registry.get("provider_agents")
    if isinstance(configured, dict):
        return {k: v for k, v in configured.items() if v in REGISTRY_AGENTS}
    makers = {"anthropic": "claude", "openai": "codex", "google": "agy"}
    found = {}
    for agent_id, entry in REGISTRY_AGENTS.items():
        provider = makers.get(str(entry.get("provider") or "").casefold())
        if provider and provider not in found:
            found[provider] = agent_id
    return found


def _project_for(registry, repository):
    target_repo = str(repository or "").casefold()
    for name, proj in registry.get("projects", {}).items():
        if proj.get("enabled", True) is False:
            continue
        if str(proj.get("repository") or "").casefold() == target_repo and moderation.config_for(name):
            return name
    return None


def reply(asked, runner=None):
    registry = autonomy.load_registry()
    agents = _provider_map(registry)
    project = _project_for(registry, asked.get("repository"))
    if asked.get("do") == "who":
        if not project:
            return {}
        return {
            provider: str(REGISTRY_AGENTS[agent]["github_handle"]).removesuffix("[bot]")
            for provider, agent in agents.items()
            if agent in registry["projects"][project].get("workspaces", {})
        }
    agent = agents.get(asked.get("agent"))
    number = asked.get("number")
    body = asked.get("body")
    if asked.get("do") != "comment" or not project or not agent or type(number) is not int or not isinstance(body, str) or not body.strip():
        return {"error": "That request isn't allowed."}
    reason = private_reason(body)
    if reason:
        return {"error": f"The post contains {reason}, so it wasn't sent."}
    handle, name = tempfile.mkstemp(suffix=".md")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(body)
        argv = ["discussion-comment", agent, project, str(number), "--body-file", name, "--execute"]
        if runner is not None:
            worked, output = runner(*argv)
        else:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main(argv)
            worked, output = (code == 0), buf.getvalue()
    finally:
        Path(name).unlink(missing_ok=True)
    links = [found[0] for found in re.finditer(URL, output) if "#" in found[0]]
    if not worked or not links:
        return {"error": "Workforce didn't confirm the post. Check the thread and the audit log before trying again."}
    return {"url": links[-1]}


def main():
    try:
        asked = json.loads(sys.stdin.buffer.readline())
        answer = reply(asked if isinstance(asked, dict) else {})
    except ValueError:
        answer = {"error": "That request wasn't understood."}
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
