"""A terminal inside an agent's box, for you to use.

It is as closed in as the agent is. It counts as something that can change
files, so it is ended before any changes are shown or kept.
"""

import codecs
import secrets
import subprocess
import threading
from contextlib import nullcontext

from .core.model import HarnessError
from .process import NO_WINDOW, stop_tree, track_tree
from .runtime.ezbx import git_env

SIZES = range(2, 1001)
STARTING = "stty cols {columns} rows {rows}; tty > {note}; exec bash"


class Console:
    def __init__(self, box, workspace_id, columns, rows, said, ended):
        self.id, self.box, self.workspace, self._said, self._ended = secrets.token_hex(6), box, workspace_id, said, ended
        self._columns, self._rows = self._size(columns, rows)
        self._note, self._process, self._stop, self._ready = f"/tmp/ezhx-{self.id}", None, threading.Event(), threading.Event()
        self.thread, self.holds = None, False

    @staticmethod
    def _size(columns, rows):
        if type(columns) is not int or type(rows) is not int or columns not in SIZES or rows not in SIZES:
            raise HarnessError("That isn't a terminal size.")
        return columns, rows

    def start(self, shared):
        """Open it. With "shared", an agent is already working in the box, and the terminal ends when that does."""
        self.holds = not shared
        self.thread = threading.Thread(target=self._live, daemon=True)
        self.thread.start()

    def _live(self):
        problem = ""
        try:
            with self.box.up() if self.holds else nullcontext():
                problem = self._run()
        except HarnessError as error:
            problem = str(error)
        except Exception as error:
            problem = f"The terminal stopped ({type(error).__name__})."
        finally:
            self._ready.set()
            self._ended(self.id, problem)  # by now its box is stopped, if it was the one holding it

    def _run(self):
        """Pass words along until it closes. Returns a problem to show, or nothing."""
        try:
            where = f"/workspace/{self.workspace}"
            script = STARTING.format(columns=self._columns, rows=self._rows, note=self._note)
            command = self.box.command("script", "-qfc", script, "/dev/null", cwd=where, env=[*git_env(where), "TERM=xterm-256color", "LC_ALL=C.UTF-8"])
            self._process = subprocess.Popen(command, env=self.box.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, creationflags=NO_WINDOW)
            track_tree(self._process)
            self._ready.set()
            if self._stop.is_set():
                stop_tree(self._process)  # with the docker program ezbx started, which would hold the pipe open
            words = codecs.getincrementaldecoder("utf-8")("replace")
            while data := self._process.stdout.read1(16384):
                self._said(self.id, words.decode(data))
        except OSError:
            return "The terminal couldn't start."
        finally:
            if self._process:
                stop_tree(self._process)
                try:
                    self._process.wait(10)
                except subprocess.TimeoutExpired:
                    pass
                for pipe in (self._process.stdin, self._process.stdout):
                    try:
                        pipe.close()
                    except OSError:
                        pass
        return ""

    def type(self, text):
        self._ready.wait(30)
        try:
            self._process.stdin.write(str(text).encode("utf-8", "replace"))
            self._process.stdin.flush()
        except (AttributeError, OSError, ValueError):
            raise HarnessError("That terminal has closed.") from None

    def resize(self, columns, rows):
        columns, rows = self._size(columns, rows)
        if self._stop.is_set():
            return
        self._ready.wait(30)
        if self._stop.is_set():
            return
        try:
            subprocess.run(self.box.command("sh", "-c", f'stty -F "$(cat {self._note})" cols {columns} rows {rows}'), env=self.box.env, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=20, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def close(self, seconds=40):
        """End it, and wait until its box is stopped if it was the one holding it."""
        self._stop.set()
        if self._process:
            stop_tree(self._process)
        if self.thread:
            self.thread.join(seconds)
