"""A pretend gh program. It keeps what it was asked in a file, and answers as GitHub does. It never contacts anything."""
import json
import sys
from pathlib import Path

notes = Path(sys.argv[1])
known = json.loads(notes.read_text())
if sys.argv[2:4] == ["auth", "git-credential"]:
    raise SystemExit(0)
path, send = sys.argv[3], json.loads(sys.stdin.read()) if "POST" in sys.argv else None
known["asked"].append([path, send])
notes.write_text(json.dumps(known))
status, answer = 200, None
if path == "graphql":
    asks, given = send["query"], send["variables"]
    talk = known.setdefault("talk", [])
    if known.get("lost") and "addDiscussionComment" in asks:
        status, answer = 502, {"data": None, "errors": [{"message": "Something went wrong"}]}
    elif "createDiscussion" in asks:
        answer = {"createDiscussion": {"discussion": {"id": "D1", "number": 3, "url": "https://github.com/Me/Thing/discussions/3"}}}
    elif "addDiscussionComment" in asks:
        talk.append({"id": f"C{len(talk)}", "url": f"https://github.com/Me/Thing/discussions/3#c{len(talk)}", "body": given["body"], "author": {"__typename": "User", "login": known["login"]}, "replies": {"nodes": []}})
        answer = {"addDiscussionComment": {"comment": {"id": talk[-1]["id"]}}}
    elif "closeDiscussion" in asks:
        known["closed"], answer = True, {"closeDiscussion": {"discussion": {"closed": True}}}
    elif "comments(" in asks:
        answer = {"node": {"closed": known.get("closed", False), "repository": {"isPrivate": known["private"]}, "comments": {"nodes": talk}}}
    else:
        answer = {"viewer": {"login": known["login"]}, "repository": {"id": "R1", "nameWithOwner": "Me/Thing", "isPrivate": known["private"], "hasDiscussionsEnabled": known.get("on", True),
                  "discussionCategories": {"nodes": [{"id": "K0", "name": "General"}, *([{"id": "K1", "name": "Agent Lounge"}] if known.get("on", True) else [])]}}}
    answer = answer if status != 200 else {"data": answer}
    notes.write_text(json.dumps(known))
elif path == "user":
    answer = {"login": known["login"]}
elif path.casefold() == "repos/me/thing":  # as GitHub does, whatever the capitals
    answer = {"full_name": "Me/Thing", "default_branch": "main", "private": known["private"], "permissions": {"push": known["push"]}}
elif path == "repos/Me/Thing/git/ref/heads/main":
    answer = {"object": {"sha": known["main"]}}
elif path.startswith("repos/Me/Thing/pulls?"):
    answer = [{"html_url": known["open"]}] if known.get("open") else []
elif path == "repos/Me/Thing/pulls" and known.get("refuse"):
    status, answer = 422, {"message": "Validation Failed", "errors": [{"message": known["refuse"]}], "status": "422"}
elif path == "repos/Me/Thing/pulls":
    known["open"] = "https://github.com/Me/Thing/pull/7"
    notes.write_text(json.dumps(known))
    answer = {"html_url": known["open"]}
else:
    status, answer = 404, {"message": "Not Found", "status": "404"}
print(json.dumps(answer))
raise SystemExit(status != 200)
