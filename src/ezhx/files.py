"""Look at a project's files, or an agent's copy of them, without trusting what is there."""

import base64
import os
import stat
from pathlib import Path, PurePosixPath

from .core.model import HarnessError, Image
from .core.safety import WORKAREA_SKIP_DIRS, workarea_private_path
from .workspace import _is_link, git, is_git_repo, place

LARGEST = 1_000_000  # bytes of one file to show
MOST = 20_000  # files to list
IMAGE_BYTES, IMAGES = 5_000_000, 5
KINDS = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg", b"GIF87a": "image/gif", b"GIF89a": "image/gif"}


def listed_workarea(folder):
    """The non-private files inside a non-Git work area folder."""
    base = Path(folder)
    if not base.is_dir():
        return []
    found = []
    for root_dir, folders, files in os.walk(base, followlinks=False):
        root = Path(root_dir)
        keep = []
        for name in sorted(folders, key=str.casefold):
            full = root / name
            if name.casefold() in WORKAREA_SKIP_DIRS or os.path.lexists(full / ".git"):
                continue
            try:
                if _is_link(os.lstat(full)):
                    continue
            except OSError:
                continue
            keep.append(name)
        folders[:] = keep
        for name in sorted(files, key=str.casefold):
            full = root / name
            rel = full.relative_to(base).as_posix()
            if workarea_private_path(rel):
                continue
            try:
                info = os.lstat(full)
            except OSError:
                continue
            if _is_link(info) or not stat.S_ISREG(info.st_mode):
                continue
            found.append(rel)
            if len(found) >= MOST:
                return found
    return found


def read_workarea(folder, name):
    """One non-private file from a non-Git work area folder. Links are never followed."""
    path = clean(name)
    if workarea_private_path(path.as_posix()):
        raise HarnessError("That file is private and can't be shown.")
    at = Path(folder)
    found = None
    for part in path.parts:
        if part.casefold() in WORKAREA_SKIP_DIRS:
            raise HarnessError("That file can't be shown.")
        at = at / part
        try:
            found = os.lstat(at)
        except (OSError, ValueError):
            raise HarnessError("That file isn't there any more.") from None
        if _is_link(found):
            return {"note": "This is a link, so it isn't opened."}
    if not found or not stat.S_ISREG(found.st_mode):
        raise HarnessError("That isn't a file.")
    if found.st_size > LARGEST:
        return {"note": f"Too large to show here ({found.st_size // 1000} KB)."}
    try:
        with at.open("rb") as file:
            return shown(file.read(LARGEST + 1))
    except OSError:
        raise HarnessError("That file isn't there any more.") from None


def listed(repo, commit="HEAD"):
    """The files in one commit, or in a non-Git work area."""
    if commit is None or not is_git_repo(repo):
        return listed_workarea(repo)
    names = git("-C", repo, "ls-tree", "-r", "-z", "--name-only", commit, text=False).decode("utf-8", "replace").split("\0")
    return [name for name in names if name][:MOST]


def in_copy(work, record):
    """The files in an agent's copy as it is now, leaving out what .gitignore does."""
    names = work.inside(record, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
    top = place(record)
    return sorted(name for name in dict.fromkeys(names) if name and os.path.lexists(top / name))[:MOST]


def clean(name):
    """A path that stays inside its folder and away from Git's own files."""
    path = PurePosixPath(str(name))
    if not path.parts or path.is_absolute() or "\\" in str(name) or ":" in str(name) or any(part in ("..", ".") or part.casefold() == ".git" for part in path.parts):
        raise HarnessError("That file can't be shown.")
    return path


def shown(data):
    if len(data) > LARGEST:
        return {"note": f"Too large to show here ({len(data) // 1000} KB)."}
    if b"\0" in data[:8000]:
        return {"note": "Not text, so it can't be shown."}
    return {"text": data.decode("utf-8", "replace")}


def read_commit(repo, commit, name):
    if commit is None or not is_git_repo(repo):
        return read_workarea(repo, name)
    path = clean(name)
    size = int(git("-C", repo, "cat-file", "-s", f"{commit}:{path}"))
    if size > LARGEST:
        return {"note": f"Too large to show here ({size // 1000} KB)."}
    return shown(git("-C", repo, "cat-file", "blob", f"{commit}:{path}", text=False))


def read_copy(record, name):
    """One file from an agent's copy. A link is never followed, because the agent could point it anywhere."""
    parts = clean(name).parts
    if hasattr(os, "O_NOFOLLOW"):
        return _read_copy_nofollow(place(record), parts)
    at = place(record)
    for part in parts:
        at = at / part
        try:
            found = os.lstat(at)
        except (OSError, ValueError):
            raise HarnessError("That file isn't there any more.") from None
        if stat.S_ISLNK(found.st_mode) or getattr(found, "st_reparse_tag", 0):
            return {"note": "This is a link, so it isn't opened."}
    if not stat.S_ISREG(found.st_mode):
        raise HarnessError("That isn't a file.")
    if found.st_size > LARGEST:
        return {"note": f"Too large to show here ({found.st_size // 1000} KB)."}
    try:
        with at.open("rb") as file:
            return shown(file.read(LARGEST + 1))
    except OSError:
        raise HarnessError("That file isn't there any more.") from None


def _read_copy_nofollow(root, parts):
    import errno
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        dfd = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        raise HarnessError("That file isn't there any more.") from None
    try:
        for part in parts[:-1]:
            try:
                nxt = os.open(part, flags, dir_fd=dfd)
            except OSError as error:
                if error.errno == errno.ELOOP:
                    return {"note": "This is a link, so it isn't opened."}
                raise HarnessError("That file isn't there any more.") from None
            if not stat.S_ISDIR(os.fstat(nxt).st_mode):
                os.close(nxt)
                raise HarnessError("That file isn't there any more.")
            os.close(dfd)
            dfd = nxt
        try:
            fd = os.open(parts[-1], flags, dir_fd=dfd)
        except OSError as error:
            if error.errno == errno.ELOOP:
                return {"note": "This is a link, so it isn't opened."}
            raise HarnessError("That file isn't there any more.") from None
    finally:
        os.close(dfd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            os.close(fd)
            raise HarnessError("That isn't a file.")
        if info.st_size > LARGEST:
            os.close(fd)
            return {"note": f"Too large to show here ({info.st_size // 1000} KB)."}
        with os.fdopen(fd, "rb") as file:
            return shown(file.read(LARGEST + 1))
    except HarnessError:
        raise
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        raise HarnessError("That file isn't there any more.") from None


def images_from(given):
    """Check pictures sent by the app. What they are is read from the picture, not from what the app says."""
    if not isinstance(given, list) or len(given) > IMAGES:
        raise HarnessError(f"Add up to {IMAGES} images.")
    found = []
    for each in given:
        try:
            data = base64.b64decode(each, validate=True)
        except (TypeError, ValueError):
            raise HarnessError("One of the images couldn't be read.") from None
        kind = next((kind for start, kind in KINDS.items() if data.startswith(start)), "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None)
        if not kind:
            raise HarnessError("Images can be PNG, JPEG, GIF or WebP.")
        if len(data) > IMAGE_BYTES:
            raise HarnessError(f"An image can be up to {IMAGE_BYTES // 1_000_000} MB.")
        found.append(Image(kind, each))
    return tuple(found)
