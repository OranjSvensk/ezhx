"""Send a change you kept to GitHub, as a new branch and a draft pull request.

It uses GitHub's own gh program and the account you signed in to there, and never sees the
sign-in itself. Nothing here can merge, force a push or push to the main branch.
"""

import json
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote

from .core.model import HarnessError
from .core.safety import secrets_in
from .process import NO_WINDOW, child_env, find
from .workspace import git, name_statuses, problems

REPOSITORY = re.compile(r"(?:https://(?:[^/@\s]+@)?github\.com/|(?:ssh://)?git@github\.com[:/])([A-Za-z0-9-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?", re.I)
NEVER = {"main", "master", "head"}
MOST, SECONDS, EMPTY = 100, 240, "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
PROTOCOL = "https"  # the only way out


def program():
    path = find("gh")
    if not path:
        raise HarnessError("GitHub's gh program isn't installed. Get it from https://cli.github.com, then run: gh auth login")
    return [path]


def address(repository):
    return f"https://github.com/{repository}.git"


def _env():
    return {**child_env(), "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GH_HOST": "github.com"}


def _ask(path, send=None):
    """One question to GitHub. Returns its answer, or None when there is no such thing."""
    try:
        done = subprocess.run([*program(), "api", path, *(["--method", "POST", "--input", "-"] if send else [])], env=_env(), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60, creationflags=NO_WINDOW, **({"input": json.dumps(send)} if send else {"stdin": subprocess.DEVNULL}))
        found = json.loads(done.stdout) if done.stdout.strip() else {}
    except (OSError, subprocess.TimeoutExpired):
        raise HarnessError("GitHub couldn't be reached.") from None
    except ValueError:
        raise HarnessError("GitHub's answer couldn't be read.") from None
    if done.returncode:
        status = str(found.get("status") or "") if isinstance(found, dict) else ""
        if status == "404":
            return None
        if status == "401" or not (status or isinstance(found, dict) and found.get("errors")):
            raise HarnessError("GitHub didn't answer. Check your sign-in with: gh auth status")
        more = "; ".join(str(each.get("message")) for each in found.get("errors") or [] if isinstance(each, dict) and each.get("message"))
        raise HarnessError(f"GitHub said: {more or found.get('message') or 'no reason given'}"[:400])
    return found


def graph(question, **given):
    """One question to GitHub's other interface, the only one that knows about Discussions."""
    found = (_ask("graphql", {"query": question, "variables": given}) or {}).get("data")
    if not found or not any(found.values()):
        raise HarnessError("GitHub's answer couldn't be read.")
    return found


def origin(repo):
    """The project's repository on GitHub, as owner/name."""
    try:
        found = REPOSITORY.fullmatch(git("-C", repo, "remote", "get-url", "origin"))
    except HarnessError:
        found = None
    if not found:
        raise HarnessError("This project isn't connected to GitHub. Its origin has to be a github.com repository.")
    return found[1]


def _transport(repo, *args):
    """Run Git from an empty folder of its own, so nothing in the project's settings can send your sign-in elsewhere."""
    helper = "!" + " ".join(shlex.quote(part) for part in [Path(program()[0]).as_posix(), *program()[1:]]) + " auth git-credential"
    settings = {"credential.helper": helper, "http.followRedirects": "false", "http.sslVerify": "true", "core.hooksPath": os.devnull}
    env = {**_env(), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_ALLOW_PROTOCOL": PROTOCOL,
           "GIT_ALTERNATE_OBJECT_DIRECTORIES": git("-C", repo, "rev-parse", "--path-format=absolute", "--git-path", "objects"), "GIT_CONFIG_COUNT": str(len(settings))}
    for number, (name, value) in enumerate(settings.items()):
        env[f"GIT_CONFIG_KEY_{number}"], env[f"GIT_CONFIG_VALUE_{number}"] = name, value
    with tempfile.TemporaryDirectory(prefix="ezhx-push-") as folder:
        run = lambda *given: subprocess.run([find("git"), *given], env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=SECONDS, creationflags=NO_WINDOW)  # noqa: E731
        try:
            if run("init", "--quiet", "--bare", "--template=", folder).returncode:
                raise HarnessError("Git couldn't prepare to send this.")
            done = run("-C", folder, *args)
        except subprocess.TimeoutExpired:
            raise HarnessError("GitHub took too long. Check the branch there before trying again.") from None
    if done.returncode:
        words = (done.stdout + done.stderr).decode("utf-8", "replace")
        why = [line.strip() for line in words.splitlines() if line.startswith(("!", "error:", "fatal:", "remote: error", "remote: -")) or "rejected" in line]
        raise HarnessError(f"GitHub didn't take it. {' / '.join(why[:4])}"[:500].strip())
    return done.stdout.decode("utf-8", "replace")


def preview(work, workspace_id):
    """Everything that would be sent, checked. Nothing leaves this computer."""
    record = work.get(workspace_id)
    if record.get("kind") == "workarea":
        raise HarnessError("GitHub pull requests need a Git project, not a non-Git work area.")
    if record["state"] != "accepted":
        raise HarnessError("Keep the changes first.")
    repo, branch = record["repo"], record["branch"]
    try:
        tip = git("-C", repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
    except HarnessError:
        raise HarnessError(f"The branch {branch} isn't in the project any more.") from None
    there = origin(repo)
    account, about = _ask("user"), _ask(f"repos/{there}")
    if not account or not about:
        raise HarnessError(f"{there} wasn't found on GitHub with the account you're signed in to. Check it with: gh auth status")
    repository, base = about["full_name"], about["default_branch"]
    if not (about.get("permissions") or {}).get("push"):
        raise HarnessError(f"{account['login']} can't push to {repository}.")
    if branch.casefold() in NEVER | {base.casefold()}:
        raise HarnessError("This only sends new branches, never the main one.")
    there = _ask(f"repos/{repository}/git/ref/heads/{quote(base)}")
    if not there:
        raise HarnessError(f"{repository} is empty. Push its main branch yourself first.")
    start = there["object"]["sha"]
    try:
        git("-C", repo, "cat-file", "-e", f"{start}^{{commit}}")
    except HarnessError:
        raise HarnessError(f"{base} on GitHub has newer commits than this project. Run git fetch in it, then try again.") from None
    commits = [line.split("\0") for line in git("-C", repo, "log", "--topo-order", "--no-show-signature", f"--max-count={MOST + 1}", "--format=%H%x00%P%x00%an%x00%ae%x00%ce%x00%s", f"{start}..{tip}").splitlines()]
    if not commits:
        raise HarnessError("GitHub already has all of this.")
    if len(commits) > MOST:
        raise HarnessError(f"More than {MOST} commits aren't on GitHub yet. Push the earlier ones yourself first.")
    found, names = [], set()
    inside = lambda *args, **extra: git("-C", repo, *args, **extra)  # noqa: E731
    for sha, parents, *_ in commits:  # each one, since something deleted later is still in the history
        ends = [parents.split()[0] if parents else EMPTY, sha]
        all_names, kept_names = name_statuses(inside, *ends)
        found += [f"{sha[:8]}: {each}" for each in problems(inside, *ends, file_names=all_names, kept_names=kept_names)]
        found += [f"{sha[:8]}: the commit message looks like it holds {kind}" for kind in secrets_in(git("-C", repo, "log", "-1", "--format=%B", sha))]
        names.update(all_names)
    warnings = []
    if not about.get("private"):
        warnings.append("This repository is public. Anyone can read what you send, and removing it later may not undo that.")
    if touched := sorted(name for name in names if name.startswith(".github/")):
        warnings.append(f"This changes what GitHub runs by itself, possibly with this repository's secrets: {', '.join(touched[:5])}. Read it closely.")
    if mails := sorted({mail for commit in commits for mail in commit[3:5] if not mail.endswith("@users.noreply.github.com") and mail != "noreply@github.com"}):
        warnings.append(f"These commits show an email address: {', '.join(mails[:5])}.")
    if len(commits) > 1:
        warnings.append(f"{len(commits)} commits aren't on GitHub yet, so all of them would be sent.")
    title, _, body = git("-C", repo, "log", "-1", "--format=%B", tip).partition("\n")
    return {"repository": repository, "private": bool(about.get("private")), "account": account["login"], "branch": branch, "base": base, "tip": tip, "start": start,
            "commits": [{"id": sha[:8], "title": subject, "author": name} for sha, _, name, _, _, subject in commits], "files": sorted(names), "problems": found, "warnings": warnings,
            "title": title.strip(), "body": body.strip(), "url": record.get("pull")}


def send(work, workspace_id, seen, title, body=""):
    """Push the branch and open a draft pull request. "seen" is the preview you said yes to, and nothing else is sent."""
    if work.store.paused:
        raise HarnessError("ezhx is paused. Resume it first.")
    if work.get(workspace_id).get("kind") == "workarea":
        raise HarnessError("GitHub pull requests need a Git project, not a non-Git work area.")
    title, body = str(title).strip(), str(body).strip()
    if not title or "\n" in title or len(title) > 250:
        raise HarnessError("Give the pull request a title of one line.")
    if secrets_in(f"{title}\n{body}"):
        raise HarnessError("The title or description looks like it holds a secret.")
    now = preview(work, workspace_id)
    if any(now[name] != (seen or {}).get(name) for name in ("repository", "private", "account", "branch", "base", "tip", "start")):
        raise HarnessError("Something changed since you looked. Look at it again before sending.")
    if now["problems"]:
        raise HarnessError("These need fixing first: " + "; ".join(now["problems"][:5]))
    record = work.get(workspace_id)
    # Without a plus sign, Git refuses anything that would replace what is there.
    _transport(record["repo"], "push", "--porcelain", "--no-follow-tags", "--recurse-submodules=no", address(now["repository"]), f"{now['tip']}:refs/heads/{now['branch']}")
    work.note(workspace_id, sent=now["tip"])
    owner = now["repository"].split("/")[0]
    try:
        there = _ask(f"repos/{now['repository']}/pulls?state=open&head={owner}:{quote(now['branch'], safe='')}")
        found = there[0] if there else _ask(f"repos/{now['repository']}/pulls", {"title": title, "body": body, "head": now["branch"], "base": now["base"], "draft": True})
        url = found["html_url"]
    except (HarnessError, KeyError, TypeError) as error:
        raise HarnessError(f"The branch is on GitHub, but the pull request wasn't opened. {error if isinstance(error, HarnessError) else 'Its answer was unclear.'}") from None
    work.note(workspace_id, pull=url)
    return {"url": url, "new": not there}
