# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0

"""Read issues and pull requests, and comment on them."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import autonomy
from .auth import AGENTS
from .issue import IssueError, MAX_BODY, _target, _with_token, api_request

COMMANDS = {
    "issue-read": "Read an issue and its comments",
    "issue-search": "Find literal text in issue titles and bodies",
    "label-list": "List repository labels",
    "roadmap-read": "Read issues, milestones, open pull requests and recent merges as one JSON line, without code access",
    "pr-diff": "Show changed files and available patch hunks",
    "pr-read": "Read a pull request, its reviews and its comments",
    "issue-comment": "Preview or post an approved issue comment",
    "pr-comment": "Preview or post an approved pull request comment",
}
NUMBERED = ("issue-read", "issue-comment", "pr-diff", "pr-read", "pr-comment")
POSTING = ("issue-comment", "pr-comment")
PULL_SCOPED = ("pr-diff", "pr-read", "pr-comment")
# Everything roadmap-read needs besides issues. All of it is read-only, and none of it opens the code.
ROADMAP_ACCESS = {"pull_requests": "read", "checks": "read"}
ISSUES = """query($owner:String!,$name:String!,$after:String){repository(owner:$owner,name:$name){
  items:issues(first:100,after:$after,orderBy:{field:CREATED_AT,direction:DESC}){
    nodes{number title state createdAt closedAt milestone{number title} labels(first:30){nodes{name}}}
    pageInfo{hasNextPage endCursor}}}}"""
PULLS = """query($owner:String!,$name:String!){repository(owner:$owner,name:$name){
  open:pullRequests(first:50,states:OPEN,orderBy:{field:CREATED_AT,direction:ASC}){totalCount nodes{
    number title body isDraft mergeable reviewDecision headRefOid
    reviews(first:1){totalCount} closingIssuesReferences(first:30){nodes{number}}}}}}"""
MERGED = """query($owner:String!,$name:String!,$after:String){repository(owner:$owner,name:$name){
  items:pullRequests(first:100,after:$after,states:MERGED,orderBy:{field:UPDATED_AT,direction:DESC}){
    nodes{number title body mergedAt updatedAt} pageInfo{hasNextPage endCursor}}}}"""


def register(commands):
    for name, help_text in COMMANDS.items():
        parser = commands.add_parser(name, help=help_text)
        parser.add_argument("agent", choices=AGENTS)
        parser.add_argument("project")
        if name in NUMBERED:
            parser.add_argument("number", type=int)
        if name == "issue-search":
            parser.add_argument("query")
            parser.add_argument("--state", choices=("open", "closed", "all"), default="all")
        if name in POSTING:
            group = parser.add_mutually_exclusive_group(required=True)
            group.add_argument("--body")
            group.add_argument("--body-file", type=Path)
            parser.add_argument("--execute", action="store_true", help="Post the previewed in-scope comment")


def pages(token, path, **params):
    page = 1
    while True:
        batch = api_request("GET", path, token, params=dict(params, page=page, per_page=100))
        yield from batch
        if len(batch) < 100:
            return
        page += 1


def emit(value):
    print(json.dumps(value, ensure_ascii=True))


def _refs(pattern, text):
    """Issue or PR numbers in the part of the text after the pattern, up to the end of that sentence."""
    found = []
    for match in re.finditer(pattern + r"([^.\n]*)", text or "", re.I):
        found += [int(n) for n in re.findall(r"#(\d+)", match[1])]
    return sorted(set(found))


def _query(token, query, **variables):
    response = api_request("POST", "/graphql", token, json={"query": query, "variables": variables})
    data = (response.get("data") or {}).get("repository")
    if response.get("errors") or not data:
        # Name the kind of error and the field only. GitHub's own message stays out of the output.
        kinds = sorted({f"{e.get('type') or 'ERROR'} at {'.'.join(str(p) for p in e.get('path') or [] if isinstance(p, str)) or 'query'}"
                        for e in response.get("errors") or []})
        raise IssueError("GitHub could not answer the roadmap query. " + "; ".join(kinds[:3]))
    return data


def _check(token, repo, pull, check_names=("checks",)):
    """The result of required checks on the newest commit: success, failure, pending or missing."""
    all_runs = []
    for name in check_names:
        runs = api_request("GET", f"/repos/{repo}/commits/{pull['headRefOid']}/check-runs", token,
                           params={"check_name": name, "filter": "latest", "per_page": 100})["check_runs"]
        if not runs:
            return "missing"
        all_runs.extend(runs)
    if any(run["status"] != "completed" for run in all_runs):
        return "pending"
    return "success" if all(run["conclusion"] == "success" for run in all_runs) else "failure"


def roadmap(token, repo, days=14, check_names=("checks",)):
    """Issues, open pull requests and recent merges. Descriptions stay here: only the numbers they name leave."""
    owner, name = repo.split("/")
    where = {"owner": owner, "name": name}
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    issues, after = [], None
    while True:
        page = _query(token, ISSUES, **where, after=after)["items"]
        issues += [{"n": i["number"], "title": i["title"], "open": i["state"] == "OPEN",
                    "created": i["createdAt"], "closed": i["closedAt"],
                    "milestone": (i["milestone"] or {}).get("title"),
                    "labels": [label["name"] for label in i["labels"]["nodes"]]} for i in page["nodes"]]
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    data = _query(token, PULLS, **where)
    if data["open"]["totalCount"] > len(data["open"]["nodes"]):
        raise IssueError("Too many open pull requests to read at once.")
    fixes, part = r"\b(?:fix(?:es|ed)?|close[sd]?|resolve[sd]?)\b(?=\s+#)", r"\bpart of\b(?=\s+#)"
    with ThreadPoolExecutor(4) as pool:
        checks = list(pool.map(lambda pull: _check(token, repo, pull, check_names), data["open"]["nodes"]))
    pulls = [{"n": p["number"], "title": p["title"], "draft": p["isDraft"], "checks": check,
              "mergeable": p["mergeable"], "review": p["reviewDecision"], "reviews": p["reviews"]["totalCount"],
              "closes": sorted(i["number"] for i in p["closingIssuesReferences"]["nodes"]),
              "fixes": _refs(fixes, p["body"]), "part": _refs(part, p["body"]),
              "after": _refs(r"\bmerge after\b", p["body"])} for p, check in zip(data["open"]["nodes"], checks)]
    merged, after = [], None
    while True:
        page = _query(token, MERGED, **where, after=after)["items"]
        merged += [{"n": p["number"], "title": p["title"], "at": p["mergedAt"],
                    "issues": sorted(set(_refs(fixes, p["body"]) + _refs(part, p["body"])
                                         + [int(n) for n in re.findall(r"#(\d+)", p["title"])]))}
                   for p in page["nodes"] if p["mergedAt"] >= since]
        # Newest change first, and nothing merges after its last change, so older pages can't matter.
        if not page["pageInfo"]["hasNextPage"] or page["nodes"][-1]["updatedAt"] < since:
            break
        after = page["pageInfo"]["endCursor"]
    return {"repository": repo, "read": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "issues": issues, "pulls": pulls, "merged": sorted(merged, key=lambda p: p["at"], reverse=True)}


def run(args):
    cmd = args.command
    number = getattr(args, "number", None)
    if number is not None and number < 1:
        raise IssueError("Use a positive number.")
    identity, config, key, repo = _target(args.agent, args.project)
    actor = identity["github_handle"]
    print(f"GitHub App: {actor} | Repository: {repo}")
    details = {"number": number} if number else {}
    posting = cmd in POSTING
    if posting:
        try:
            body = args.body_file.read_text(encoding="utf-8-sig") if args.body_file else args.body
        except (OSError, UnicodeError) as error:
            raise IssueError("Could not read UTF-8 comment file.") from error
        if not body.strip() or len(body) > MAX_BODY:
            raise IssueError(f"Use a nonblank comment up to {MAX_BODY} characters.")
        print(f"{'Pull request' if cmd == 'pr-comment' else 'Issue'} #{number} comment:")
        emit(body)
        if not args.execute:
            print("Local preview only. Use --execute for an in-scope comment.")
            return 0
    if cmd == "issue-search" and not args.query.strip():
        raise IssueError("Supply search text.")

    def work(token, endpoint, state):
        path = f"{endpoint}/issues/{number}"
        if cmd == "pr-diff":
            pull = f"{endpoint}/pulls/{number}"
            expected = api_request("GET", pull, token)["changed_files"]
            count = 0
            for file in pages(token, pull + "/files"):
                count += 1
                emit([file["status"], file.get("previous_filename"), file["filename"]])
                patch = file.get("patch") or "[Patch unavailable from GitHub]"
                print(patch.replace("\x1b", "\\x1b").encode("ascii", "backslashreplace").decode())
            if count != expected:
                raise IssueError(f"Incomplete diff. Received {count} of {expected} files.")
        elif cmd in ("pr-read", "pr-comment"):
            pull = f"{endpoint}/pulls/{number}"
            item = api_request("GET", pull, token)
            if item.get("number") != number:
                raise IssueError("Expected the requested pull request.")
            if cmd == "pr-comment":
                if item.get("state") != "open":
                    raise IssueError("Comment only on an open pull request.")
                state["status"] = "unconfirmed"
                result = api_request("POST", path + "/comments", token, json={"body": body})
                if (result.get("user", {}).get("login", "").casefold() != actor.casefold()
                        or result.get("body") != body or type(result.get("id")) is not int
                        or not result.get("issue_url", "").endswith(path)):
                    raise IssueError("Unconfirmed comment. Check the pull request before retrying.")
                details["comment_id"] = result["id"]
                print(f"https://github.com/{repo}/pull/{number}#issuecomment-{result['id']}")
            else:
                emit([number, item["state"], item.get("draft"), item.get("merged"), item["title"],
                      item["user"]["login"], item["head"]["ref"], item["head"]["sha"],
                      item["base"]["ref"], item.get("body")])
                for review_item in pages(token, pull + "/reviews"):
                    emit(["review", review_item.get("submitted_at"), review_item["user"]["login"],
                          review_item["state"], review_item.get("body")])
                for comment in pages(token, pull + "/comments"):
                    emit(["review-comment", comment["created_at"], comment["user"]["login"],
                          comment.get("path"), comment.get("line"), comment["body"]])
                for comment in pages(token, path + "/comments"):
                    emit(["comment", comment["created_at"], comment["user"]["login"], comment["body"]])
        elif cmd == "label-list":
            for label in pages(token, endpoint + "/labels"):
                emit([label["name"], label["color"], label.get("description")])
        elif cmd == "roadmap-read":
            emit(roadmap(token, repo, check_names=autonomy.required_checks(args.project) or ("checks",)))
        elif cmd == "issue-search":
            query = args.query.casefold()
            for item in pages(token, endpoint + "/issues", state=args.state):
                if "pull_request" not in item and any(
                    query in (item.get(field) or "").casefold() for field in ("title", "body")
                ):
                    emit([item["number"], item["state"], item["title"], item["html_url"]])
        else:
            item = api_request("GET", path, token)
            if item.get("number") != number or "pull_request" in item:
                raise IssueError("Expected the requested issue. Pull requests are excluded.")
            if posting:
                state["status"] = "unconfirmed"
                result = api_request("POST", path + "/comments", token, json={"body": body})
                if (result.get("user", {}).get("login", "").casefold() != actor.casefold()
                        or result.get("body") != body or type(result.get("id")) is not int
                        or not result.get("issue_url", "").endswith(path)):
                    raise IssueError("Unconfirmed comment. Check the issue before retrying.")
                details["comment_id"] = result["id"]
                print(f"https://github.com/{repo}/issues/{number}#issuecomment-{result['id']}")
            else:
                emit([number, item["state"], item["title"], item["user"]["login"],
                      [label["name"] for label in item["labels"]], item["body"]])
                for comment in pages(token, path + "/comments"):
                    emit([comment["created_at"], comment["user"]["login"], comment["body"]])
        state["status"] = "success"

    _with_token(args.agent, cmd.replace("-", "."), repo, config, key, details, work,
                scope="pull_requests" if cmd in PULL_SCOPED else "issues",
                access="write" if posting else "read",
                extra=ROADMAP_ACCESS if cmd == "roadmap-read" else None)
    return 0
