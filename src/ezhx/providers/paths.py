"""Whether a path an agent names is in its copy of the project, in a box or on this computer."""

import posixpath
import re
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

HANDED = "/home/agent/.agents"  # what the harness puts in a box: skills and past conversations


def _under(spec, name, folder):
    """The path from the top of a folder, or None if it's somewhere else."""
    name = str(name)
    if spec.seen_as:  # the agent is in a box, so its paths are the box's
        if name.startswith("file://"):
            name = unquote(name.removeprefix("file://"))
        target = PurePosixPath(posixpath.normpath(PurePosixPath(spec.seen_as) / name))
        folder = PurePosixPath(folder)
    else:
        if name.startswith("file://"):
            name = unquote(name.removeprefix("file://"))
        name = name[1:] if re.match(r"/[A-Za-z]:[\\/]", name) else name  # as Antigravity writes a Windows path
        target, folder = (Path(spec.workspace).resolve() / name).resolve(), Path(folder).resolve()
    return target.relative_to(folder) if target.is_relative_to(folder) else None


def within(spec, name):
    return _under(spec, name, spec.seen_as or spec.workspace)


def inside(spec, name):
    """The same, and None too if it belongs to Git."""
    found = within(spec, name)
    return None if found is None or ".git" in (part.casefold() for part in found.parts) else found


def handed(spec, name):
    """Whether it is in the folder the harness fills before each run: skills and its own past conversations."""
    folder = HANDED if spec.seen_as else spec.given
    return bool(folder) and _under(spec, name, folder) is not None
