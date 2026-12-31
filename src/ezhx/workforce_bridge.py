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

from .core.model import HarnessError
from .core.store import put, read
from .process import NO_WINDOW
from .workforce.companion_data import AuditLog, ready_prs, summary
from .workforce.owner_session import waiting_drafts
from .workforce.server import check_result, now as utc_now, worktree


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
