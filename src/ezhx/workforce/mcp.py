# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0

"""Unified stdio MCP server for an agent's bound GitHub App and Workforce policy.

Runs strictly as the single registered GitHub App for (agent, project) inside a
verified linked worktree. Never falls back to personal credentials or another actor.
"""

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from . import __version__, autonomy, draft_pr, fetch, hub_rules, issue, moderation, operations, push, review, status, team
from .auth import AGENTS, ROOT
from .safety import clean
from .session import SessionError, assignment, git, verified_app_config, verified_workspace

PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
MAX_INT = 2147483647

READ_TOOLS = frozenset({
    "github_identity", "pull_request_status", "branch_ci_status",
    "pull_request_read", "pull_request_diff", "issue_read", "issue_search",
    "label_list", "ci_inspect", "ci_log", "team_status", "lane_check",
    "discussion_list", "discussion_read",
})

WRITE_TOOLS = frozenset({
    "git_fetch", "git_push", "pull_request_create_draft", "pull_request_comment",
    "pull_request_edit", "pull_request_ready", "pull_request_draft",
    "pull_request_review", "issue_create", "issue_comment", "apply_labels",
    "ci_rerun", "branch_cleanup", "task_update",
})


def _schema(props, required=()):
    return {
        "type": "object",
        "properties": props,
        "required": list(required),
        "additionalProperties": False,
    }


def _tool(name, description, props, required=(), *, read_only=False, destructive=False):
    return {
        "name": name,
        "description": description,
        "inputSchema": _schema(props, required),
        "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive},
    }


_POS_INT = {"type": "integer", "minimum": 1, "maximum": MAX_INT}
_SHA = {"type": "string", "pattern": "^[0-9a-f]{40}$"}
_EXEC = {"type": "boolean", "description": "Set true to execute after review; false previews only."}

TOOLS = [
    _tool("github_identity", "Return the bound GitHub App identity, repository, worktree, branch and active policy.",
          {}, read_only=True),
    _tool("pull_request_status", "Read PR and head commit CI status for this session's registered project.",
          {"number": _POS_INT}, ("number",), read_only=True),
    _tool("branch_ci_status", "Read CI status for the registered repository's default branch.",
          {}, read_only=True),
    _tool("pull_request_read", "Read a pull request's metadata, reviews, review comments and issue comments.",
          {"number": _POS_INT}, ("number",), read_only=True),
    _tool("pull_request_diff", "Read changed files and patch hunks for a pull request.",
          {"number": _POS_INT}, ("number",), read_only=True),
    _tool("issue_read", "Read an issue's metadata, labels and comments.",
          {"number": _POS_INT}, ("number",), read_only=True),
    _tool("issue_search", "Search issue titles and bodies for literal text.",
          {"query": {"type": "string", "minLength": 1},
           "state": {"type": "string", "enum": ["open", "closed", "all"]}}, ("query",), read_only=True),
    _tool("label_list", "List repository labels.", {}, read_only=True),
    _tool("ci_inspect", "Inspect check runs, commit status and annotations for a PR head SHA.",
          {"number": _POS_INT, "sha": _SHA}, ("number", "sha"), read_only=True),
    _tool("ci_log", "Read a secret-filtered tail of one PR CI job log.",
          {"number": _POS_INT, "sha": _SHA, "run_id": _POS_INT, "job_id": _POS_INT},
          ("number", "sha", "run_id", "job_id"), read_only=True),
    _tool("team_status", "List active team tasks and reservations for this project.", {}, read_only=True),
    _tool("lane_check", "Check whether relative project paths overlap active team reservations.",
          {"areas": {"type": "array", "items": {"type": "string"}}}, read_only=True),
    _tool("discussion_list", "List GitHub Discussions when moderation is configured for this project.",
          {}, read_only=True),
    _tool("discussion_read", "Read a GitHub Discussion and its comments when moderation is configured.",
          {"number": _POS_INT}, ("number",), read_only=True),

    _tool("git_fetch", "Fetch the registered default branch or one PR head into cached origin refs.",
          {"pull": {"type": "integer", "minimum": 0, "maximum": MAX_INT}, "execute": _EXEC}),
    _tool("git_push", "Preview or push the bound worktree's verified feature branch as this GitHub App.",
          {"draft_pr": {"type": "integer", "minimum": 0, "maximum": MAX_INT}, "execute": _EXEC}),
    _tool("pull_request_create_draft", "Preview or create a draft PR from a verified pushed feature branch and SHA.",
          {"branch": {"type": "string", "minLength": 1}, "commit": _SHA,
           "title": {"type": "string", "minLength": 1, "maxLength": 256},
           "body": {"type": "string"}, "execute": _EXEC},
          ("branch", "commit", "title")),
    _tool("pull_request_comment", "Preview or post a comment on an open pull request as this GitHub App.",
          {"number": _POS_INT, "body": {"type": "string", "minLength": 1}, "execute": _EXEC},
          ("number", "body")),
    _tool("pull_request_edit", "Preview or edit this App's own pull request title or body (head-pinned).",
          {"number": _POS_INT, "sha": _SHA, "title": {"type": "string"}, "body": {"type": "string"}, "execute": _EXEC},
          ("number", "sha")),
    _tool("pull_request_ready", "Check or mark a verified green draft PR ready for review (head-pinned).",
          {"number": _POS_INT, "sha": _SHA, "check_only": {"type": "boolean"}, "execute": _EXEC,
           "task": {"type": "string"}}, ("number", "sha")),
    _tool("pull_request_draft", "Preview or convert this App's own PR back to draft (head-pinned).",
          {"number": _POS_INT, "sha": _SHA, "execute": _EXEC}, ("number", "sha")),
    _tool("pull_request_review", "Preview or submit an independent review on another agent's PR (head-pinned).",
          {"number": _POS_INT, "sha": _SHA, "event": {"type": "string", "enum": ["COMMENT", "APPROVE", "REQUEST_CHANGES"]},
           "body": {"type": "string", "minLength": 1}, "execute": _EXEC},
          ("number", "sha", "event", "body")),
    _tool("issue_create", "Preview or open an issue as this GitHub App.",
          {"title": {"type": "string", "minLength": 1, "maxLength": 256}, "body": {"type": "string"},
           "labels": {"type": "array", "items": {"type": "string"}}, "execute": _EXEC},
          ("title",)),
    _tool("issue_comment", "Preview or comment on an issue as this GitHub App.",
          {"number": _POS_INT, "body": {"type": "string", "minLength": 1}, "execute": _EXEC},
          ("number", "body")),
    _tool("apply_labels", "Preview or apply existing repository labels to an issue or PR.",
          {"number": _POS_INT, "labels": {"type": "array", "items": {"type": "string"}, "minItems": 1}, "execute": _EXEC},
          ("number", "labels")),
    _tool("ci_rerun", "Preview or retry failed jobs for a matching PR CI run within policy limits.",
          {"number": _POS_INT, "sha": _SHA, "run_id": _POS_INT, "execute": _EXEC},
          ("number", "sha", "run_id")),
    _tool("branch_cleanup", "Preview or delete this App's own pushed feature branch when enabled.",
          {"branch": {"type": "string", "minLength": 1}, "sha": _SHA, "execute": _EXEC},
          ("branch", "sha"), destructive=True),
    _tool("task_update", "Update the local project task queue (claim, assign, status, review-request, review-result, handoff, escalate).",
          {"action": {"type": "string", "enum": ["task-claim", "task-assign", "task-status", "review-request", "review-result", "handoff", "escalate"]},
           "task": {"type": "string", "minLength": 1},
           "areas": {"type": "array", "items": {"type": "string"}},
           "to": {"type": "string"},
           "state": {"type": "string", "enum": ["active", "blocked", "done"]},
           "result": {"type": "string", "enum": ["passed", "changes"]},
           "note": {"type": "string"}},
          ("action", "task")),
]

TOOL_MAP = {t["name"]: t for t in TOOLS}
SAFE_ERRORS = (
    SessionError, status.PullRequestReadError, push.PushError, draft_pr.DraftPullError,
    fetch.FetchError, issue.IssueError,
)


def tool_result(text, *, error=False):
    return {"content": [{"type": "text", "text": text}], "isError": error}


def _check_pos_int(val, label):
    if type(val) is not int or not 1 <= val <= MAX_INT:
        raise SessionError(f"Provide a positive integer for {label}.")
    return val


def _check_nonneg_int(val, label):
    if type(val) is not int or not 0 <= val <= MAX_INT:
        raise SessionError(f"Provide a non-negative integer for {label}.")
    return val


def _check_bool(val, label):
    if type(val) is not bool:
        raise SessionError(f"{label} must be true or false.")
    return val


def _check_str(val, label, *, nonempty=False):
    if not isinstance(val, str) or (nonempty and not val.strip()):
        raise SessionError(f"Provide a valid string for {label}.")
    clean(val)
    return val


def _capture(fn, *args, **kwargs):
    buf = io.StringIO()
    with redirect_stdout(buf):
        fn(*args, **kwargs)
    return buf.getvalue().strip()


def _verify_binding(agent, project, actor, repository, workspace_override):
    identity, target = assignment(agent, project)
    if workspace_override is not None:
        identity = {**identity, "workspace": str(workspace_override)}
    if (identity["github_handle"].casefold(), target["repository"].casefold()) != (actor.casefold(), repository.casefold()):
        raise SessionError("The registry changed since this session started. Start a new one.")
    workspace = verified_workspace(identity, target)
    if Path.cwd().resolve() != workspace:
        raise SessionError("The MCP server must stay in its verified worktree.")
    verified_app_config(agent, identity, target)
    hub_rules.check_handoffs(identity, target)
    return identity, target, workspace


def call_tool(agent, project, actor, repository, params, workspace_override=None):
    name = params.get("name")
    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if name not in TOOL_MAP:
        return tool_result(f"Unknown Workforce tool: {name}", error=True)
    if not isinstance(arguments, dict):
        return tool_result("Tool arguments must be an object.", error=True)
    allowed_keys = set(TOOL_MAP[name]["inputSchema"]["properties"])
    unknown = set(arguments) - allowed_keys
    if unknown:
        return tool_result(f"Unexpected argument(s): {', '.join(sorted(unknown))}", error=True)

    try:
        identity, target, workspace = _verify_binding(agent, project, actor, repository, workspace_override)
        # Ensure write operations respect registration & pause switch before doing anything.
        if name in WRITE_TOOLS and arguments.get("execute") is True:
            autonomy.running()
            autonomy.registered(agent, project)

        if name == "github_identity":
            branch = git(workspace, "symbolic-ref", "--quiet", "--short", "HEAD", missing_ok=True) or None
            head = git(workspace, "rev-parse", "--verify", "HEAD^{commit}", missing_ok=True) or None
            payload = {
                "agent": agent,
                "name": identity["name"],
                "github_actor": actor,
                "project": project,
                "repository": repository,
                "default_branch": target["default_branch"],
                "worktree": str(workspace),
                "branch": branch,
                "head_sha": head,
                "branch_prefix": autonomy.branch_prefix(),
                "paused": (ROOT / "logs" / "PAUSED").exists(),
                "autonomous": agent in autonomy.autonomous_agents(),
                "moderation_enabled": moderation.enabled(agent, project),
            }
            return tool_result(json.dumps(payload, indent=2))

        if name == "pull_request_status":
            number = _check_pos_int(arguments.get("number"), "number")
            text = _capture(status.read_status, agent, project, number)
            found = json.loads(text[text.index("{"):])
            return tool_result(json.dumps({"github_actor": actor, **found}, indent=2))

        if name == "branch_ci_status":
            text = _capture(status.read_status, agent, project, None)
            found = json.loads(text[text.index("{"):])
            return tool_result(json.dumps({"github_actor": actor, **found}, indent=2))

        if name in ("pull_request_read", "pull_request_diff", "issue_read", "label_list", "issue_search"):
            cmd = {
                "pull_request_read": "pr-read",
                "pull_request_diff": "pr-diff",
                "issue_read": "issue-read",
                "label_list": "label-list",
                "issue_search": "issue-search",
            }[name]
            ns = SimpleNamespace(agent=agent, project=project, command=cmd)
            if name in ("pull_request_read", "pull_request_diff", "issue_read"):
                ns.number = _check_pos_int(arguments.get("number"), "number")
            if name == "issue_search":
                ns.query = _check_str(arguments.get("query"), "query", nonempty=True)
                ns.state = arguments.get("state", "all")
                if ns.state not in ("open", "closed", "all"):
                    raise SessionError("state must be open, closed or all.")
            out = _capture(review.run, ns)
            return tool_result(out or "No output.")

        if name in ("ci_inspect", "ci_log", "ci_rerun"):
            cmd = name.replace("_", "-")
            ns = SimpleNamespace(
                agent=agent, project=project, command=cmd,
                number=_check_pos_int(arguments.get("number"), "number"),
                sha=_check_str(arguments.get("sha"), "sha", nonempty=True),
                execute=_check_bool(arguments.get("execute", False), "execute") if name == "ci_rerun" else False,
                task=None,
            )
            if name in ("ci_log", "ci_rerun"):
                ns.run = _check_pos_int(arguments.get("run_id"), "run_id")
            if name == "ci_log":
                ns.job = _check_pos_int(arguments.get("job_id"), "job_id")
            out = _capture(operations.run, ns)
            return tool_result(out or "Completed.")

        if name in ("team_status", "lane_check"):
            areas = arguments.get("areas") or []
            if not isinstance(areas, list) or not all(isinstance(a, str) for a in areas):
                raise SessionError("areas must be a list of relative paths.")
            ns = SimpleNamespace(agent=agent, project=project, command=name.replace("_", "-"), area=areas)
            out = _capture(team.run, ns)
            return tool_result(out or "[]")

        if name in ("discussion_list", "discussion_read"):
            ns = SimpleNamespace(agent=agent, project=project, command=name.replace("_", "-"))
            if name == "discussion_read":
                ns.number = _check_pos_int(arguments.get("number"), "number")
            out = _capture(moderation.run, ns)
            return tool_result(out or "No discussions.")

        if name == "git_fetch":
            pull = _check_nonneg_int(arguments.get("pull", 0), "pull")
            execute = _check_bool(arguments.get("execute", False), "execute")
            out = _capture(fetch.fetch_branch, agent, project, execute, pull, workspace_override=workspace_override)
            return tool_result(out)

        if name == "git_push":
            dpr = _check_nonneg_int(arguments.get("draft_pr", 0), "draft_pr")
            execute = _check_bool(arguments.get("execute", False), "execute")
            out = _capture(push.push_branch, agent, project, execute, draft_pr=dpr, workspace_override=workspace_override)
            return tool_result(out)

        if name == "pull_request_create_draft":
            branch = _check_str(arguments.get("branch"), "branch", nonempty=True)
            commit = _check_str(arguments.get("commit"), "commit", nonempty=True)
            title = _check_str(arguments.get("title"), "title", nonempty=True)
            body = _check_str(arguments.get("body", ""), "body")
            execute = _check_bool(arguments.get("execute", False), "execute")
            if moderation.enabled(agent, project) and body:
                body = moderation.signed(agent, project, body)
            out = _capture(draft_pr.draft_pull_request, agent, project, branch, commit, title, body, execute,
                           workspace_override=workspace_override)
            return tool_result(out)

        if name in ("pull_request_comment", "issue_comment"):
            cmd = "pr-comment" if name == "pull_request_comment" else "issue-comment"
            number = _check_pos_int(arguments.get("number"), "number")
            body = _check_str(arguments.get("body"), "body", nonempty=True)
            execute = _check_bool(arguments.get("execute", False), "execute")
            if moderation.enabled(agent, project):
                body = moderation.signed(agent, project, body)
            ns = SimpleNamespace(agent=agent, project=project, command=cmd, number=number,
                                 body=body, body_file=None, execute=execute)
            out = _capture(review.run, ns)
            return tool_result(out)

        if name in ("pull_request_edit", "pull_request_ready", "pull_request_draft", "pull_request_review"):
            cmd = {
                "pull_request_edit": "pr-edit",
                "pull_request_ready": "pr-ready",
                "pull_request_draft": "pr-draft",
                "pull_request_review": "review-submit",
            }[name]
            number = _check_pos_int(arguments.get("number"), "number")
            sha = _check_str(arguments.get("sha"), "sha", nonempty=True)
            execute = _check_bool(arguments.get("execute", False), "execute")
            ns = SimpleNamespace(
                agent=agent, project=project, command=cmd, number=number, sha=sha,
                execute=execute, task=arguments.get("task"), body=None, body_file=None,
                title=None, event="COMMENT", check_only=False,
            )
            if name == "pull_request_edit":
                if "title" in arguments and arguments["title"] is not None:
                    ns.title = _check_str(arguments["title"], "title", nonempty=True)
                if "body" in arguments and arguments["body"] is not None:
                    body = _check_str(arguments["body"], "body", nonempty=True)
                    ns.body = moderation.signed(agent, project, body) if moderation.enabled(agent, project) else body
            elif name == "pull_request_ready":
                ns.check_only = _check_bool(arguments.get("check_only", False), "check_only")
            elif name == "pull_request_review":
                event = arguments.get("event")
                if event not in ("COMMENT", "APPROVE", "REQUEST_CHANGES"):
                    raise SessionError("event must be COMMENT, APPROVE or REQUEST_CHANGES.")
                body = _check_str(arguments.get("body"), "body", nonempty=True)
                ns.event = event
                ns.body = moderation.signed(agent, project, body) if moderation.enabled(agent, project) else body
            out = _capture(operations.run, ns)
            return tool_result(out)

        if name == "issue_create":
            title = _check_str(arguments.get("title"), "title", nonempty=True)
            body = _check_str(arguments.get("body", ""), "body")
            labels = arguments.get("labels") or []
            if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
                raise SessionError("labels must be a list of label names.")
            for lbl in labels:
                clean(lbl)
            execute = _check_bool(arguments.get("execute", False), "execute")
            if moderation.enabled(agent, project) and body:
                body = moderation.signed(agent, project, body)
            out = _capture(issue.create_issue, agent, project, title, body, labels, execute)
            return tool_result(out)

        if name == "apply_labels":
            number = _check_pos_int(arguments.get("number"), "number")
            labels = arguments.get("labels")
            if not isinstance(labels, list) or not labels or not all(isinstance(x, str) for x in labels):
                raise SessionError("labels must be a nonempty list of label names.")
            for lbl in labels:
                clean(lbl)
            execute = _check_bool(arguments.get("execute", False), "execute")
            ns = SimpleNamespace(agent=agent, project=project, command="apply-labels",
                                 number=number, label=labels, execute=execute, task=None)
            out = _capture(operations.run, ns)
            return tool_result(out)

        if name == "branch_cleanup":
            branch = _check_str(arguments.get("branch"), "branch", nonempty=True)
            sha = _check_str(arguments.get("sha"), "sha", nonempty=True)
            execute = _check_bool(arguments.get("execute", False), "execute")
            ns = SimpleNamespace(agent=agent, project=project, command="branch-cleanup",
                                 branch=branch, sha=sha, execute=execute)
            out = _capture(operations.run, ns)
            return tool_result(out)

        if name == "task_update":
            action = arguments.get("action")
            if action not in ("task-claim", "task-assign", "task-status", "review-request", "review-result", "handoff", "escalate"):
                raise SessionError("Unsupported task action.")
            task_id = _check_str(arguments.get("task"), "task", nonempty=True)
            areas = arguments.get("areas") or []
            if not isinstance(areas, list) or not all(isinstance(a, str) for a in areas):
                raise SessionError("areas must be a list of relative paths.")
            note = arguments.get("note")
            if note is not None:
                note = _check_str(note, "note")
            ns = SimpleNamespace(agent=agent, project=project, command=action, task=task_id,
                                 area=areas, state=arguments.get("state"), note=note)
            if "to" in arguments and arguments["to"] is not None:
                ns.to = _check_str(arguments["to"], "to", nonempty=True)
            if "result" in arguments and arguments["result"] is not None:
                ns.result = _check_str(arguments["result"], "result", nonempty=True)
            out = _capture(team.run, ns)
            return tool_result(out)

        return tool_result(f"Unhandled Workforce tool: {name}", error=True)
    except SAFE_ERRORS as error:
        return tool_result(str(error), error=True)
    except Exception as error:
        return tool_result(f"Workforce operation failed ({type(error).__name__}).", error=True)


def reply(message, agent, project, actor, repository, workspace_override=None):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in message:
        return None
    response = {"jsonrpc": "2.0", "id": message["id"]}
    method = message.get("method")
    params = message.get("params", {})
    if not isinstance(params, dict):
        response["error"] = {"code": -32602, "message": "Invalid parameters"}
    elif method == "initialize":
        version = params.get("protocolVersion")
        response["result"] = {
            "protocolVersion": version if version in PROTOCOLS else PROTOCOLS[-1],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "ezhx-workforce", "version": __version__},
        }
    elif method == "ping":
        response["result"] = {}
    elif method == "tools/list":
        response["result"] = {"tools": TOOLS}
    elif method == "tools/call":
        response["result"] = call_tool(agent, project, actor, repository, params, workspace_override=workspace_override)
    else:
        response["error"] = {"code": -32601, "message": "Unknown method"}
    return response


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("agent", choices=AGENTS)
    parser.add_argument("project")
    parser.add_argument("--worktree", type=Path, default=None,
                        help="Optional verified linked worktree of the same registered repository")
    args = parser.parse_args(argv)
    workspace_override = args.worktree.resolve() if args.worktree else None
    try:
        identity, target = assignment(args.agent, args.project)
        if workspace_override is not None:
            identity = {**identity, "workspace": str(workspace_override)}
        workspace = verified_workspace(identity, target)
        if Path.cwd().resolve() != workspace:
            raise SessionError("The MCP server must start in its verified worktree.")
        verified_app_config(args.agent, identity, target)
        hub_rules.check_handoffs(identity, target)
    except (SessionError, OSError, ValueError) as error:
        print(str(error) if isinstance(error, SessionError) else "Workforce binding could not be verified.", file=sys.stderr)
        return 1

    actor, repository = identity["github_handle"], target["repository"]
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except (ValueError, UnicodeError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            response = reply(message, args.agent, args.project, actor, repository, workspace_override=workspace_override)
        if response is not None:
            print(json.dumps(response, ensure_ascii=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
