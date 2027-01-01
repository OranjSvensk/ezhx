"""Manage only ezhx-owned installs. Never run Docker prune or provider uninstall scripts."""

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import tempfile
import time
import tomllib
import urllib.request

from .core.model import HarnessError
from .core.store import put
from .privacy import PRIVACY_DEFAULTS, claude_env, privacy_flags
from .process import NO_WINDOW, child_env, detect_desktop_app, find, is_desktop_bundled
from .runtime.ezbx import BOXES, SIGN_IN, Box, program

CLEAN = {
    "home": ["--home-only"],
    "builds": ["--builds-only"],
    "remove": ["--remove-config", "--keep-images"],
}
PACKAGES = {"codex": "@openai/codex", "claude": "@anthropic-ai/claude-code"}
GOOGLE = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/windows_amd64.json"
VERSION = re.compile(r"\d+(?:\.\d+){1,4}")
TELEMETRY_NOTICE = (
    "These switches apply to standalone CLIs. Claude boxes use the privacy defaults bundled with ezbx. "
    "Docker isolation protects local host files and restricts network egress to approved provider domains, "
    "but does not eliminate provider-side telemetry on requests sent to allowed provider domains."
)
CLEANUP_CATEGORIES = (
    "cli_binary",
    "temp_cache",
    "conversation_history",
    "docker_containers",
    "docker_volumes",
    "docker_images",
    "docker_remove",
)


def read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def privacy_policy(store):
    return privacy_flags(store.home)


def save_privacy(store, updates):
    current = privacy_policy(store)
    for key in PRIVACY_DEFAULTS:
        if key in updates and isinstance(updates[key], bool):
            current[key] = updates[key]
    put(store.home / "privacy.json", json.dumps(current))
    return {"privacy": current, "telemetryNotice": TELEMETRY_NOTICE, "message": "Privacy preferences saved."}


def folder_stats(path):
    if not path or not path.exists():
        return 0, 0, 0
    if path.is_file():
        st = path.stat()
        return st.st_size, 1, int(st.st_mtime)
    size, files, newest = 0, 0, 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                st = item.stat()
            except OSError:
                continue
            size += st.st_size
            files += 1
            newest = max(newest, int(st.st_mtime))
    return size, files, newest


def ezbx_info():
    """Return installed ezbx binary metadata without raising when missing."""
    try:
        cmd = program()
        done = subprocess.run([*cmd, "version", "--json"], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", env=child_env(),
                              timeout=15, creationflags=NO_WINDOW)
        data = json.loads(done.stdout.strip().splitlines()[-1])
        return {
            "found": True,
            "path": cmd[0],
            "version": data.get("version") or "unknown",
            "contractVersion": data.get("contractVersion"),
            "features": list(data.get("features") or []),
            "error": None,
        }
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError, HarnessError) as error:
        return {"found": False, "path": None, "version": None, "contractVersion": None, "features": [], "error": str(error)}


def windows_version(path, kind):
    """Detect the actual installed Windows CLI version; return None when unavailable."""
    if not path or not Path(path).is_file():
        return None
    try:
        env = child_env()
        if kind == "claude":
            env.update(claude_env())
        done = subprocess.run([path, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", env=env,
                              timeout=8, creationflags=NO_WINDOW)
        text = (done.stdout or "") + "\n" + (done.stderr or "")
        match = VERSION.search(text)
        return match.group(0) if match else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def catalog(store, online=False):
    cache = store.home / "agent-updates.json"
    previous = read(cache)
    args = [*program(), "harness", "updates", *SIGN_IN, "--json"]
    if not online:
        args.append("--offline")
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, env=child_env(),
                                timeout=25, creationflags=NO_WINDOW)
        rows = {r["id"]: r for r in json.loads(result.stdout)}
        if any(not VERSION.fullmatch(rows[k]["pinned"]) for k in SIGN_IN):
            raise ValueError
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError):
        raise HarnessError("Install an ezbx build with offline version inventory.") from None
    if online:
        previous = {"checked": int(time.time()), "rows": rows}
        put(cache, json.dumps(previous))
    for k, row in rows.items():
        saved = previous.get("rows", {}).get(k, {})
        if saved.get("pinned") == row["pinned"]:
            row.update({key: saved[key] for key in ("latest", "status", "detail") if key in saved})
    return rows, previous.get("checked")


def docker_inspect(box, probe_versions=False, rt=None):
    """Inspect a configured Docker box via ezbx box inspect (or graceful fallback)."""
    base = {
        "available": False,
        "configured": box.is_set_up,
        "name": box.name,
        "label": box.label,
        "state": "missing" if not box.is_set_up else "unknown",
        "installedVersion": None,
        "versionSource": "unknown",
        "recordedBuild": read(box.home / "build.json").get("version") if box.is_set_up else None,
        "imageTag": None,
        "imageCurrent": None,
        "storage": None,
        "resources": None,
        "error": None,
        "renameSupported": False,
        "renameNote": "Box Docker IDs stay fixed after creation to preserve the home volume and sign-in; create a new named box to change the ID.",
    }
    if not box.is_set_up:
        return base
    rt = rt or ezbx_info()
    if not rt["found"]:
        base["error"] = rt["error"] or "ezbx not found"
        return base
    base["available"] = True
    features = set(rt["features"])
    try:
        if "box-inspect" in features:
            args = ["box", "inspect", "--box", box.name]
            if probe_versions:
                args.append("--versions")
            data = box._ask(*args, seconds=45)["data"]
            harnesses = data.get("installedHarnesses") or []
            target_id = "claude" if box.kind == "local" else box.kind
            matched = next((h for h in harnesses if h.get("id") == target_id), harnesses[0] if harnesses else {})
            base.update({
                "state": data.get("state") or "unknown",
                "installedVersion": matched.get("installedVersion") or None,
                "versionSource": matched.get("versionSource") or "unknown",
                "storage": data.get("storage"),
                "resources": data.get("resources"),
                "renameSupported": bool(data.get("renameSupported")),
                "renameNote": data.get("renameNote") or base["renameNote"],
            })
            images = (data.get("resources") or {}).get("images") or []
            box_img = next((img for img in images if img.get("kind") == "box" and img.get("ownedByBox")), None)
            if box_img:
                base["imageTag"] = box_img.get("name")
            if base["state"] in ("running", "unhealthy", "stopped"):
                try:
                    st = box.status()
                    base["imageTag"] = st.get("imageTag") or base["imageTag"]
                    base["imageCurrent"] = st.get("imageCurrent")
                except HarnessError:
                    pass
            return base
        st = box.status()
        base.update({
            "state": st.get("state") or "unknown",
            "imageTag": st.get("imageTag"),
            "imageCurrent": st.get("imageCurrent"),
        })
        if base["recordedBuild"]:
            base["installedVersion"] = base["recordedBuild"]
            base["versionSource"] = "recorded_build"
    except HarnessError as error:
        base["error"] = str(error)
    return base


def history_entries(store, kind):
    from .history import exported_files
    from .workspace import Workspaces

    if not (store.home / "history").is_dir():
        return []
    return sorted(set(exported_files(store, Workspaces(store), kind)))


def temp_cache_paths(store, kind):
    """Return ezhx-owned temporary/download cache entries safe to clear."""
    found = []
    cache_file = store.home / "agent-updates.json"
    if cache_file.is_file():
        found.append(cache_file)
    return found


def protected_summary(store, kind, desktop):
    """Describe user data paths that ezhx protects by default."""
    hist = history_entries(store, kind)
    hist_bytes = sum(folder_stats(p)[0] for p in hist)
    skills = store.home / "skills"
    items = [
        {"name": "Desktop application", "detail": desktop["path"] if desktop["detected"] else "Not detected", "protected": True},
        {"name": "Saved credentials & provider config", "detail": "Host provider profiles (~/.claude, ~/.codex, ~/.gemini) are never removed by ezhx.", "protected": True},
        {"name": "Conversation history", "detail": f"{len(hist)} exported file(s), {hist_bytes / 1024:.1f} KB (kept by default)", "protected": True},
        {"name": "Custom skills", "detail": str(skills) if skills.exists() else "No custom skills folder", "protected": True},
        {"name": "Repositories, handoffs & Workforce credentials", "detail": "Never touched by cleanup.", "protected": True},
        {"name": "Unrelated Docker workloads & build cache", "detail": "Global Docker prune is never used.", "protected": True},
    ]
    return items


def inventory(store, online=False, probe_versions=False):
    rt = ezbx_info()
    rows, checked = {}, read(store.home / "agent-updates.json").get("checked")
    catalog_error = None
    if rt["found"]:
        try:
            rows, checked = catalog(store, online)
        except HarnessError as error:
            catalog_error = str(error)
    else:
        catalog_error = rt["error"] or "ezbx wasn't found."
    policy = privacy_policy(store)
    result = {}
    for kind in BOXES:
        box = Box(store, kind)
        folder = store.home / "cli" / kind
        receipt = read(folder / "install.json")
        desktop = detect_desktop_app(kind) if kind in SIGN_IN else {"detected": False, "path": None, "protected": True}
        path = find(kind) if kind in SIGN_IN else None
        if path and is_desktop_bundled(kind, path):
            path = None
        win_status = "managed" if receipt.get("kind") == kind else ("external" if path else "missing")
        installed_win_ver = receipt.get("version") if win_status == "managed" else (windows_version(path, kind) if path else None)
        if win_status == "managed" and path and not installed_win_ver:
            installed_win_ver = windows_version(path, kind)
        cli_size = folder_stats(folder)[0] if folder.is_dir() else 0
        row_key = "claude" if kind == "local" else kind
        row = dict(rows.get(row_key) or {"id": row_key, "pinned": None, "status": "unavailable", "detail": catalog_error or "Release check unavailable"})
        dinfo = docker_inspect(box, probe_versions=probe_versions, rt=rt)
        pinned = row.get("pinned")
        ezbx_update = bool(
            box.is_set_up and pinned and (
                dinfo.get("imageCurrent") is False
                or (dinfo.get("installedVersion") and dinfo["installedVersion"] != pinned)
                or (not dinfo.get("installedVersion") and dinfo.get("recordedBuild") and dinfo["recordedBuild"] != pinned)
            )
        )
        upstream_update = row.get("status") == "update_available"
        result[kind] = {
            **row,
            "name": box.name,
            "label": box.label,
            "configured": box.is_set_up,
            "built": dinfo.get("recordedBuild"),
            "path": path,
            "managed": receipt.get("version") if win_status == "managed" else None,
            "folder": str(folder),
            "size": cli_size,
            "ezbxUpdateAvailable": ezbx_update,
            "upstreamUpdateAvailable": upstream_update,
            "windows": {
                "supported": kind in SIGN_IN,
                "status": win_status if kind in SIGN_IN else "unsupported",
                "path": path,
                "managedVersion": receipt.get("version") if win_status == "managed" else None,
                "installedVersion": installed_win_ver,
                "size": cli_size,
                "folder": str(folder),
                "desktop": desktop,
            },
            "docker": dinfo,
            "protectedPaths": protected_summary(store, kind, desktop),
        }
    return {
        "agents": result,
        "checked": checked,
        "automatic": read(store.home / "update-policy.json").get("daily") is True,
        "ezbx": rt,
        "privacy": {"settings": policy, "telemetryNotice": TELEMETRY_NOTICE},
        "error": catalog_error,
    }


def google_release(version):
    """Only accept the Windows build selected by the bundled catalog."""
    try:
        with urllib.request.urlopen(GOOGLE, timeout=25) as response:
            info = json.loads(response.read(32768))
    except (ValueError, OSError) as error:
        raise HarnessError("Could not verify the Google release. Nothing was installed.") from error
    if not isinstance(info, dict) or info.get("version") != version:
        raise HarnessError(f"Google did not offer the ezbx version ({version}). Existing installation kept.")
    url, digest = info.get("url"), info.get("sha512")
    if (not isinstance(url, str) or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-fA-F]{128}", digest)
            or not re.fullmatch(r"https://storage\.googleapis\.com/antigravity-public/antigravity-cli/" +
                                re.escape(version) + r"-[0-9]+/windows-x64/cli_windows_x64\.exe", url)):
        raise HarnessError("Unexpected Google release. Nothing was installed.")
    return url, digest.lower()


def stage_windows(kind, version, stage):
    if os.name != "nt" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise HarnessError("Managed Windows installs currently require Windows x64.")
    if kind == "agy":
        url, expected = google_release(version)
        exe = stage / "agy.exe"
        digest = hashlib.sha512()
        with urllib.request.urlopen(url, timeout=90) as response, exe.open("xb") as target:
            while chunk := response.read(1024 * 1024):
                target.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise HarnessError("Google download checksum mismatch.")
    else:
        node = find("node")
        npm = Path(node).parent / "node_modules/npm/bin/npm-cli.js" if node else None
        if not npm or not npm.is_file():
            raise HarnessError("Install Node.js with npm first.")
        (stage / "package.json").write_text('{"private":true}', encoding="utf-8")
        env = dict(child_env(), NPM_CONFIG_USERCONFIG=os.devnull)
        cmd = [node, str(npm), "install", "--ignore-scripts", "--no-audit", "--no-fund",
               "--registry=https://registry.npmjs.org/", "--save-exact", PACKAGES[kind] + "@" + version]
        done = subprocess.run(cmd, cwd=stage, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, creationflags=NO_WINDOW, timeout=360)
        if done.returncode:
            raise HarnessError("npm could not install the bundled version. Check your connection and disk space.")
        matches = list((stage / "node_modules").rglob(kind + ".exe"))
        platform_matches = [m for m in matches if "win32-x64" in m.as_posix().lower()]
        if len(platform_matches) == 1:
            exe = platform_matches[0]
        elif len(matches) == 1:
            exe = matches[0]
        else:
            raise HarnessError("Expected one native Windows executable. The existing install was kept.")
    if not exe.resolve().is_relative_to(stage.resolve()) or not exe.stat().st_size:
        raise HarnessError("Invalid provider executable.")
    put(stage / "install.json", json.dumps({"kind": kind, "version": version, "exe": exe.relative_to(stage).as_posix()}))
    return version


def windows(store, kind, remove):
    base = store.home / "cli"
    folder = base / kind
    if kind not in SIGN_IN or base.resolve() != store.home.resolve() / "cli" or folder.resolve() != base.resolve() / kind:
        raise HarnessError("Invalid managed directory.")
    base.mkdir(exist_ok=True)
    existing = folder.exists()
    if existing and read(folder / "install.json").get("kind") != kind:
        raise HarnessError("Unrecognized installation. No files changed.")
    if remove and not existing:
        raise HarnessError("No managed install. Remove external programs with their own installer.")
    with tempfile.TemporaryDirectory(dir=base) as work:
        stage, old = Path(work) / "new", base / (kind + ".rollback")
        if os.path.lexists(old):
            raise HarnessError(f"Resolve the saved installation at {old} first.")
        if not remove:
            stage.mkdir()
            version = stage_windows(kind, catalog(store)[0][kind]["pinned"], stage)
        if existing:
            folder.rename(old)
        if not remove:
            try:
                stage.rename(folder)
            except OSError:
                if existing:
                    old.rename(folder)
                raise
        if existing:
            shutil.rmtree(old)
    return {"message": "Managed CLI removed." if remove else f"Windows CLI installed ({version})."}


def _update_docker_box(store, box, rebuild=False):
    if not box.is_set_up:
        raise HarnessError("Set the box up first.")
    features = set(ezbx_info()["features"])
    args = ["harness", "update", "--box", box.name]
    if rebuild:
        args.append("--rebuild")
    if "box-inspect" in features:
        done = box._ask(*args, seconds=900)
        data = done.get("data") or {}
        pins = data.get("pins") or {}
        target_id = "claude" if box.kind == "local" else box.kind
        if pins.get(target_id):
            put(box.home / "build.json", json.dumps({"version": pins[target_id]}))
        msg = "Docker box rebuilt." if rebuild else "Docker box updated to verified bundled pins."
        if data.get("restartRequired"):
            msg += " Restart the box to apply the new image."
        return {"message": msg, "data": data}
    cmd = [*program(), *args]
    res = subprocess.run(cmd, env=box.env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=900, creationflags=NO_WINDOW)
    if res.returncode:
        raise HarnessError((res.stderr or res.stdout or "Box update failed.").strip()[:300])
    try:
        row = catalog(store)[0]["claude" if box.kind == "local" else box.kind]
        put(box.home / "build.json", json.dumps({"version": row["pinned"]}))
    except (OSError, HarnessError):
        pass
    return {"message": "Docker box updated."}


def _plan_hash(kind, target_name, categories, entries, ezbx_plan_id=""):
    payload = json.dumps({
        "kind": kind,
        "target": target_name,
        "categories": sorted(categories),
        "entries": sorted(entries),
        "ezbxPlanId": ezbx_plan_id,
    }, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _verify_box_config(box):
    config = toml_config(box)
    if list(config) != [box.name] or Path(config[box.name]["workspace"]).resolve() != box.folder.resolve():
        raise HarnessError("Box configuration does not match this workspace.")


def _manifest(store, path):
    """Bind every entry, including empty directories. Never walk redirected paths."""
    root = store.home.resolve()
    digest = hashlib.sha256()

    def visit(item):
        info = item.lstat()
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or item.resolve(strict=True) != root / item.relative_to(store.home)):
            raise HarnessError("Cleanup refused a redirected path.")
        digest.update(json.dumps([str(item), info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns]).encode())
        if stat.S_ISDIR(info.st_mode):
            for child in sorted(item.iterdir()):
                visit(child)
        elif stat.S_ISREG(info.st_mode):
            with item.open("rb") as source:
                digest.update(hashlib.file_digest(source, "sha256").digest())
        else:
            raise HarnessError("Unexpected cleanup entry.")

    visit(path)
    return digest.hexdigest()


def _docker_scope(categories):
    selected = set(categories)
    if "docker_remove" in selected:
        if not {"docker_containers", "docker_volumes"} <= selected:
            raise HarnessError("Removing a box requires selecting containers and the home volume too.")
        return ["--remove-config"] + ([] if "docker_images" in selected else ["--keep-images"])
    if len(selected) != 1:
        raise HarnessError("Preview containers, volumes and images separately to keep box state.")
    return [{"docker_containers": "--containers-only", "docker_volumes": "--home-only",
             "docker_images": "--builds-only"}[selected.pop()]]


def _cleanup_preview(store, box, categories, targets=None):
    targets = [] if targets is None else targets
    if not categories:
        raise HarnessError("Choose at least one cleanup category.")
    unknown = set(categories) - set(CLEANUP_CATEGORIES)
    if unknown:
        raise HarnessError(f"Unknown cleanup category: {', '.join(sorted(unknown))}")
    cats = sorted(set(categories))
    docker_cats = [c for c in cats if c.startswith("docker_")]
    if docker_cats and not box.is_set_up:
        raise HarnessError("Select a configured box for Docker cleanup.")

    items, kept, bind_entries = [], [], []
    by_cat = {}
    bytes_before = 0
    ezbx_plan_id = ""
    ezbx_scope_args = None
    busy = []

    if "cli_binary" in cats:
        folder = store.home / "cli" / box.kind
        if box.kind in SIGN_IN and folder.exists():
            if read(folder / "install.json").get("kind") != box.kind:
                raise HarnessError("Unrecognized Windows installation. No files changed.")
            sz, files, _ = folder_stats(folder)
            bytes_before += sz
            line = f"windows   {folder} ({files} files, {sz / 1048576:.1f} MB)"
            items.append(line)
            by_cat["cli_binary"] = [line]
            signature = _manifest(store, folder)
            targets.append(("cli_binary", folder, signature))
            bind_entries.append(f"cli_binary:{folder}:{signature}")
        else:
            kept.append("Windows CLI: no managed install present (external and desktop apps are never removed).")

    if "temp_cache" in cats:
        cache_items = []
        for p in temp_cache_paths(store, box.kind):
            sz, files, _ = folder_stats(p)
            bytes_before += sz
            line = f"cache     {p} ({files} file(s), {sz / 1024:.1f} KB)"
            items.append(line)
            cache_items.append(line)
            signature = _manifest(store, p)
            targets.append(("temp_cache", p, signature))
            bind_entries.append(f"temp_cache:{p}:{signature}")
        if cache_items:
            by_cat["temp_cache"] = cache_items
        else:
            kept.append("Download caches: none present.")

    if "conversation_history" in cats:
        kept.append("Run logs remain. The app can recreate exported files on startup.")
        hist_items = []
        for p in history_entries(store, box.kind):
            sz, files, _ = folder_stats(p)
            bytes_before += sz
            line = f"export    {p} ({sz / 1024:.1f} KB)"
            items.append(line)
            hist_items.append(line)
            signature = _manifest(store, p)
            targets.append(("history", p, signature))
            bind_entries.append(f"history:{p}:{signature}")
        if hist_items:
            by_cat["conversation_history"] = hist_items
        else:
            kept.append("Conversation history: none present for this provider.")
    else:
        kept.append("Host conversation history: preserved by default.")

    if docker_cats:
        ezbx_scope_args = _docker_scope(docker_cats)
        box.check_version(("cleanup-plan",))
        _verify_box_config(box)
        plan = box._ask("destroy", "--box", box.name, *ezbx_scope_args, "--plan")["data"]
        expected_scope = "-".join(flag.removeprefix("--") for flag in ezbx_scope_args)
        if plan.get("scope") != expected_scope:
            raise HarnessError("Docker cleanup scope differs from the selection. Nothing was removed.")
        busy = list(plan.get("busy") or [])
        ezbx_plan_id = plan.get("planId") or ""
        if not re.fullmatch(r"[0-9a-f]{64}", ezbx_plan_id):
            raise HarnessError("Invalid Docker cleanup plan. Nothing was removed.")
        plan_items = list(plan.get("items") or [])
        items.extend(plan_items)
        kept.extend(plan.get("kept") or [])
        if plan_items:
            key = "docker_remove" if "docker_remove" in cats else ("docker_volumes" if "docker_volumes" in cats else docker_cats[0])
            by_cat[key] = plan_items
        bind_entries.extend(f"ezbx:{it}" for it in plan_items)
        if "docker_remove" in cats:
            bytes_before += (plan.get("before") or {}).get("stateBytes") or 0

    desktop = detect_desktop_app(box.kind) if box.kind in SIGN_IN else {"detected": False}
    if desktop.get("detected"):
        kept.append(f"Desktop app: {desktop['path']} (protected).")
    kept.append("Repositories, private handoffs, GitHub App credentials and unrelated Docker projects (protected).")

    target = box.name if docker_cats else box.kind
    plan_id = _plan_hash(box.kind, target, cats, bind_entries, ezbx_plan_id)
    return {
        "items": items,
        "categories": cats,
        "byCategory": by_cat,
        "kept": kept,
        "busy": busy,
        "target": target,
        "planId": plan_id,
        "ezbxPlanId": ezbx_plan_id,
        "ezbxScopeArgs": ezbx_scope_args,
        "before": {"itemCount": len(items), "bytes": bytes_before},
    }


def _cleanup_apply(store, box, categories, confirmation, plan_id):
    if not re.fullmatch(r"[0-9a-f]{64}", str(plan_id or "")):
        raise HarnessError("Preview cleanup first before confirming.")
    targets = []
    fresh = _cleanup_preview(store, box, categories, targets)
    if confirmation != fresh["target"]:
        raise HarnessError(f"Type {fresh['target']} exactly to confirm.")
    if fresh["busy"]:
        raise HarnessError("End the active session before cleanup.")
    if fresh["planId"] != plan_id:
        raise HarnessError("Cleanup target list changed after preview. Preview again.")

    removed = []
    after_bytes = 0
    cats = fresh["categories"]
    if fresh["ezbxScopeArgs"] is not None:
        result = box._ask("destroy", "--box", box.name, *fresh["ezbxScopeArgs"], "--yes", "--plan-id", fresh["ezbxPlanId"], seconds=620)["data"]
        removed.extend(result.get("removed") or [])
        if "docker_remove" in cats:
            after_bytes += (result.get("after") or {}).get("stateBytes") or 0
        if "docker_remove" in cats or "docker_images" in cats:
            (box.home / "build.json").unlink(missing_ok=True)

    for category, path, signature in targets:
        if _manifest(store, path) != signature:
            raise HarnessError("Cleanup target changed. Preview again.")
        if category == "cli_binary":
            windows(store, box.kind, remove=True)
        elif path.is_file():
            path.unlink()
        else:
            shutil.rmtree(path)
        removed.append(f"removed {category} {path}")

    if "cli_binary" in cats:
        after_bytes += folder_stats(store.home / "cli" / box.kind)[0]
    if "temp_cache" in cats:
        after_bytes += sum(folder_stats(p)[0] for p in temp_cache_paths(store, box.kind))
    if "conversation_history" in cats:
        after_bytes += sum(folder_stats(p)[0] for p in history_entries(store, box.kind))

    reclaimed = max(0, fresh["before"]["bytes"] - after_bytes)
    return {
        "message": f"Removed {len(removed)} item(s). Protected data and workspace preserved.",
        "removed": removed,
        "kept": fresh["kept"],
        "before": fresh["before"],
        "after": {"bytes": after_bytes, "remainingConfigured": box.is_set_up},
        "reclaimedBytes": reclaimed,
    }


def _verify_install(store, box, target="both"):
    checks = []
    if target in ("windows", "both") and box.kind in SIGN_IN:
        path = find(box.kind)
        if path and not is_desktop_bundled(box.kind, path):
            ver = windows_version(path, box.kind)
            checks.append({"scope": "windows", "ok": bool(ver), "path": path, "version": ver or "unknown",
                           "detail": f"Detected {ver}" if ver else "Executable found, version check failed"})
        else:
            checks.append({"scope": "windows", "ok": False, "path": None, "version": None,
                           "detail": "No standalone Windows CLI detected (desktop apps are excluded)"})
        desktop = detect_desktop_app(box.kind)
        checks.append({"scope": "desktop", "ok": True, "detected": desktop["detected"], "path": desktop["path"],
                       "detail": "Desktop app protected" if desktop["detected"] else "No desktop app detected"})
    if target in ("docker", "both"):
        if not box.is_set_up:
            checks.append({"scope": "docker", "ok": False, "detail": "Box is not configured yet."})
        else:
            try:
                rt = ezbx_info()
                st = box.status()
                if st.get("state") not in ("stopped", "running"):
                    raise HarnessError("Box state is unknown or incomplete. Verification did not run.")
                problems = box.problems()
                checks.append({
                    "scope": "docker",
                    "ok": rt["found"] and not any(p.get("status") == "fail" for p in problems),
                    "ezbxVersion": rt.get("version"),
                    "state": st.get("state"),
                    "problems": problems,
                    "detail": f"Box state {st.get('state')}; {len(problems)} warning/failure(s)." if problems else f"Box state {st.get('state')}; checks passed.",
                })
            except HarnessError as error:
                checks.append({"scope": "docker", "ok": False, "detail": str(error)})
    ok = all(c["ok"] for c in checks if c["scope"] != "desktop") if checks else False
    return {"ok": ok, "checks": checks, "message": "Verification passed." if ok else "Verification reported items to review."}


def manage(store, kind, action, confirmation="", plan_id="", label="", target="", categories=None, privacy=None):
    if action == "privacy":
        return save_privacy(store, privacy or {})
    if kind not in BOXES:
        raise HarnessError("Unknown provider.")
    box = Box(store, kind)
    if target and (target not in ("windows", "docker", "both") or (kind == "local" and target != "docker")):
        raise HarnessError("Choose a supported target. Local models run only in Docker.")
    if action == "inspect":
        desktop = detect_desktop_app(kind) if kind in SIGN_IN else {"detected": False, "path": None, "protected": True}
        win_path = find(kind) if kind in SIGN_IN else None
        if win_path and is_desktop_bundled(kind, win_path):
            win_path = None
        return {
            "kind": kind,
            "name": box.name,
            "windows": {"path": win_path, "version": windows_version(win_path, kind) if win_path else None, "desktop": desktop},
            "docker": docker_inspect(box, probe_versions=True),
            "protectedPaths": protected_summary(store, kind, desktop),
        }
    if action == "verify":
        return _verify_install(store, box, target or ("docker" if kind == "local" else "both"))
    if store.paused:
        raise HarnessError("Resume the harness first.")
    with store.lock(f"box-{kind}") as held:
        if not held:
            raise HarnessError("Finish the active run before changing its installation.")
        box = Box(store, kind)
        if action == "name":
            return box.set_label(label)
        if action == "stop":
            if not box.is_set_up:
                raise HarnessError("Box is not configured.")
            box.stop()
            return {"message": f"Stopped box {box.name}."}
        if action == "rebuild":
            return _update_docker_box(store, box, rebuild=True)
        if action == "update":
            chosen = target or "docker"
            msgs = []
            if chosen in ("docker", "both") and box.is_set_up:
                msgs.append(_update_docker_box(store, box, rebuild=False)["message"])
            if chosen in ("windows", "both") and kind in SIGN_IN:
                msgs.append(windows(store, kind, remove=False)["message"])
            if not msgs:
                raise HarnessError("Nothing configured to update for the selected target.")
            return {"message": " ".join(msgs)}
        if action == "repair":
            chosen = target or ("docker" if kind == "local" else "both")
            msgs = []
            if chosen in ("windows", "both") and kind in SIGN_IN and (store.home / "cli" / kind).exists():
                msgs.append(windows(store, kind, remove=False)["message"])
            if chosen in ("docker", "both") and box.is_set_up:
                box.stop()
                msgs.append(_update_docker_box(store, box, rebuild=False)["message"])
            if not msgs:
                raise HarnessError("Nothing installed to repair for the selected target.")
            return {"message": " ".join(msgs)}
        if action == "install":
            chosen = target or ("windows" if kind in SIGN_IN else "docker")
            if confirmation != kind:
                raise HarnessError("Type the provider ID to confirm this installation.")
            msgs = []
            if chosen in ("windows", "both"):
                msgs.append(windows(store, kind, remove=False)["message"])
            if chosen in ("docker", "both"):
                box.set_up(locked=True)
                msgs.append(f"Docker box {box.name} is ready.")
            return {"message": " ".join(msgs)}
        if action == "reinstall":
            chosen = target or ("windows" if kind in SIGN_IN else "docker")
            if confirmation != (box.name if chosen in ("docker", "both") else kind):
                raise HarnessError("Type the exact name shown to confirm clean reinstall.")
            msgs = []
            if chosen in ("windows", "both"):
                msgs.append(windows(store, kind, remove=False)["message"])
            if chosen in ("docker", "both"):
                msgs.append(_update_docker_box(store, box, rebuild=True)["message"])
            return {"message": " ".join(msgs)}
        if action == "uninstall":
            if confirmation != kind:
                raise HarnessError("Type the provider ID to confirm this Windows change.")
            return windows(store, kind, remove=True)
        if action == "cleanup_preview":
            return _cleanup_preview(store, box, categories or [])
        if action == "cleanup_apply":
            return _cleanup_apply(store, box, categories or [], confirmation, plan_id)
        if action in CLEAN:
            if not box.is_set_up:
                raise HarnessError("Select a configured box and cleanup action.")
            box.check_version(("cleanup-plan",))
            _verify_box_config(box)
            args = ["destroy", "--box", box.name, *CLEAN[action]]
            if not plan_id:
                return box._ask(*args, "--plan")["data"]
            if confirmation != box.name or not re.fullmatch("[0-9a-f]{64}", plan_id):
                raise HarnessError("Preview first and type the exact box name.")
            result = box._ask(*args, "--yes", "--plan-id", plan_id, seconds=620)["data"]
            if action in ("remove", "builds"):
                (box.home / "build.json").unlink(missing_ok=True)
            return {
                "message": f"Removed {len(result['removed'])} items. Workspace preserved.",
                "removed": result.get("removed") or [],
                "kept": result.get("kept") or [],
                "before": result.get("before"),
                "after": result.get("after"),
            }
        raise HarnessError("Unknown maintenance action.")


def toml_config(box):
    return tomllib.loads((box.home / "ezbx.toml").read_text(encoding="utf-8"))["box"]
