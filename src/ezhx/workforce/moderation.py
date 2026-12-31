# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0

"""Generic, registry-configured discussion and repository moderation commands.

A project opts in by setting a "moderation" block in workforce.json:
  "moderation": {
    "enabled": true,
    "signature_prefix": "Posted by ",
    "discussion_categories": {"Agent Lounge": "DIC_...", ...},
    "create_categories": ["Agent Lounge", ...],
    "vote_categories": ["Agent Votes"]
  }
"""

import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import quote

from . import autonomy
from .audit import audit
from .auth import REGISTRY_AGENTS
from .issue import _checked_labels, _target, _with_token, api_request
from .operations import pinned, require
from .owner_post import graphql
from .review import emit
from .safety import clean

READ = ("thread-list", "discussion-categories", "discussion-list", "discussion-read", "discussion-wait")
POST = ("discussion-create", "discussion-comment", "discussion-reply")
LOCK = ("issue-lock", "pr-lock", "discussion-lock")
CLOSE = "discussion-close"
WAIT_SECONDS = 60
COMMANDS = READ + POST + LOCK + (
    CLOSE,
    "issue-assign", "issue-moderate", "issue-milestone", "milestone-update",
    "label-update", "thread-resolve", "moderation-flag",
)

META = "id number title url category{id name} locked closed updatedAt comments{totalCount}"
COMMENT = "id url body createdAt author{__typename login}"


def config_for(project):
    cfg = autonomy.project_config(project).get("moderation")
    return cfg if isinstance(cfg, dict) and cfg.get("enabled") is True else None


def enabled(agent, project):
    return bool(config_for(project)) and agent in autonomy.autonomous_agents()


def _agent_short_name(agent):
    entry = REGISTRY_AGENTS.get(agent) or {}
    name = str(entry.get("name") or agent).split()
    return name[0] if name else agent


def signed(agent, project, body):
    cfg = config_for(project) or {}
    prefix = cfg.get("signature_prefix")
    body = clean(body or "").strip()
    if not prefix:
        require(len(body) <= 60000, "Body too long.")
        return body
    mark = f"{prefix}{_agent_short_name(agent)}"
    pattern = re.compile(r"^\s*(?:[\u2014-]\s*)?" + re.escape(prefix), re.I)
    require(not any(pattern.match(line) and line.strip() != mark for line in body.splitlines()),
            "Conflicting signature.")
    if body.splitlines()[-1:] != [mark]:
        body = (body + "\n\n" + mark).strip()
    require(len(body) <= 60000, "Signed body too long.")
    return body


def prepare(args):
    """Screen existing CLI posting paths before any preview or write when moderation is enabled."""
    if not enabled(getattr(args, "agent", None), getattr(args, "project", None)):
        return
    if args.command not in ("issue", "issue-comment", "pr-comment", "draft-pr", "pr-edit", "review-submit", "apply-labels"):
        return
    clean(getattr(args, "title", None))
    for label in getattr(args, "label", []) or []:
        clean(label)
    if getattr(args, "body_file", None):
        args.body = Path(args.body_file).read_text(encoding="utf-8-sig")
        args.body_file = None
    if getattr(args, "body", None) is not None:
        if args.command not in ("issue", "draft-pr"):
            require(args.body.strip(), "Empty post.")
        args.body = signed(args.agent, args.project, args.body)


def register(commands):
    for cmd in COMMANDS:
        p = commands.add_parser(cmd)
        autonomy.common(p)
        if cmd not in ("discussion-categories", "discussion-list", "discussion-create", "label-update"):
            p.add_argument("number", type=int)
        if cmd not in READ:
            p.add_argument("--execute", action="store_true")
        if cmd in POST:
            group = p.add_mutually_exclusive_group(required=True)
            group.add_argument("--body")
            group.add_argument("--body-file", type=Path)
        elif cmd not in READ and cmd != CLOSE:
            p.add_argument("--reason", required=True)
        if cmd == "discussion-wait":
            p.add_argument("--since", required=True, help="createdAt of the newest post you have read")
            p.add_argument("--minutes", type=int, choices=range(1, 9), default=8)
        if cmd in ("pr-lock", "thread-resolve", "thread-list"):
            p.add_argument("--sha", required=True)
        if cmd == "discussion-create":
            p.add_argument("--category", required=True)
            p.add_argument("--title", required=True)
        if cmd == "discussion-reply":
            p.add_argument("--reply-to", required=True)
        if cmd in LOCK:
            p.add_argument("--kind", choices=["spam", "abuse"], required=True)
        if cmd == "issue-assign":
            p.add_argument("--login", required=True)
        if cmd == "issue-moderate":
            p.add_argument("--action", choices=["duplicate", "resolved", "reopen"], required=True)
            p.add_argument("--duplicate-of", type=int)
        if cmd == "issue-milestone":
            p.add_argument("--milestone", type=int, required=True)
        if cmd == "milestone-update":
            p.add_argument("--state", choices=["open", "closed"], required=True)
        if cmd == "label-update":
            p.add_argument("--label", required=True)
            p.add_argument("--color", required=True)
            p.add_argument("--description", required=True)
        if cmd == "thread-resolve":
            p.add_argument("--thread", required=True)
        if cmd == "moderation-flag":
            p.add_argument("--type", required=True, choices=["discussion", "issue", "pr"])


def _repo_root(repo):
    owner, name = repo.split("/", 1)
    return f'root:repository(owner:{json.dumps(owner)},name:{json.dumps(name)})'


def nodes(token, prefix, field, fields):
    cursor = None
    while True:
        data = graphql(token, "query($after:String){" + prefix + "{items:" + field +
                       "(first:50,after:$after){nodes{" + fields + "} pageInfo{hasNextPage endCursor}}}}"
                       + ("}" if "... on" in prefix else ""), after=cursor)
        page = data["root"]["items"]
        yield from page["nodes"]
        info = page["pageInfo"]
        if not info["hasNextPage"]:
            return
        require(info["endCursor"] and info["endCursor"] != cursor, "Invalid page cursor.")
        cursor = info["endCursor"]


def children(token, node, kind, field, fields):
    require(re.fullmatch(r"[\w=-]+", node), "Invalid node ID.")
    return nodes(token, 'root:node(id:"' + node + '") {... on ' + kind, field, fields)


def discussion(token, repo, number):
    item = graphql(token, "query($n:Int!){" + _repo_root(repo) + "{discussion(number:$n){" + META +
                   " body createdAt author{__typename login} poll{question options(first:10){nodes{option}}}}}}",
                   n=number)["root"]["discussion"]
    require(item and item["number"] == number, "Discussion not found.")
    return item


def allowed_category(item, cfg):
    categories = cfg.get("discussion_categories") or {}
    name = item["category"]["name"]
    require(name in categories and item["category"]["id"] == categories[name], "Maintainer-only category.")
    require(not item["locked"] and not item["closed"], "Discussion locked or closed.")


def by_bot(row, actor):
    author = row.get("author") or {}
    return author.get("__typename") == "Bot" and author.get("login") in (actor, actor.removesuffix("[bot]"))


def posts(token, item):
    for row in children(token, item["id"], "Discussion", "comments", COMMENT):
        yield None, row
        for reply in children(token, row["id"], "DiscussionComment", "replies", COMMENT):
            yield row["id"], reply


def show(found):
    for parent, row in found:
        emit({"parent": parent, "reply": row} if parent else row)


def signoffs(item, rows, project):
    cfg = config_for(project) or {}
    prefix = cfg.get("signature_prefix") or ""
    handles = {a: (REGISTRY_AGENTS.get(a) or {}).get("github_handle", "") for a in autonomy.autonomous_agents()}

    def agent_of(row):
        return next((a for a, h in handles.items() if h and by_bot(row, h)), None)

    latest = {agent_of(row): row for row in sorted(rows, key=lambda row: row["createdAt"])}
    latest.pop(None, None)
    starter = agent_of(item)
    named = re.search(r"^\W*Needed:(.*)$", item["body"], re.M | re.I)
    needed = {a for a in handles if named and re.search(r"\b" + re.escape(a) + r"\b", named[1], re.I)} or set(handles)
    if starter:
        needed.add(starter)

    def done(agent):
        mark = f"{prefix}{_agent_short_name(agent)}" if prefix else None
        lines = [x.strip() for x in latest.get(agent, {"body": ""})["body"].splitlines()]
        lines = [x for x in lines if x and x != mark]
        return bool(lines and re.match(r"\W*Done:\W*\w", lines[-1], re.I))

    return dict(
        starter=starter,
        done=sorted(a for a in latest if done(a)),
        waiting_on=sorted(a for a in needed if not done(a)),
        decision_needed=bool(starter in latest and re.search(r"^\W*Decision needed:", latest[starter]["body"], re.M | re.I)),
    )


def reserve_post(actor, fields):
    key = hashlib.sha256(json.dumps([actor, fields], sort_keys=True).encode()).hexdigest()
    with autonomy.transaction() as db:
        db.execute("CREATE TABLE IF NOT EXISTS discussion_posts(key TEXT PRIMARY KEY)")
        cursor = db.execute("INSERT OR IGNORE INTO discussion_posts VALUES(?)", (key,))
        require(cursor.rowcount == 1, "Already attempted. Verify delivery before retrying.")


def lock_node(a, token, item, state):
    require(not item["locked"], "Already locked.")
    if a.execute:
        autonomy.running()
        state["status"] = "unconfirmed"
        node = graphql(
            token,
            "mutation($i:LockLockableInput!){lockLockable(input:$i){lockedRecord{locked}}}",
            i={"lockableId": item["id"], **({"lockReason": "SPAM"} if a.kind == "spam" else {})},
        )
        require(node["lockLockable"]["lockedRecord"]["locked"], "Lock unconfirmed.")


def discussions(a, token, repo, actor, body, cfg, state, details):
    cmd = a.command
    root_q = _repo_root(repo)
    categories_cfg = cfg.get("discussion_categories") or {}
    create_cats = tuple(cfg.get("create_categories") or ())
    if cmd == "discussion-list":
        for row in nodes(token, root_q, "discussions", META):
            emit(row)
        return
    if cmd == "discussion-wait":
        deadline = time.monotonic() + a.minutes * 60
        while True:
            autonomy.running()
            item = discussion(token, repo, a.number)
            found = list(posts(token, item))
            new = [(parent, row) for parent, row in found if row["createdAt"] > a.since and not by_bot(row, actor)]
            ended = item["closed"] or item["locked"]
            if new or ended or time.monotonic() + WAIT_SECONDS > deadline:
                show(new)
                emit({"new_posts": len(new), "ended": ended, "signoffs": signoffs(item, [r for _, r in found], a.project)})
                return
            time.sleep(WAIT_SECONDS)
    if cmd in ("discussion-categories", "discussion-create"):
        categories = list(nodes(token, root_q, "discussionCategories", "id name"))
        if cmd == "discussion-categories":
            emit(categories)
            return
        require(a.category in create_cats and 0 < len(a.title.strip()) <= 256 and len(a.title.splitlines()) == 1,
                "Invalid category or title.")
        matches = [c for c in categories if c["name"] == a.category and c["id"] == categories_cfg.get(a.category)]
        require(len(matches) == 1, "Unknown category.")
        repo_id = graphql(token, "query{" + root_q + "{id}}")["root"]["id"]
        fields = dict(repositoryId=repo_id, categoryId=matches[0]["id"], title=clean(a.title), body=body)
        mutation, result, selection = "createDiscussion", "discussion", "id url body author{__typename login} title category{id}"
        for row in nodes(token, root_q, "discussions", META):
            require(row["title"] != a.title or row["category"]["id"] != fields["categoryId"], "Title already exists.")
    else:
        item = discussion(token, repo, a.number)
        if cmd == "discussion-read":
            emit(item)
            found = list(posts(token, item))
            show(found)
            emit({"signoffs": signoffs(item, [r for _, r in found], a.project)})
            return
        allowed_category(item, cfg)
        if cmd == CLOSE:
            lounge_cat = cfg.get("close_category", "Agent Lounge")
            require(item["category"]["name"] == lounge_cat, f"Only {lounge_cat} threads can be closed.")
            rows = [row for _, row in posts(token, item)]
            status = signoffs(item, rows, a.project)
            emit({"close": item["url"], "signoffs": status})
            require(status["starter"] == a.agent, "Only the agent who started the thread can close it.")
            require(not status["waiting_on"], "Waiting for sign-off: " + ", ".join(status["waiting_on"]) + ".")
            require(not status["decision_needed"], "The owner's decision is needed. Leave the thread open.")
            own = max(row["createdAt"] for row in rows if by_bot(row, actor))
            require(not any(row["createdAt"] >= own and (row.get("author") or {}).get("__typename") != "Bot" for row in rows),
                    "A person posted after your sign-off. Read and answer it first.")
            if a.execute:
                autonomy.running()
                state["status"] = "unconfirmed"
                data = graphql(token, "mutation($i:CloseDiscussionInput!){closeDiscussion(input:$i){discussion{id closed}}}",
                               i={"discussionId": item["id"], "reason": "RESOLVED"})
                require(data["closeDiscussion"]["discussion"] == {"id": item["id"], "closed": True}, "Close unconfirmed.")
            return
        if cmd == "discussion-lock":
            require(item["category"]["name"] in create_cats, "Votes permits comments only.")
            return lock_node(a, token, item, state)
        fields = dict(discussionId=item["id"], body=body)
        mutation, result, selection = "addDiscussionComment", "comment", COMMENT + " discussion{id} replyTo{id}"
        parent = getattr(a, "reply_to", None)
        found = False
        for row in children(token, item["id"], "Discussion", "comments", COMMENT):
            if row["id"] == parent:
                found = True
            if not parent or row["id"] == parent:
                if not parent and body and row["body"] == body and by_bot(row, actor):
                    details["url"] = row["url"]
                    state["status"] = "verified_existing"
                    emit({"already_posted": row["url"]})
                    return
            if row["id"] == parent:
                for reply in children(token, row["id"], "DiscussionComment", "replies", COMMENT):
                    if reply["body"] == body and by_bot(reply, actor):
                        details["url"] = reply["url"]
                        state["status"] = "verified_existing"
                        emit({"already_replied": reply["url"]})
                        return
        if cmd == "discussion-reply":
            require(found, "Reply parent must be a top-level comment in this discussion.")
            fields["replyToId"] = parent
        latest = discussion(token, repo, a.number)
        allowed_category(latest, cfg)
        require(latest["id"] == item["id"] and latest["category"] == item["category"], "Discussion moved.")
    emit(fields)
    if not a.execute:
        return
    autonomy.running()
    state["status"] = "unconfirmed"
    query = ("mutation($i:" + mutation[0].upper() + mutation[1:] + "Input!){" + mutation +
             "(input:$i){" + result + "{" + selection + "}}}")
    reserve_post(actor, fields)
    posted = graphql(token, query, i=fields)[mutation][result]
    require(by_bot(posted, actor) and posted["body"] == body, "Unconfirmed post.")
    if result == "discussion":
        require(posted["category"]["id"] == fields["categoryId"] and posted["title"] == a.title, "Unconfirmed discussion.")
    else:
        require(posted["discussion"]["id"] == item["id"] and (posted["replyTo"] or {}).get("id") == parent,
                "Unconfirmed comment.")
    details["url"] = posted["url"]
    emit(posted["url"])


def moderate(a, token, root, repo, actor, state):
    cmd = a.command
    n = getattr(a, "number", None)
    path = root + "/issues/" + str(n)
    method = "PATCH"
    if cmd == "label-update":
        name = _checked_labels([clean(a.label)])[0]
        require(re.fullmatch("[a-fA-F0-9]{6}", a.color) and len(clean(a.description)) <= 100, "Invalid label.")
        path = root + "/labels/" + quote(name, safe="")
        require(api_request("GET", path, token)["name"] == name, "Unknown label.")
        payload = dict(color=a.color.lower(), description=a.description)
    elif cmd == "milestone-update":
        path = root + "/milestones/" + str(n)
        milestone = api_request("GET", path, token)
        require(milestone["number"] == n and milestone["state"] != a.state, "Check milestone.")
        require(a.state != "closed" or milestone["open_issues"] == 0, "Unfinished milestone.")
        payload = dict(state=a.state)
    elif cmd in ("pr-lock", "thread-resolve", "thread-list"):
        pull = root + "/pulls/" + str(n)
        item = api_request("GET", pull, token)
        pinned(item, a, repo)
        if cmd == "thread-list":
            for row in children(token, item["node_id"], "PullRequest", "reviewThreads",
                                "id isResolved viewerCanResolve path line"):
                emit(row)
                for comment in children(token, row["id"], "PullRequestReviewThread", "comments", COMMENT):
                    emit(comment)
            return
        if cmd == "thread-resolve":
            threads = children(token, item["node_id"], "PullRequest", "reviewThreads", "id isResolved viewerCanResolve")
            thread = next((t for t in threads if t["id"] == a.thread), None)
            require(thread and not thread["isResolved"] and thread["viewerCanResolve"], "Wrong or closed thread.")
            comments = list(children(token, a.thread, "PullRequestReviewThread", "comments", "author{__typename login}"))
            require(len(comments) > 1 and by_bot(comments[-1], actor), "Address the thread yourself first.")
            if a.execute:
                pinned(api_request("GET", pull, token), a, repo)
                autonomy.running()
                state["status"] = "unconfirmed"
                data = graphql(token, "mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{id isResolved}}}",
                               id=a.thread)
                require(data["resolveReviewThread"]["thread"] == {"id": a.thread, "isResolved": True},
                        "Resolution unconfirmed.")
            return
    else:
        item = api_request("GET", path, token)
        require(item["number"] == n and "pull_request" not in item, "Expected issue.")
        if cmd == "issue-assign":
            require(re.fullmatch(r"[A-Za-z0-9-]{1,39}(?:\[bot\])?", a.login), "Invalid assignee.")
            require(a.login not in [x["login"] for x in item["assignees"]], "Already assigned.")
            method, path, payload = "POST", path + "/assignees", {"assignees": [a.login]}
        elif cmd == "issue-milestone":
            require(a.milestone > 0, "Invalid milestone.")
            milestone = api_request("GET", root + "/milestones/" + str(a.milestone), token)
            require(milestone["state"] == "open", "Expected open milestone.")
            payload = dict(milestone=a.milestone)
        elif cmd == "issue-moderate":
            reopen = a.action == "reopen"
            require(item["state"] == ("closed" if reopen else "open"), "Unexpected issue state.")
            if a.action == "duplicate":
                other = a.duplicate_of
                require(other and other > 0 and other != n, "Specify a different --duplicate-of issue.")
                ref = api_request("GET", root + "/issues/" + str(other), token)
                require("pull_request" not in ref and ref["number"] == other, "Expected canonical issue.")
            payload = dict(state="open" if reopen else "closed",
                           state_reason={"resolved": "completed", "duplicate": "not_planned", "reopen": "reopened"}[a.action])
        else:
            require(cmd == "issue-lock", "Unsupported operation.")
    if cmd in ("pr-lock", "issue-lock"):
        require(not item["locked"], "Already locked.")
        if a.execute:
            autonomy.running()
            state["status"] = "unconfirmed"
            api_request("PUT", path + "/lock", token, json={"lock_reason": "spam"} if a.kind == "spam" else {})
            require(api_request("GET", path, token)["locked"], "Lock unconfirmed.")
        return
    emit(payload)
    if not a.execute:
        return
    autonomy.running()
    state["status"] = "unconfirmed"
    result = api_request(method, path, token, json=payload)
    if cmd == "issue-assign":
        require(a.login in [x["login"] for x in result["assignees"]], "Assignment unconfirmed.")
    elif cmd == "issue-milestone":
        require((result["milestone"] or {}).get("number") == a.milestone, "Milestone unconfirmed.")
    else:
        require(all(result.get(k) == v for k, v in payload.items()), "Update unconfirmed.")


def run(a):
    cfg = config_for(a.project)
    require(cfg and a.agent in autonomy.autonomous_agents(), "Moderation is not enabled for this agent and project.")
    autonomy.registered(a.agent, a.project)
    identity, config, key, repo = _target(a.agent, a.project)
    actor = identity["github_handle"]
    require(getattr(a, "number", 1) > 0, "Positive number required.")
    cmd = a.command
    execute = getattr(a, "execute", False)
    details = {k: clean(v) if isinstance(v, str) else v for k, v in vars(a).items()
               if k not in ("agent", "project", "command", "body", "body_file", "execute") and v is not None}
    if hasattr(a, "sha"):
        require(re.fullmatch("[a-f0-9]{40}", a.sha), "Full SHA required.")
    if hasattr(a, "since"):
        require(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", a.since),
                "Use the createdAt time of the newest post you have read.")
    if hasattr(a, "reason"):
        require(8 <= len(a.reason.strip()) <= 400, "Give a brief reason and evidence.")
    body = None
    if cmd in POST:
        raw = a.body_file.read_text(encoding="utf-8-sig") if a.body_file else a.body
        require(raw.strip(), "Empty post.")
        body = signed(a.agent, a.project, raw)
        details["digest"] = hashlib.sha256(body.encode()).hexdigest()
    emit([actor, repo, cmd, details])
    if cmd == "moderation-flag":
        if execute:
            autonomy.running()
            audit(a.agent, cmd, repo, "owner_review_requested", **details)
        return 0
    scope = "discussions" if cmd.startswith("discussion-") else (
        "pull_requests" if cmd in ("pr-lock", "thread-resolve", "thread-list") else "issues")

    def work(token, root, state):
        if scope == "discussions":
            discussions(a, token, repo, actor, body, cfg, state, details)
        else:
            moderate(a, token, root, repo, actor, state)
        if state["status"] == "verified_existing":
            return
        state["status"] = "success" if execute or cmd in READ else "preview"

    _with_token(a.agent, cmd, repo, config, key, details, work, scope=scope,
                access="write" if execute else "read")
    return 0
