"""Put old chats away, and delete them for good.

A chat is named by its copy, or by its run if it never had one. One whose changes still wait for you, or that is
working, can't be put away or deleted. Deleting takes the log and the readable file. Branches you kept stay.
"""

import json
from datetime import datetime, timedelta, timezone

from . import history, lounge
from .core.model import HarnessError
from .core.store import put, read

KEEP, LONGEST = 3, 3650  # chats left for each agent when tidying up, and the most days to wait


def _load(store):
    try:
        found = json.loads(read(store.home / "archive.json"))
        days = found.get("days")
        return {"days": days if type(days) is int and 1 <= days <= LONGEST else None, "chats": {str(key): str(when) for key, when in dict(found.get("chats") or {}).items() if datetime.fromisoformat(str(when))}}
    except (OSError, ValueError, AttributeError, TypeError):
        return {"days": None, "chats": {}}


def _save(store, found):
    put(store.home / "archive.json", json.dumps(found))


def listed(store):
    return _load(store)


def _chats(store, work):
    """Every chat, newest first, as its name, agent, runs and copy's record."""
    records, talks, chats = {record["tree"]: record for record in work.all()}, lounge.run_ids(store), {}
    for run in store.runs():
        if run["id"] not in talks:
            record = records.get(run["workspace"])
            key = record["id"] if record else run["id"]
            chats.setdefault(key, {"key": key, "agent": run["provider"], "runs": [], "record": record})["runs"].append(run)
    return list(chats.values())


def _busy(chat):
    return any(run["status"] == "running" for run in chat["runs"]) or bool(chat["record"]) and chat["record"]["state"] == "open"


def away(store, work, keys):
    """Archive these. Returns how many could be."""
    found, free = _load(store), {chat["key"] for chat in _chats(store, work) if not _busy(chat)}
    now = datetime.now(timezone.utc).isoformat()
    going = [key for key in keys if key in free and key not in found["chats"]]
    found["chats"].update(dict.fromkeys(going, now))
    _save(store, found)
    return len(going)


def back(store, keys):
    found = _load(store)
    found["chats"] = {key: when for key, when in found["chats"].items() if key not in keys}
    _save(store, found)


def older(store, work, keep=KEEP):
    """What tidying up would archive: all but the newest few of each agent."""
    put_away, seen, found = _load(store)["chats"], {}, []
    for chat in _chats(store, work):
        if chat["key"] not in put_away:
            seen[chat["agent"]] = seen.get(chat["agent"], 0) + 1
            if seen[chat["agent"]] > keep and not _busy(chat):
                found.append(chat["key"])
    return found


def delete(store, work, keys):
    """Delete these for good. Returns how many were."""
    keys, gone = set(keys), []
    chats = _chats(store, work)
    history_files = history.all_files(store, work) if any(chat["key"] in keys and chat["record"] for chat in chats) else {}
    for chat in chats:
        if chat["key"] not in keys:
            continue
        if _busy(chat):
            if len(keys) == 1:
                raise HarnessError("Keep or discard its changes first, or wait until it has finished.")
            continue
        if record := chat["record"]:
            if not work.forget(record["id"]):
                continue  # a file in it is still in use, so it stays for next time
            for path in history_files.get(record["id"], ()):
                path.unlink(missing_ok=True)
        store.forget([run["id"] for run in chat["runs"]])
        gone.append(chat["key"])
    back(store, gone)
    return len(gone)


def due(store, days, now=None):
    """Which archived chats have waited that long."""
    now = now or datetime.now(timezone.utc)
    return [key for key, when in _load(store)["chats"].items() if days and now - datetime.fromisoformat(when) >= timedelta(days=days)]


def check_days(days):
    if days is not None and (type(days) is not int or not 1 <= days <= LONGEST):
        raise HarnessError(f"Pick a number of days from 1 to {LONGEST}.")


def set_days(store, days):
    """How long archived chats are kept. None keeps them."""
    check_days(days)
    _save(store, {**_load(store), "days": days})


def expire(store, work):
    return delete(store, work, found) if (found := due(store, _load(store)["days"])) else 0
