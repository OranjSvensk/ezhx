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
if path == "user":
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
