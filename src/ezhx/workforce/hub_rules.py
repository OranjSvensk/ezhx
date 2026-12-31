# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0

"""Generic hub rules: private handoff folder checks, target patterns and session briefs."""

import json
import re
import sqlite3
import subprocess
from pathlib import Path

from . import autonomy
from .auth import ROOT
from .session import SessionError, _clean_git_env, assignment, git

COMMANDS = ("session",)


def register(commands):
    p = commands.add_parser("session", help="Show an agent's project brief")
    autonomy.common(p)


def _inside_git_work_tree(path):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
        env=_clean_git_env(), capture_output=True, stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
    )
    return result.returncode == 0 and result.stdout.strip().lower() == "true"


def check_handoffs(identity, target):
    if not identity.get("workspace") or not target.get("central_handoffs"):
        return
    common_dir = Path(git(identity["workspace"], "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    registered_handoffs = Path(target["central_handoffs"]).resolve()
    legacy_handoffs = (common_dir.parent / "handoffs").resolve()
    external_handoffs = None
    if common_dir.parent.parent.name.casefold() == "repos":
        external_handoffs = (common_dir.parent.parent.parent / "HANDOFFS" / common_dir.parent.name).resolve()
    if registered_handoffs == legacy_handoffs:
        return
    if external_handoffs is not None and registered_handoffs == external_handoffs:
        if not (registered_handoffs / ".active").is_file():
            raise SessionError("The external HANDOFFS folder is missing its .active marker.")
        if _inside_git_work_tree(registered_handoffs):
            raise SessionError("The external HANDOFFS folder must not be inside a Git repository.")
        return
    raise SessionError("The registered handoff path does not match the shared Git directory or HANDOFFS/<repo>.")


def prepare(args):
    """Validate optional central_handoffs and custom grant target patterns from workforce.json."""
    if hasattr(args, "agent") and getattr(args, "project", None) and args.command != "session":
        check_handoffs(*assignment(args.agent, args.project))
    if args.command in ("authorize", "permit-check"):
        patterns = autonomy.policy().get("custom_target_patterns") or {}
        pattern = patterns.get(args.allow)
        if pattern and not re.fullmatch(pattern, args.target):
            raise SessionError(f"Grant target for {args.allow} does not match the configured format.")


def session_brief(agent, project):
    identity, target = assignment(agent, project)
    workspace = identity.get("workspace") or "Pending assignment"
    role = target.get("roles", {}).get(agent, "No role set.")
    queue = "Check team-status for pending work."
    db_path = ROOT / "logs" / "workforce-state.sqlite3"
    if db_path.exists():
        try:
            conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
            try:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='tasks'").fetchone():
                    tasks = [json.loads(row[0]) for row in conn.execute("SELECT data FROM tasks WHERE project=?", (project,))]
                    queue = "Your open tasks and reviews: " + json.dumps([
                        item["id"] for item in tasks if item["state"] != "done" and agent in (item["owner"], item.get("reviewer"))
                    ])
            finally:
                conn.close()
        except (sqlite3.Error, ValueError, KeyError):
            queue = "Task queue unavailable. Verify overlap before starting."
    lines = [
        f"Agent: {identity['name']} ({agent}, {identity.get('provider', '')})",
        queue,
        "Workforce paused. Stop work." if (ROOT / "logs" / "PAUSED").exists() else "Workforce active.",
        f"Project: {project}. Role: {role}",
        f"Workspace: {workspace}",
        f"GitHub repository: {target['repository']}. GitHub actor: {identity['github_handle']}.",
    ]
    if target.get("central_handoffs"):
        lines.append(f"Private handoffs: {target['central_handoffs']}.")
    return "\n".join(lines)


def run(args):
    print(session_brief(args.agent, args.project))
    return 0
