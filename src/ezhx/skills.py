"""Skills: folders of instructions an agent can read when a task needs them.

Yours are kept in the harness's own folder. A project can have some too, and those
are read from the commit a run starts from, so an agent can't change them for the next one.
"""

import io
import os
import re
import shutil
import stat
import tarfile
from pathlib import Path, PurePosixPath

from .core.model import HarnessError
from .workspace import git

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
FILES, BYTES = 300, 10_000_000  # the most one skill may hold, and the most a project may give in all
IN_PROJECT = (".agents/skills", ".claude/skills")
TOP = ".agents/skills"  # where they go in the box's home folder


def about(text):
    """The description at the top of a SKILL.md, on one line."""
    head = re.match(r"---\r?\n(.*?)\r?\n---", text, re.S)
    found = re.search(r"^description:[ \t]*(?:[>|][+-]?[ \t]*\r?\n)?(.+(?:\r?\n[ \t]+.+)*)", head[1], re.M) if head else None
    return " ".join(found[1].split()).strip("\"'")[:300] if found else ""


def _read(folder):
    """Every ordinary file in a skill, as {path: (data, can be run)}. Links are refused, because they could point anywhere."""
    found, size = {}, 0
    for place, folders, names in os.walk(folder):
        for name in [*folders, *names]:
            each = Path(place) / name
            info = os.lstat(each)
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0):
                raise HarnessError("That skill has a link in it, so it wasn't used.")
            if name in names:
                size += info.st_size
                if size > BYTES or len(found) >= FILES:
                    raise HarnessError("That folder is too large for a skill.")
                found[each.relative_to(folder).as_posix()] = (each.read_bytes(), bool(info.st_mode & 0o100) and os.name != "nt" or name.endswith(".sh"))
        folders[:] = [name for name in folders if name != ".git"]
    return found


def listed(store):
    found = []
    for each in sorted((store.home / "skills").glob("*/SKILL.md")):
        if NAME.fullmatch(each.parent.name):
            found.append({"name": each.parent.name, "about": about(each.read_text(encoding="utf-8", errors="replace"))})
    return found


def add(store, path):
    """Copy a skill folder in. The original isn't used after this, so changing it later does nothing until it is added again."""
    source = Path(path)
    if not NAME.fullmatch(source.name) or not (source / "SKILL.md").is_file():
        raise HarnessError("Pick a skill's own folder, with a SKILL.md in it and a name of letters, numbers and dashes.")
    files = _read(source)
    if not about(files["SKILL.md"][0].decode("utf-8", "replace")):
        raise HarnessError("Its SKILL.md needs a description at the top, so an agent knows when to use it.")
    kept, staged = store.home / "skills" / source.name, store.home / "skills" / f".{source.name}"
    if source.resolve() == kept.resolve():
        return listed(store)
    shutil.rmtree(staged, ignore_errors=True)
    for name, (data, runs) in files.items():
        target = staged / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if runs and os.name != "nt":
            target.chmod(0o755)
    backup = store.home / "skills" / f".{source.name}.old"
    shutil.rmtree(backup, ignore_errors=True)
    had = kept.exists()
    if had:
        kept.rename(backup)
    try:
        staged.rename(kept)
    except OSError:
        if had and backup.exists():
            backup.rename(kept)
        raise
    if had:
        shutil.rmtree(backup, ignore_errors=True)
    return listed(store)


def remove(store, name):
    """Delete the harness's copy. The folder it came from isn't touched."""
    if not NAME.fullmatch(str(name)):
        raise HarnessError("There is no skill with that name.")
    shutil.rmtree(store.home / "skills" / name, ignore_errors=True)
    return listed(store)


def hint(files, folder):
    """What to tell an agent that can't find them by itself."""
    found = [f"- {name.split('/')[-2]}: {about(data.decode('utf-8', 'replace'))}" for name, (data, _) in files.items() if name.startswith(f"{TOP}/") and name.count("/") == 3 and name.endswith("/SKILL.md")]
    return f"\n\n[From the harness: more skills are in {folder}/skills. When a task fits one, read its SKILL.md there first.\n" + "\n".join(found) + "]" if found else ""


def _in_project(repo, commit, top):
    if not git("-C", repo, "ls-tree", "-d", "--name-only", commit, "--", top).strip():
        return {}
    found, size = {}, 0
    with tarfile.open(fileobj=io.BytesIO(git("-C", repo, "archive", "--format=tar", commit, "--", top, text=False))) as packed:
        for each in packed:
            path = PurePosixPath(each.name).relative_to(top) if each.isreg() else None  # links are left out
            if path is None or len(path.parts) < 2 or not NAME.fullmatch(path.parts[0]):
                continue
            size += each.size
            if size > BYTES or len(found) >= FILES:
                raise HarnessError("This project's skills are too large to use. Turn skills off for this run.")
            found[path.as_posix()] = (packed.extractfile(each).read(), bool(each.mode & 0o100))
    names = {name.split("/")[0] for name in found if name.count("/") == 1 and name.endswith("/SKILL.md")}
    return {name: file for name, file in found.items() if name.split("/")[0] in names}


def gather(store, repo, commit, finds_own=False):
    """What to put in a box's home folder. Yours win over a project's with the same name.

    "finds_own" is for agents that look in the project's .agents folder themselves."""
    chosen = {}
    for top in IN_PROJECT[1:] if finds_own else IN_PROJECT:
        chosen.update(_in_project(repo, commit, top))
    for each in listed(store):
        chosen = {name: file for name, file in chosen.items() if name.split("/")[0] != each["name"]}
        chosen.update({f"{each['name']}/{name}": file for name, file in _read(store.home / "skills" / each["name"]).items()})
    return {f"{TOP}/{name}": file for name, file in chosen.items()}
