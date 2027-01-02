"""A separate copy of a project for an agent to work in, and what happens to its changes.

The agent's folder is never trusted. Git is always told where its own data is, so
nothing the agent writes, such as a swapped .git file, can make Git run a program.
"""

import json
import os
import re
import secrets
import shutil
import stat
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .core.model import HarnessError
from .core.safety import WORKAREA_SKIP_DIRS, private_path, secrets_in, workarea_private_path
from .core.store import Store, put, read
from .process import NO_WINDOW, find
from .runtime.ezbx import Box

WORKSPACE_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}")
MAX_WORKAREA_FILES = 10_000
MAX_WORKAREA_BYTES = 200 * 1024 * 1024
SHADOW_AUTHOR = {
    "GIT_AUTHOR_NAME": "ezhx",
    "GIT_AUTHOR_EMAIL": "ezhx@local",
    "GIT_COMMITTER_NAME": "ezhx",
    "GIT_COMMITTER_EMAIL": "ezhx@local",
}
# Names that Windows reserves, or can't hold. Files made in a box with : or \\ arrive with stand-ins from U+F001 to U+F0FF.
BAD_NAME = re.compile(r"(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?|.*[. ]|.*[\uf001-\uf0ff].*", re.S)
LINK_FROM_LINUX = 0xA000001D  # how a link made in a box looks to Windows, which can't follow it
HUNK = re.compile(rb"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SAFE = ["-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false", "-c", "core.longpaths=true", "-c", "core.quotePath=false"]
OLDEST_GIT = (2, 41)
DIFF = ["diff-tree", "-r", "--no-ext-diff", "--no-textconv", "--no-color", "--submodule=short"]


@dataclass(frozen=True)
class Review:
    """The exact changes that accept() would keep."""
    snapshot: str
    files: list[str]
    diff: str
    problems: list[str]
    ignored: list[str]  # files that .gitignore leaves out, so they would be lost


def git(*args, text=True, extra_env=None):
    program = find("git")
    if not program:
        raise HarnessError("Git isn't installed.")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    if extra_env:
        env.update(extra_env)
    done = subprocess.run([program, *SAFE, *map(str, args)], env=env, capture_output=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if done.returncode:
        reason = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise HarnessError(f"Git had a problem: {reason[-1][:300] if reason else 'no reason given'}")
    return done.stdout.decode("utf-8", "replace").strip() if text else done.stdout


def check_git():
    """Older versions can't be told to ignore an agent's own settings for how changes are shown."""
    found = re.search(r"(\d+)\.(\d+)", git("--version"))
    if not found or (int(found[1]), int(found[2])) < OLDEST_GIT:
        raise HarnessError(f"Git {OLDEST_GIT[0]}.{OLDEST_GIT[1]} or later is needed. This computer has {found[0] if found else 'an unknown version'}.")
    return found[0]


def raw(path):
    """A path Windows uses exactly as written. Otherwise it drops a dot at the end of a name."""
    return f"\\\\?\\{path}" if os.name == "nt" else str(path)


def name_statuses(inside, *ends):
    """(all_names, kept_names) between two commits in one git diff-tree call."""
    tokens = inside(*DIFF, "--no-renames", "--name-status", "-z", *ends).split("\0")
    all_names, kept = [], []
    for status, name in zip(tokens[0::2], tokens[1::2]):
        if not name:
            continue
        all_names.append(name)
        if not status.startswith("D"):
            kept.append(name)
    return all_names, kept


def problems(inside, *ends, file_names=None, kept_names=None, path_checker=private_path):
    """Private files, and added lines that look like secrets, between two commits. Says where, never what."""
    if file_names is None or kept_names is None:
        file_names, kept_names = name_statuses(inside, *ends)
    found = [f"{name} is a private file" for name in kept_names if path_checker(name)]
    found += [f"the name of a file holds {kind}" for name in kept_names for kind in secrets_in(name)]
    listed = iter(file_names)  # the patch lists files in the same order
    header, name, line, old, new = None, "", 0, 0, 0
    for text in inside(*DIFF, "--no-renames", "--text", "-U0", "-p", *ends, text=False).split(b"\n"):
        if old or new:  # inside a changed block, so this can't be a heading
            if text.startswith(b"+"):
                found += [f"{name}:{line} looks like it holds {kind}" for kind in secrets_in(text[1:].decode("utf-8", "replace"))]
                line, new = line + 1, new - 1
            elif text.startswith(b"-"):
                old -= 1
        elif text.startswith(b"diff --git "):
            if text != header:
                header, name = text, next(listed)
        elif block := HUNK.match(text):
            old, line, new = int(block[1] or 1), int(block[2]), int(block[3] or 1)
    return found


def _is_link(info):
    return bool(stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0))


def is_git_repo(path):
    """Whether path is inside a Git repository."""
    try:
        git("-C", str(path), "rev-parse", "--show-toplevel")
        return True
    except HarnessError:
        return False


def validate_workarea(path):
    """Check that a folder can safely be used as a work area."""
    if not path or not str(path).strip():
        raise HarnessError("Pick a folder for the work area.")
    target = Path(path).resolve()
    if not target.exists() or not target.is_dir():
        raise HarnessError("That work area folder doesn't exist.")
    if target == target.parent:
        raise HarnessError("Choose a folder inside the drive, not the drive root.")
    if target == Path.home().resolve():
        raise HarnessError("Choose a project or hub folder, not your whole user folder.")
    return target


def discover_git_repos(root, max_depth=2):
    """Find Git projects inside a work area folder without descending into skipped folders or links."""
    base = Path(root).resolve()
    if not base.is_dir() or os.path.lexists(base / ".git"):
        return []
    found = []

    def walk(folder, depth):
        if depth >= max_depth:
            return
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name.casefold())
        except OSError:
            return
        for entry in entries:
            if entry.name.casefold() in WORKAREA_SKIP_DIRS:
                continue
            try:
                info = os.lstat(entry.path)
            except OSError:
                continue
            if _is_link(info) or not stat.S_ISDIR(info.st_mode):
                continue
            sub = Path(entry.path)
            if os.path.lexists(sub / ".git"):
                found.append(str(sub.resolve()))
                continue
            walk(sub, depth + 1)

    walk(base, 0)
    return list(dict.fromkeys(found))


def _workarea_skip_file(name):
    low = name.casefold()
    return (low == ".env" or (low.startswith(".env.") and low != ".env.example")
            or low.endswith((".pem", ".pfx", ".p12")) or low == "workforce.json")


def _copy_workarea(source, dest):
    """Copy a non-Git work area into dest, leaving out private folders, nested repos, links and secrets."""
    dest.mkdir(parents=True, exist_ok=True)
    skipped_dirs, nested_repos, skipped_files = [], [], []
    file_count = byte_count = 0
    for folder, folders, files in os.walk(source, followlinks=False):
        root = Path(folder)
        keep = []
        for name in sorted(folders, key=str.casefold):
            full = root / name
            rel = full.relative_to(source).as_posix()
            try:
                info = os.lstat(full)
            except OSError:
                skipped_dirs.append(rel)
                continue
            if _is_link(info) or name.casefold() in WORKAREA_SKIP_DIRS:
                skipped_dirs.append(rel)
                continue
            if os.path.lexists(full / ".git"):
                nested_repos.append(rel)
                continue
            keep.append(name)
        folders[:] = keep
        rel_dir = root.relative_to(source)
        target_dir = dest if rel_dir == Path(".") else dest / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(files, key=str.casefold):
            full = root / name
            rel = full.relative_to(source).as_posix()
            try:
                info = os.lstat(full)
            except OSError:
                skipped_files.append(rel)
                continue
            if _is_link(info) or _workarea_skip_file(name):
                skipped_files.append(rel)
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            file_count += 1
            byte_count += info.st_size
            if file_count > MAX_WORKAREA_FILES or byte_count > MAX_WORKAREA_BYTES:
                raise HarnessError(
                    f"This work area is too large to copy safely (limit: {MAX_WORKAREA_FILES:,} files or {MAX_WORKAREA_BYTES // (1024 * 1024)} MB). Choose a smaller folder."
                )
            out = target_dir / name
            shutil.copyfile(raw(full), raw(out))
            if os.name != "nt" and (info.st_mode & 0o100):
                out.chmod(0o755)
    return {"skipped_dirs": skipped_dirs, "nested_repos": nested_repos, "skipped_files": skipped_files}


def _init_shadow_repo(git_dir, tree):
    """Create a bare shadow Git repository outside the agent's copy and record its baseline commit."""
    git("init", "--quiet", "--bare", "--template=", str(git_dir))
    git(f"--git-dir={git_dir}", "config", "core.autocrlf", "false")
    inside = lambda *args, **extra: git(f"--git-dir={git_dir}", f"--work-tree={tree}", *args, **extra)  # noqa: E731
    inside("add", "-A")
    tree_sha = inside("write-tree")
    commit = inside("commit-tree", tree_sha, "-m", "Baseline", extra_env=SHADOW_AUTHOR)
    inside("update-ref", "HEAD", commit)
    return commit


def _unlock(remove, path, _):
    os.chmod(path, stat.S_IWRITE)  # Windows won't delete a read-only file
    remove(path)


def place(record):
    """Where a copy is now. "tree" is where its agent works, and one that is set aside is somewhere else."""
    return Path(record.get("aside") or record["tree"])


class Workspaces:
    def __init__(self, store: Store):
        self.store, self.folder = store, store.home / "workspaces"
        self.folder.mkdir(exist_ok=True)

    # Records ----------------------------------------------------------------
    def _path(self, workspace_id, suffix=""):
        if not WORKSPACE_ID.fullmatch(workspace_id):
            raise HarnessError("Unknown workspace.")
        return self.folder / f"{workspace_id}{suffix}"

    def get(self, workspace_id):
        try:
            return json.loads(read(self._path(workspace_id, ".json")))
        except FileNotFoundError:
            raise HarnessError("Unknown workspace.") from None

    def all(self):
        found = []
        for path in sorted(self.folder.glob("*.json"), reverse=True):
            try:
                found.append(self.get(path.stem))
            except (HarnessError, ValueError, OSError):
                continue  # removed concurrently or damaged
        return found

    def _save(self, record, **changes):
        record.update(changes)
        put(self._path(record["id"], ".json"), json.dumps(record))
        return record

    def open_record(self, workspace_id):
        """The record, once it's safe to look at or change."""
        record = self.get(workspace_id)
        if record["state"] != "open":
            raise HarnessError(f"That workspace was already {record['state']}.")
        if record.get("box") and not record.get("aside"):
            Box(self.store, record["box"]).ensure_stopped()
        self.store.recover()
        if any(run["status"] == "running" and run["workspace"] == record["tree"] for run in self.store.runs()):
            raise HarnessError("An agent is still working there. Wait for it, or stop it first.")
        return record

    @staticmethod
    def inside(record, *args, **extra):
        return git(f"--git-dir={record['git_dir']}", f"--work-tree={place(record)}", *args, **extra)

    # The four steps ---------------------------------------------------------
    def _tree(self, workspace_id, box):
        """Where the copy goes. A box sees only its own folder, never the records here."""
        return (Box(self.store, box).folder / self._path(workspace_id).name if box else self._path(workspace_id)).resolve()

    def create(self, repo, base="HEAD", box=None, here=False):
        """Copy one commit of a Git project, or a safe copy of a non-Git work area, into a new folder."""
        check_git()
        self.make_room(box)
        workspace_id = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(4)}"
        tree = self._tree(workspace_id, box)
        if not is_git_repo(repo):
            source = validate_workarea(repo)
            git_dir = self._path(workspace_id, ".git")
            try:
                excluded = _copy_workarea(source, tree)
                commit = _init_shadow_repo(git_dir, tree)
            except BaseException:
                for each in (tree, git_dir):
                    if each.exists():
                        shutil.rmtree(raw(each), onexc=_unlock)
                raise
            return self._save({"id": workspace_id, "repo": str(source), "kind": "workarea", "tree": str(tree),
                               "base": commit, "snapshot": commit, "state": "open", "box": box, "here": here,
                               "git_dir": str(git_dir), "left_out": 0, "excluded": excluded})
        repo = git("-C", repo, "rev-parse", "--show-toplevel")
        commit = git("-C", repo, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}")
        tree.parent.mkdir(parents=True, exist_ok=True)
        git("-C", repo, "worktree", "add", "--quiet", "--detach", "--lock", tree, commit)
        return self._save({"id": workspace_id, "repo": repo, "kind": "project", "tree": str(tree), "base": commit, "snapshot": commit, "state": "open", "box": box, "here": here,
                           "git_dir": git("-C", tree, "rev-parse", "--absolute-git-dir"),
                           "left_out": len(git("-C", repo, "status", "--porcelain").splitlines())})

    def _move(self, record, to):
        """Move a whole copy, with everything in it. Git keeps track of where it is."""
        to.parent.mkdir(parents=True, exist_ok=True)
        try:
            if record.get("kind") == "workarea":
                shutil.move(raw(place(record)), raw(to))
            else:
                git("-C", record["repo"], "worktree", "move", "--force", "--force", place(record), to)
        except (HarnessError, OSError) as error:
            raise HarnessError(f"The changes from another chat couldn't be moved. Close anything that has them open, then try again. {error}") from None

    def make_room(self, box, but=None):
        """Set aside the copies in a box that wait for you, so an agent there can't alter them."""
        for record in self.all() if box else ():
            if record["state"] == "open" and record.get("box") == box and record["id"] != but and not record.get("aside"):
                Box(self.store, box).ensure_stopped()
                aside = (Box(self.store, box).waiting / self._path(record["id"]).name).resolve()
                self._move(record, aside)
                self._save(record, aside=str(aside))

    def carry_on(self, workspace_id):
        """Make a copy ready for its agent again, in the same folder as before, because that is where it remembers the conversation."""
        record = self.get(workspace_id)
        if record.get("box"):
            Box(self.store, record["box"]).ensure_stopped()  # never while another chat's agent is in there
        self.make_room(record.get("box"), but=workspace_id)
        if record["state"] == "open":
            record = self.open_record(workspace_id)
            if record.get("aside"):
                self._move(record, Path(record["tree"]))
                record = self._save(record, aside=None)
            return record
        if not record.get("cleaned") and not self._clean(record)["cleaned"]:
            raise HarnessError("Files from that chat are still in use. Close them, then try again.")
        tree = Path(record["tree"])
        if record.get("kind") == "workarea":
            source = validate_workarea(record["repo"])
            git_dir = self._path(workspace_id, ".git")
            try:
                excluded = _copy_workarea(source, tree)
                start = _init_shadow_repo(git_dir, tree)
            except BaseException:
                for each in (tree, git_dir):
                    if each.exists():
                        shutil.rmtree(raw(each), onexc=_unlock)
                raise
            return self._save(record, state="open", base=start, snapshot=start, seen=None, cleaned=False,
                              git_dir=str(git_dir), excluded=excluded, left_out=0)
        # What was kept is where it goes on from. Otherwise it is the project as it is now.
        start = record["commit"] if record["state"] == "accepted" else git("-C", record["repo"], "rev-parse", "--verify", "HEAD^{commit}")
        tree.parent.mkdir(parents=True, exist_ok=True)
        git("-C", record["repo"], "worktree", "add", "--quiet", "--detach", "--lock", tree, start)
        return self._save(record, state="open", base=start, snapshot=start, seen=None, cleaned=False, git_dir=git("-C", tree, "rev-parse", "--absolute-git-dir"),
                          left_out=len(git("-C", record["repo"], "status", "--porcelain").splitlines()))

    def _new_branch(self, record, prefix="ezhx/"):
        """A name for the kept changes. A chat can be kept more than once."""
        stem = f"{prefix}ezhx-{record['id']}" if prefix != "ezhx/" else f"ezhx/{record['id']}"
        first = name = stem
        number = 2
        while git("-C", record["repo"], "branch", "--list", name):
            name, number = f"{first}-{number}", number + 1
        return name

    def review(self, workspace_id):
        """Save the folder as it is now, and show how it differs from where it started."""
        record = self.open_record(workspace_id)
        self._refuse_nested_git(place(record))
        self._refuse_unusable(record)
        self.inside(record, "add", "-A")
        tree = self.inside(record, "write-tree")
        if tree != self.inside(record, "rev-parse", f"{record['snapshot']}^{{tree}}"):
            extra_env = SHADOW_AUTHOR if record.get("kind") == "workarea" else None
            commit = self.inside(record, "commit-tree", tree, "-p", record["base"], "-m", "Unfinished work", extra_env=extra_env)
            self.inside(record, "update-ref", f"refs/ezhx/{workspace_id}", commit)
            self._save(record, snapshot=commit)
        # Attributes come from the starting commit, so the agent can't mark its changes as binary to hide them.
        between = [f"--attr-source={record['base']}", *DIFF]
        ends = [record["base"], record["snapshot"]]
        all_names, kept_names = name_statuses(lambda *args, **extra: self.inside(record, *args, **extra), *ends)
        ignored = self.inside(record, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
        checker = workarea_private_path if record.get("kind") == "workarea" else private_path
        return Review(record["snapshot"], all_names,
                      self.inside(record, *between, "-p", "-M", *ends),
                      problems(lambda *args, **extra: self.inside(record, *args, **extra), *ends, file_names=all_names, kept_names=kept_names, path_checker=checker),
                      [name for name in ignored.split("\0") if name])

    def remember(self, workspace_id, agent, conversation):
        """Keep the agent's own ID for its conversation in this copy, so a follow-up can carry it on. None forgets it."""
        record = self.get(workspace_id)
        self._save(record, conversations={**record.get("conversations", {}), agent: conversation})

    def note(self, workspace_id, **what):
        """Keep something else about a finished copy, such as where its pull request is."""
        self._save(self.get(workspace_id), **what)

    def mark_seen(self, workspace_id, snapshot):
        """Remember which snapshot was shown, so accept can insist on that one."""
        self._save(self.get(workspace_id), seen=snapshot)

    def accept(self, workspace_id, snapshot, message, branch=None, *, author=None, branch_prefix=None, workforce_meta=None):
        """Put the reviewed changes on a new branch as one commit, or apply them back to a non-Git work area."""
        found, record = self.review(workspace_id), self.get(workspace_id)
        if found.snapshot != snapshot:
            raise HarnessError("The files changed since that review. Look at the changes again.")
        if found.snapshot == record["base"] or not found.files:
            raise HarnessError("There are no changes to accept.")
        if found.problems:
            raise HarnessError("These need fixing first: " + "; ".join(found.problems))
        if record.get("kind") == "workarea":
            if author is not None or workforce_meta is not None or branch is not None:
                raise HarnessError("Branches and Workforce identities need a Git project, not a non-Git work area.")
            return self._apply_workarea(record, snapshot)
        if not message.strip() or secrets_in(message):
            raise HarnessError("Write a commit message with no secrets in it.")
        prefix = branch_prefix or "ezhx/"
        branch = branch or self._new_branch(record, prefix=prefix)
        git("check-ref-format", "--branch", branch)
        extra_env = None
        if author is not None:
            name, email = author
            extra_env = {
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": email,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email,
            }
        commit = self.inside(record, "commit-tree", f"{snapshot}^{{tree}}", "-p", record["base"], "-m", message.strip(), extra_env=extra_env)
        self.inside(record, "update-ref", f"refs/heads/{branch}", commit, "0" * len(commit))  # only if it doesn't exist yet
        self._save(record, state="accepted", branch=branch, commit=commit, pull=None, workforce=workforce_meta)
        return self._clean(record)

    def _apply_workarea(self, record, snapshot):
        """Pre-flight check every changed file against the baseline, then apply back to the work area folder."""
        tokens = self.inside(record, *DIFF, "--no-renames", "--name-status", "-z", record["base"], snapshot).split("\0")
        changes = [(status, rel) for status, rel in zip(tokens[0::2], tokens[1::2]) if rel]
        dest_root = validate_workarea(record["repo"])
        plan = []
        for status, rel in changes:
            if status not in ("A", "M", "D"):
                raise HarnessError(f"Unsupported change type for {rel}.")
            rel_path = PurePosixPath(rel)
            if (not rel_path.parts or rel_path.is_absolute() or "\\" in rel or ":" in rel
                    or any(part in ("..", ".") or part.casefold() == ".git" for part in rel_path.parts)
                    or workarea_private_path(rel)):
                raise HarnessError(f"{rel} can't be applied to your work area.")
            current = dest_root
            for part in rel_path.parts:
                current = current / part
                if os.path.lexists(current) and _is_link(os.lstat(current)):
                    raise HarnessError(f"{rel} passes through a link in your work area and won't be changed.")
            target = dest_root.joinpath(*rel_path.parts)
            if not target.resolve(strict=False).is_relative_to(dest_root):
                raise HarnessError(f"{rel} is outside your work area and won't be changed.")
            if status == "A":
                if os.path.lexists(target):
                    raise HarnessError(f"{rel} already exists in your work area and was changed outside ezhx.")
                data = self.inside(record, "cat-file", "blob", f"{snapshot}:{rel}", text=False)
                plan.append((status, target, data))
            else:
                if not os.path.lexists(target):
                    raise HarnessError(f"{rel} was removed from your work area outside ezhx.")
                info = os.lstat(target)
                if not stat.S_ISREG(info.st_mode):
                    raise HarnessError(f"{rel} isn't a regular file in your work area.")
                base_bytes = self.inside(record, "cat-file", "blob", f"{record['base']}:{rel}", text=False)
                if target.read_bytes() != base_bytes:
                    raise HarnessError(f"{rel} changed in your work area outside ezhx. Discard or carry on from a fresh copy.")
                data = self.inside(record, "cat-file", "blob", f"{snapshot}:{rel}", text=False) if status == "M" else None
                plan.append((status, target, data))
        for status, target, data in plan:
            if status == "D":
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        self._save(record, state="accepted", branch=None, commit=None, pull=None, applied=len(plan))
        return self._clean(record)

    def reject(self, workspace_id, state="rejected"):
        """Throw the changes away. "unchanged" says there were none."""
        record = self.open_record(workspace_id)
        if record.get("commit") == record["base"]:
            state = "accepted"  # it went on from something you kept, and that is still kept
        return self._clean(self._save(record, state=state))

    def forget(self, workspace_id):
        """Delete a finished copy's record for good. Branches you kept stay in the project. Returns whether it could."""
        record = self.get(workspace_id)
        if record["state"] == "open":
            raise HarnessError("Keep or discard its changes first.")
        if not record.get("cleaned"):
            if Path(record["repo"]).exists():
                if not self._clean(record)["cleaned"]:
                    return False
            else:
                tree = Path(record["aside"]) if record.get("aside") else self._tree(record["id"], record.get("box"))
                targets = (tree, tree.with_name(f"{tree.name}.extra"), *([Path(record["git_dir"])] if record.get("kind") == "workarea" and record.get("git_dir") else []))
                try:
                    for each in targets:
                        if each.exists():
                            shutil.rmtree(raw(each), onexc=_unlock)
                except OSError:
                    return False
        self._path(workspace_id, ".json").unlink(missing_ok=True)
        return True

    def tidy(self):
        """Try again to remove finished folders that were still in use."""
        return [self._clean(record) for record in self.all() if record["state"] != "open" and not record.get("cleaned")]

    # Checks -----------------------------------------------------------------
    @staticmethod
    def _refuse_nested_git(tree):
        # Git runs inside nested projects while checking them, using settings the agent could have written.
        for folder, folders, files in os.walk(tree):
            if Path(folder) != tree and any(name.casefold() == ".git" for name in folders + files):
                raise HarnessError(f"There is another Git project inside: {Path(folder).relative_to(tree).as_posix()}. Remove its .git first.")

    def _refuse_unusable(self, record):
        """Name the files Windows can't keep, which would otherwise stop Git with an unclear message."""
        if os.name != "nt":
            return
        found = []
        for name in self.inside(record, "ls-files", "-z", "--others", "--modified", "--exclude-standard").split("\0"):
            if any(BAD_NAME.fullmatch(part) for part in name.split("/") if part):
                found.append(f"{name} has a name Windows can't use")
                continue
            try:
                kind = os.lstat(raw(place(record) / name)).st_reparse_tag if name else 0
            except FileNotFoundError:
                continue  # the agent deleted it
            if kind == LINK_FROM_LINUX:
                found.append(f"{name} is a link made in Linux")
        if found:
            more = f"; and {len(found) - 5} more" if len(found) > 5 else ""
            raise HarnessError("Windows can't keep these files. Ask the agent to rename or replace them: " + "; ".join(found[:5]) + more)

    def _clean(self, record):
        """Remove the folder and its saved snapshot. If a file is still in use, tidy() can finish later."""
        tree = Path(record["aside"]) if record.get("aside") else self._tree(record["id"], record.get("box"))
        try:
            for each in (tree, tree.with_name(f"{tree.name}.extra")):  # the second is what a run on this computer was given
                if each.exists():
                    shutil.rmtree(raw(each), onexc=_unlock)
            if record.get("kind") == "workarea":
                git_dir = Path(record["git_dir"]) if record.get("git_dir") else None
                if git_dir and git_dir.exists():
                    shutil.rmtree(raw(git_dir), onexc=_unlock)
            else:
                if Path(record["git_dir"]).exists():
                    git("-C", record["repo"], "worktree", "remove", "--force", "--force", place(record))
                git("-C", record["repo"], "update-ref", "-d", f"refs/ezhx/{record['id']}")
        except (OSError, HarnessError):
            return self._save(record, cleaned=False)
        return self._save(record, cleaned=True, aside=None)
