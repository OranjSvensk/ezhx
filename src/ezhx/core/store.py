"""What is kept on disk: the list of runs, one log per run, and the pause switch."""

import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .model import Event, HarnessError, RunSpec
from .safety import redact

RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}")
ENDINGS = {"done", "failed", "stopped", "interrupted"}


def default_home():
    return Path(os.environ.get("EZHX_HOME") or Path.home() / ".ezhx")


def now():
    return datetime.now(timezone.utc).isoformat()


PUTTING = threading.Lock()  # inside this program they take turns. Another one, such as the terminal commands, can still be in the way
PATIENCE = 40  # tries, a twentieth of a second apart


def patiently(work):
    """Windows won't replace a file while something reads it, or read one that is being replaced. Both take a moment, so try again."""
    for tries in range(PATIENCE):
        try:
            return work()
        except PermissionError:
            if tries == PATIENCE - 1:
                raise
            time.sleep(0.05)


def read(path):
    with PUTTING:
        return patiently(lambda: path.read_text(encoding="utf-8"))


def put(path, text, **how):
    """Save a small file in one step, so a crash or a reader never sees half of it."""
    staged = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with PUTTING:
        staged.write_text(text, encoding="utf-8", **how)
        patiently(lambda: staged.replace(path))


class Store:
    def __init__(self, home):
        self.home = Path(home)
        self.logs = self.home / "runs"
        self.logs.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, provider TEXT, mode TEXT, workspace TEXT, prompt TEXT,
                status TEXT, detail TEXT, started TEXT, ended TEXT)""")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.home / "ezhx.sqlite3", timeout=8)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # Pause ------------------------------------------------------------------
    @property
    def paused(self):
        try:
            (self.home / "PAUSED").stat()
        except FileNotFoundError:
            return False
        except OSError:
            return True  # if the switch can't be read, assume it's on
        return True

    def pause(self):
        (self.home / "PAUSED").touch()

    def resume(self):
        (self.home / "PAUSED").unlink(missing_ok=True)

    # Runs -------------------------------------------------------------------
    def _file(self, run_id, suffix):
        if not RUN_ID.fullmatch(run_id):
            raise HarnessError("Unknown run.")
        return self.logs / f"{run_id}{suffix}"

    @contextmanager
    def _alive(self, run_id):
        """Hold a lock that the operating system lets go of if this program dies. Yields False if another program has it."""
        with self._lock(self._file(run_id, ".lock")) as held:
            yield held

    def lock(self, name):
        """The same kind of lock for something other than a run."""
        return self._lock(self.home / f"{name}.lock")

    @staticmethod
    @contextmanager
    def _lock(path):
        lock = sqlite3.connect(path, timeout=0, isolation_level=None)
        try:
            try:
                lock.execute("BEGIN EXCLUSIVE")
                held = True
            except sqlite3.OperationalError:
                held = False
            yield held
        finally:
            lock.close()

    @contextmanager
    def running(self, spec: RunSpec):
        """Record a run and keep it marked as alive. Yields its ID."""
        run_id = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(4)}"
        lock_path = self._file(run_id, ".lock")
        try:
            with self._alive(run_id) as held:  # locked before it is listed, so recover() never sees it unlocked
                if not held:
                    raise HarnessError("The run couldn't be started.")
                with self._db() as db:
                    db.execute("INSERT INTO runs VALUES (?,?,?,?,?,'running','',?,NULL)",
                               (run_id, spec.provider, spec.mode, str(spec.workspace), redact(spec.prompt), now()))
                yield run_id
        finally:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass  # another process (such as recover) may still hold it

    def finish(self, run_id, status, detail=""):
        """Record how a run ended. The first ending wins. Returns whether this was it."""
        if status not in ENDINGS:
            raise ValueError(f"Unknown ending: {status}")
        with self._db() as db:
            return db.execute("UPDATE runs SET status=?, detail=?, ended=? WHERE id=? AND status='running'",
                              (status, detail, now(), run_id)).rowcount == 1

    def recover(self):
        """Mark runs whose program is gone as interrupted. Returns their IDs."""
        found = []
        for run in self.runs():
            if run["status"] == "running":
                with self._alive(run["id"]) as ours:
                    if ours and self.finish(run["id"], "interrupted", "The harness closed before this run ended."):
                        found.append(run["id"])
        return found

    def runs(self):
        """Every run, newest first."""
        with self._db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM runs ORDER BY started DESC, id DESC")]

    def run(self, run_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise HarnessError("Unknown run.")
        return dict(row)

    def forget(self, run_ids):
        """Delete finished runs and their logs for good."""
        for run_id in run_ids:
            with self._db() as db:
                gone = db.execute("DELETE FROM runs WHERE id=? AND status<>'running'", (run_id,)).rowcount
            for suffix in (".jsonl", ".lock") if gone else ():
                try:
                    self._file(run_id, suffix).unlink(missing_ok=True)
                except PermissionError:
                    pass  # still open somewhere. Nothing lists it any more

    # Logs -------------------------------------------------------------------
    def log(self, run_id, event: Event):
        line = json.dumps({"at": now(), "kind": event.kind, "data": redact(event.data)})
        with self._file(run_id, ".jsonl").open("a", encoding="utf-8", newline="\n") as file:
            file.write(line + "\n")

    def events(self, run_id):
        """The saved log. A line cut short by a crash is skipped."""
        found = []
        try:
            lines = self._file(run_id, ".jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return found
        for line in lines:
            try:
                found.append(json.loads(line))
            except ValueError:
                continue
        return found
