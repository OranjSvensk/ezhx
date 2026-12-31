# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0

"""Optional desktop bridge between ezhx's UI/engine and the local Workforce hub.

Holds no App private keys or GitHub tokens. Reads local Workforce state
(registry, SQLite queue/grants, audit log, worktree Git status) and delegates
every mutation to `python -m ezhx.workforce` with WORKFORCE_HOME set so
Windows Hello consent, pause checks and audit logging always apply.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile

from .core.model import HarnessError
from .core.safety import secrets_in
from .core.store import put, read
from .process import NO_WINDOW
from .workforce.companion_data import AuditLog, ready_prs, summary
from .workforce.owner_session import waiting_drafts
from .workforce.server import check_result, now as utc_now, worktree
from .workspace import git as repo_git, name_statuses, problems as diff_problems


def _private_home_hint():
    local = os.environ.get("LOCALAPPDATA")
    if not local or not Path(local).is_absolute():
        return None
    hint = Path(local) / "ezhx/integrations/workforce_home.txt"
    try:
        text = hint.read_text(encoding="utf-8-sig").strip()
        if text and (Path(text) / "workforce.json").is_file():
            return Path(text).resolve()
    except OSError:
        pass
    return None


def home_of(store) -> Path | None:
    """Resolve the configured Workforce home folder, or None if not configured."""
    try:
        saved = json.loads(read(store.home / "workforce-home.json"))
        raw = str(saved.get("home") or "").strip()
        if raw:
            candidate = Path(raw).resolve()
            if (candidate / "workforce.json").is_file():
                return candidate
    except (FileNotFoundError, OSError, ValueError, TypeError):
        pass
    env_home = os.environ.get("WORKFORCE_HOME")
    if env_home and (Path(env_home) / "workforce.json").is_file():
        return Path(env_home).resolve()
    hint = _private_home_hint()
    if hint:
        return hint
    default = (Path.home() / ".workforce").resolve()
    if (default / "workforce.json").is_file():
        return default
    return None


def set_home(store, path) -> str:
    raw = str(path or "").strip()
    if not raw:
        put(store.home / "workforce-home.json", json.dumps({"home": ""}))
        return ""
    candidate = Path(raw).resolve()
    if not (candidate / "workforce.json").is_file():
        raise HarnessError("That folder doesn't contain a workforce.json file.")
    put(store.home / "workforce-home.json", json.dumps({"home": str(candidate)}))
    return str(candidate)


def _registry(home: Path):
    try:
        return json.loads((home / "workforce.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise HarnessError("workforce.json couldn't be read.") from error


def _projects(registry):
    return [
        name for name, target in registry.get("projects", {}).items()
        if target.get("workspaces") and target.get("enabled", True) is not False
    ]


def _saved(home: Path):
    try:
        return json.loads((home / "logs" / "companion.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_companion(home: Path, change):
    data = _saved(home)
    change(data)
    path = home / "logs" / "companion.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_suffix(".tmp")
    staged.write_text(json.dumps(data), encoding="utf-8")
    staged.replace(path)


def _read_db(home: Path, project: str):
    tasks, away, grants = [], {}, []
    queue_error = None
    path = home / "logs" / "workforce-state.sqlite3"
    if not path.is_file():
        return tasks, away, grants, queue_error
    try:
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "tasks" in tables:
                rows = db.execute("SELECT data FROM tasks WHERE project=? ORDER BY id", (project,))
                tasks = [t for t in (json.loads(r[0]) for r in rows) if t.get("state") != "done"]
            if "away" in tables:
                away = {
                    agent: json.loads(data)
                    for agent, data in db.execute("SELECT agent, data FROM away WHERE project=?", (project,))
                }
            if "permits" in tables:
                now_ts = datetime.now(timezone.utc).timestamp()
                db.row_factory = sqlite3.Row
                for row in db.execute(
                    "SELECT agent, project, repo, task, action, target, expires FROM permits WHERE project=? AND expires>? ORDER BY expires",
                    (project, now_ts),
                ):
                    grants.append({
                        **dict(row),
                        "expires_iso": datetime.fromtimestamp(row["expires"], timezone.utc).isoformat(),
                    })
        finally:
            db.close()
    except (sqlite3.Error, ValueError, KeyError):
        queue_error = "The task queue couldn't be read right now."
    return tasks, away, grants, queue_error


def _backup_info(home: Path, registry, agent: str):
    root = registry.get("backup_folder")
    if not root:
        return None
    try:
        found = [p for p in Path(root).iterdir() if p.is_dir() and p.name.startswith(f"{agent}-")]
        if not found:
            return None
        newest = max(found, key=lambda p: p.stat().st_mtime)
        return {"path": str(newest), "at": datetime.fromtimestamp(newest.stat().st_mtime, timezone.utc).isoformat()}
    except OSError:
        return None


def _run_cli(home: Path, *args, timeout=120):
    python = Path(sys.executable)
    console = python.with_name("python.exe")
    exe = str(console if os.name == "nt" and console.is_file() else python)
    env = {
        k: v for k, v in os.environ.items()
        if not k.upper().startswith(("GIT_", "EZHX_", "GITHUB_"))
        and k.upper() not in {"GH_TOKEN", "GH_ENTERPRISE_TOKEN"}
    }
    env["WORKFORCE_HOME"] = str(home)
    try:
        done = subprocess.run(
            [exe, "-I", "-B", "-m", "ezhx.workforce", *map(str, args)],
            capture_output=True, text=True, timeout=timeout, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL, env=env, creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise HarnessError("Workforce command couldn't run.") from error
    out = (done.stdout or "").strip()
    if done.returncode != 0:
        last = (out.splitlines() or [(done.stderr or "").strip() or "Workforce command failed."])[-1]
        raise HarnessError(last.replace("[workforce] ", "")[:300])
    return out


def match_project(store, repo_path: str):
    """Find the Workforce project matching a local repo path, or None."""
    home = home_of(store)
    if not home or not repo_path:
        return None
    try:
        registry = _registry(home)
        wanted = Path(repo_path).resolve()
    except (HarnessError, OSError):
        return None
    for name, target in registry.get("projects", {}).items():
        if target.get("enabled", True) is False:
            continue
        candidates = [target.get("primary_workspace"), *(target.get("workspaces") or {}).values()]
        for path in candidates:
            if not path:
                continue
            try:
                if Path(path).resolve() == wanted:
                    return name
            except OSError:
                continue
    return None


def _agent_for_provider(registry, project: str, provider: str):
    """Resolve an ezhx provider ('claude', 'codex', 'agy') to its registered Workforce agent ID."""
    agents = registry.get("agents", {})
    workspaces = registry.get("projects", {}).get(project, {}).get("workspaces", {})
    configured = registry.get("provider_agents")
    if isinstance(configured, dict) and provider in configured:
        cand = configured[provider]
        if cand in agents and cand in workspaces:
            return cand
    makers = {"claude": "anthropic", "codex": "openai", "agy": "google"}
    wanted = makers.get(str(provider or "").casefold())
    if not wanted:
        return None
    for aid in workspaces:
        entry = agents.get(aid) or {}
        if str(entry.get("provider") or "").casefold() == wanted:
            return aid
    return None


def _cred_folder(identity):
    return re.sub(r"[^a-z0-9]+", "-", str(identity.get("name") or "").casefold()).strip("-")


def accept_identity(store, repo_path: str, provider: str):
    """Return Workforce commit identity & branch prefix for a project + provider, or raise."""
    home = home_of(store)
    if not home:
        raise HarnessError("Configure your Workforce home folder before accepting changes under an agent identity.")
    registry = _registry(home)
    project = match_project(store, repo_path)
    if not project:
        raise HarnessError("This project isn't registered in workforce.json. Switch off Workforce identities to commit under your own account.")
    agent = _agent_for_provider(registry, project, provider)
    if not agent:
        raise HarnessError(f"No Workforce agent is assigned for {provider} in {project}.")
    identity = registry["agents"][agent]
    cfg_path = home / "credentials" / _cred_folder(identity) / "config.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise HarnessError(f"Complete Workforce onboarding and configure-git for {agent} first.") from error
    git_name, git_email = cfg.get("git_name"), cfg.get("git_email")
    if not git_name or not git_email:
        raise HarnessError(f"Run configure-git for {agent} before committing under its GitHub App identity.")
    prefix = str(registry.get("policy", {}).get("branch_prefix", "agent/"))
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*/", prefix):
        raise HarnessError("Invalid policy.branch_prefix in workforce.json.")
    # Determine owner co-author trailer from local repo git config when available.
    co_author = None
    try:
        owner_name = repo_git("-C", repo_path, "config", "--get", "user.name")
        owner_email = repo_git("-C", repo_path, "config", "--get", "user.email")
        if owner_name and owner_email and owner_email.casefold() != git_email.casefold():
            co_author = f"Co-Authored-By: {owner_name} <{owner_email}>"
    except HarnessError:
        pass
    return {
        "home": str(home),
        "project": project,
        "agent": agent,
        "display_name": identity["name"],
        "actor": identity["github_handle"],
        "git_name": git_name,
        "git_email": git_email,
        "branch_prefix": prefix,
        "co_author": co_author,
    }


def format_agent_commit_message(message: str, co_author: str | None) -> str:
    text = message.strip()
    if co_author and co_author.casefold() not in text.casefold():
        text = f"{text}\n\n{co_author}"
    return text


def preview_pull(store, work, workspace_id: str):
    """Preview pushing a Workforce-accepted branch and opening a draft PR as the agent's App."""
    record = work.get(workspace_id)
    if record["state"] != "accepted":
        raise HarnessError("Keep the changes first.")
    meta = record.get("workforce")
    if not isinstance(meta, dict) or not meta.get("agent") or not meta.get("project"):
        raise HarnessError("This branch was kept under your personal account, not a Workforce agent identity.")
    home = home_of(store)
    if not home:
        raise HarnessError("Workforce home folder isn't configured.")
    registry = _registry(home)
    project, agent = meta["project"], meta["agent"]
    target = registry.get("projects", {}).get(project)
    identity = registry.get("agents", {}).get(agent)
    if not target or not identity:
        raise HarnessError("The registered Workforce project or agent is missing from workforce.json.")
    repo, branch = record["repo"], record["branch"]
    base = target["default_branch"]
    repository = target["repository"]
    prefix = str(registry.get("policy", {}).get("branch_prefix", "agent/"))
    if not branch.startswith(prefix) or branch.casefold() in {base.casefold(), "main", "master", "head"}:
        raise HarnessError(f"Workforce pushes require a feature branch under {prefix}.")
    try:
        tip = repo_git("-C", repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
    except HarnessError:
        raise HarnessError(f"The branch {branch} isn't in the project any more.") from None
    try:
        start = repo_git("-C", repo, "rev-parse", "--verify", f"refs/remotes/origin/{base}^{{commit}}")
    except HarnessError:
        start = record["base"]
    commits = [
        line.split("\0")
        for line in repo_git(
            "-C", repo, "log", "--topo-order", "--no-show-signature", "--max-count=101",
            "--format=%H%x00%P%x00%an%x00%ae%x00%ce%x00%s", f"{start}..{tip}",
        ).splitlines()
    ]
    if not commits:
        raise HarnessError("GitHub already has all of this.")
    if len(commits) > 100:
        raise HarnessError("More than 100 commits aren't on GitHub yet. Push earlier commits first.")
    found, names = [], set()
    inside = lambda *args, **extra: repo_git("-C", repo, *args, **extra)  # noqa: E731
    empty = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    for sha, parents, *_ in commits:
        ends = [parents.split()[0] if parents else empty, sha]
        all_names, kept_names = name_statuses(inside, *ends)
        found += [f"{sha[:8]}: {each}" for each in diff_problems(inside, *ends, file_names=all_names, kept_names=kept_names)]
        found += [f"{sha[:8]}: the commit message looks like it holds {kind}" for kind in secrets_in(repo_git("-C", repo, "log", "-1", "--format=%B", sha))]
        names.update(all_names)
    actor = identity["github_handle"]
    display = identity["name"]
    title, _, body = repo_git("-C", repo, "log", "-1", "--format=%B", tip).partition("\n")
    # Strip Co-Authored-By trailers from the suggested PR description and sign as the App.
    body_lines = [line for line in body.splitlines() if not line.strip().lower().startswith("co-authored-by:")]
    clean_body = "\n".join(body_lines).strip()
    sig = f"\u2014 {display} ({actor})"
    if sig not in clean_body:
        clean_body = f"{clean_body}\n\n{sig}".strip() if clean_body else sig
    return {
        "repository": repository,
        "private": True,
        "account": actor,
        "branch": branch,
        "base": base,
        "tip": tip,
        "start": start,
        "commits": [{"id": sha[:8], "title": subject, "author": name} for sha, _, name, _, _, subject in commits],
        "files": sorted(names),
        "problems": found,
        "warnings": [f"Pushes and opens a draft PR strictly as {actor} via Workforce (never falls back to your personal account)."],
        "title": title.strip(),
        "body": clean_body,
        "url": record.get("pull"),
        "workforce": True,
    }


def send_pull(store, work, workspace_id: str, seen, title: str, body: str = ""):
    """Push and open a draft PR strictly as the agent's Workforce GitHub App."""
    if work.store.paused:
        raise HarnessError("ezhx is paused. Resume it first.")
    title, body = str(title).strip(), str(body).strip()
    if not title or "\n" in title or len(title) > 250:
        raise HarnessError("Give the pull request a title of one line.")
    if secrets_in(f"{title}\n{body}"):
        raise HarnessError("The title or description looks like it holds a secret.")
    now = preview_pull(store, work, workspace_id)
    if any(now[name] != (seen or {}).get(name) for name in ("repository", "account", "branch", "base", "tip", "start")):
        raise HarnessError("Something changed since you looked. Look at it again before sending.")
    if now["problems"]:
        raise HarnessError("These need fixing first: " + "; ".join(now["problems"][:5]))
    record = work.get(workspace_id)
    meta = record["workforce"]
    home = home_of(store)
    if not home:
        raise HarnessError("Workforce home folder isn't configured.")
    registry = _registry(home)
    project, agent = meta["project"], meta["agent"]
    identity = registry["agents"][agent]
    target = registry["projects"][project]
    primary = Path(target["primary_workspace"]).resolve()
    cfg = json.loads((home / "credentials" / _cred_folder(identity) / "config.json").read_text(encoding="utf-8-sig"))

    # Run Workforce push + draft-pr in an isolated linked worktree so the agent's main worktree is untouched.
    with tempfile.TemporaryDirectory(prefix="ezhx-wf-send-") as tmp_dir:
        tmp_wt = Path(tmp_dir) / "wt"
        repo_git("-C", primary, "worktree", "add", "--quiet", str(tmp_wt), now["branch"])
        try:
            repo_git("-C", tmp_wt, "config", "--worktree", "user.name", cfg["git_name"])
            repo_git("-C", tmp_wt, "config", "--worktree", "user.email", cfg["git_email"])
            old_home = os.environ.get("WORKFORCE_HOME")
            os.environ["WORKFORCE_HOME"] = str(home)
            try:
                import importlib
                from .workforce import auth, audit, autonomy, draft_pr, push, session, status as wf_status, team
                for mod in (auth, audit, session, wf_status, autonomy, team, push, draft_pr):
                    importlib.reload(mod)
                from contextlib import redirect_stdout
                import io
                buf = io.StringIO()
                with redirect_stdout(buf):
                    push.push_branch(agent, project, execute=True, workspace_override=tmp_wt)
                work.note(workspace_id, sent=now["tip"])
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    draft_pr.draft_pull_request(agent, project, now["branch"], now["tip"], title, body, execute=True, workspace_override=tmp_wt)
                out = buf2.getvalue()
                match = re.search(r"https://github\.com/[^\s]+/pull/\d+", out)
                if not match:
                    raise HarnessError("The branch was pushed, but the draft pull request URL wasn't confirmed.")
                url = match.group(0)
                is_new = "Existing draft PR:" not in out
            except Exception as error:
                if isinstance(error, HarnessError):
                    raise
                raise HarnessError(str(error)[:400]) from None
            finally:
                if old_home is None:
                    os.environ.pop("WORKFORCE_HOME", None)
                else:
                    os.environ["WORKFORCE_HOME"] = old_home
        finally:
            try:
                repo_git("-C", primary, "worktree", "remove", "--force", str(tmp_wt))
            except HarnessError:
                pass
    work.note(workspace_id, pull=url)
    return {"url": url, "new": is_new}


def status(store, project=None):
    """Read Workforce dashboard state for the optional desktop panel."""
    home = home_of(store)
    if not home:
        return {"configured": False, "home": "", "projects": []}
    registry = _registry(home)
    projects = _projects(registry)
    if not projects:
        return {"configured": True, "home": str(home), "projects": [], "project": None}
    chosen = project if project in projects else projects[0]
    target = registry["projects"][chosen]
    agents_cfg = registry.get("agents", {})
    default = target["default_branch"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        trees = dict(zip(target["workspaces"], pool.map(lambda p: worktree(p, default), target["workspaces"].values())))

    tasks, away, grants, queue_error = _read_db(home, chosen)
    entries = AuditLog(home / "logs" / "audit.jsonl").entries()
    saved = _saved(home)
    paused = (home / "logs" / "PAUSED").exists()

    state = {
        "project": chosen,
        "projects": projects,
        "repository": target["repository"],
        "default_branch": default,
        "coordination": {"paused": paused, "tasks": tasks, **({"error": queue_error} if queue_error else {})},
        "ci": saved.get("checks", {}).get(chosen, {}),
        "desks": [
            {
                "id": aid,
                "name": agents_cfg[aid]["name"],
                "color": agents_cfg[aid].get("color", "#888888"),
                "away": away.get(aid),
                **trees[aid],
            }
            for aid in target["workspaces"] if aid in agents_cfg
        ],
    }
    view = summary(state, entries, saved.get("dismissed", []), drafts=waiting_drafts(home, chosen))
    for item in view["agents"]:
        cfg = agents_cfg.get(item["id"], {})
        item["github_handle"] = cfg.get("github_handle", "")
        item["provider"] = cfg.get("provider", "")
        item["backup"] = _backup_info(home, registry, item["id"])

    recent_audit = [
        {k: e.get(k) for k in ("timestamp", "agent", "operation", "repository", "status", "branch", "commit", "number", "reason") if e.get(k) is not None}
        for e in entries[-25:]
    ]
    recent_audit.reverse()

    policy = registry.get("policy", {})
    delegated_ops = ["pr-ready", "pr-close", "pr-reopen", "issue-close", "issue-reopen",
                     *[x for x in policy.get("custom_operations", []) if re.fullmatch(r"[a-z][a-z0-9-]{1,31}", str(x))]]

    return {
        "configured": True,
        "home": str(home),
        **view,
        "tasks": tasks,
        "grants": grants,
        "audit": recent_audit,
        "delegated_ops": delegated_ops,
        "max_grant_hours": max(1, min(int(policy.get("max_grant_hours", 24)), 168)),
    }


def action(store, kind, *, project=None, agent=None, task=None, to=None, allow=None, target=None, hours=None, item=None):
    """Run one safe Workforce management action through the CLI."""
    home = home_of(store)
    if not home:
        raise HarnessError("Configure your Workforce home folder first.")
    registry = _registry(home)
    projects = _projects(registry)
    chosen = project if project in projects else (projects[0] if projects else None)

    if kind == "pause":
        _run_cli(home, "pause", timeout=30)
        return {"ok": True, "text": "Workforce paused for all agents."}
    if kind == "resume":
        _run_cli(home, "resume", timeout=120)
        return {"ok": True, "text": "Workforce resumed."}
    if not chosen:
        raise HarnessError("No active Workforce project found.")

    if kind == "dismiss":
        if not re.fullmatch(r"log:[0-9T:.+-]{10,40}", str(item or "")):
            raise HarnessError("That item can't be dismissed.")
        _save_companion(home, lambda d: d.update(dismissed=[*[i for i in d.get("dismissed", []) if i != item], item][-200:]))
        return {"ok": True, "text": "Dismissed."}

    if kind == "owner_decline":
        digest = str(item or "")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise HarnessError("Choose a valid draft.")
        _run_cli(home, "owner-decline", chosen, digest, timeout=30)
        return {"ok": True, "text": "Draft declined."}

    if kind == "check_github":
        target_proj = registry["projects"][chosen]
        entries = AuditLog(home / "logs" / "audit.jsonl").entries()
        known = _saved(home).get("checks", {}).get(chosen, {}).get("prs", {})
        waiting = ready_prs(entries, target_proj["repository"], known, datetime.now(timezone.utc))
        reader = next(iter(target_proj["workspaces"]))
        jobs = [("ci", reader, None)] + [
            ("pr", pr["agent"] if pr["agent"] in target_proj["workspaces"] else reader, pr["number"])
            for pr in waiting
        ]

        def run_read(job):
            sub, who, num = job
            try:
                out = _run_cli(home, sub, who, chosen, *([num] if num else []), timeout=90)
                return job, json.loads(out[out.index("{"):]), None
            except (HarnessError, ValueError) as err:
                return job, None, str(err)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(run_read, jobs))

        def update(data):
            checks = data.setdefault("checks", {}).setdefault(chosen, {})
            for (sub, _, num), found, err in results:
                if err or not found:
                    continue
                entry = {"result": check_result(found.get("ci") or {}), "checked_at": utc_now()}
                if sub == "ci":
                    checks["master"] = entry
                else:
                    checks.setdefault("prs", {})[str(num)] = {
                        **entry,
                        **{k: found.get(k) for k in ("title", "state", "merged", "draft")},
                    }

        _save_companion(home, update)
        errors = [err for _, _, err in results if err]
        ok_count = len(results) - len(errors)
        return {"ok": not errors, "text": f"Checked {ok_count} of {len(results)} GitHub item(s)." + (f" ({errors[0]})" if errors else "")}

    workspaces = registry["projects"][chosen].get("workspaces", {})
    if agent not in workspaces:
        raise HarnessError("Choose an agent assigned to this project.")

    if kind == "away":
        return {"ok": True, "text": _run_cli(home, "away", agent, chosen, timeout=60)}
    if kind == "free_preview":
        return {"ok": True, "text": _run_cli(home, "free-branch", agent, chosen, timeout=60)}
    if kind == "free":
        return {"ok": True, "text": _run_cli(home, "free-branch", agent, chosen, "--execute", timeout=120)}
    if kind == "back":
        return {"ok": True, "text": _run_cli(home, "back", agent, chosen, "--execute", timeout=120)}
    if kind == "backup":
        return {"ok": True, "text": _run_cli(home, "backup", agent, chosen, timeout=900)}
    if kind == "handoff_all":
        if to not in workspaces or to == agent:
            raise HarnessError("Choose another agent assigned to this project.")
        tasks, _, _, _ = _read_db(home, chosen)
        mine = [t["id"] for t in tasks if t.get("owner") == agent]
        for tid in mine:
            _run_cli(home, "handoff", agent, chosen, tid, "--to", to, "--note", "Handed over by the owner", timeout=60)
        return {"ok": True, "text": f"Handed over {len(mine)} task(s) to {to}."}
    if kind == "authorize":
        if not task or not allow or not target:
            raise HarnessError("Provide task, operation and target for a grant.")
        hrs = int(hours or 8)
        out = _run_cli(home, "authorize", agent, chosen, "--task", str(task), "--allow", str(allow), "--target", str(target), "--hours", str(hrs), timeout=120)
        return {"ok": True, "text": out or f"Authorized {allow} on task {task}."}
    if kind == "revoke":
        if not task:
            raise HarnessError("Provide a task ID to revoke.")
        out = _run_cli(home, "revoke", agent, chosen, "--task", str(task), timeout=60)
        return {"ok": True, "text": out or f"Revoked grants for task {task}."}

    raise HarnessError("Unknown Workforce action.")
