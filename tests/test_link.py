import json
import os
import queue
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from ezhx import engine
from ezhx.core.store import Store
from ezhx.link import Link
from ezhx.providers.claude import Claude

from .test_claude import FAKE, ClaudeTest, gone


class App:
    """A pretend desktop app at the other end of the pipe."""

    def __init__(self, store):
        read, write = os.pipe()
        back, out = os.pipe()
        self._to, self._from = os.fdopen(write, "w", encoding="utf-8"), os.fdopen(back, encoding="utf-8")
        self._ends = os.fdopen(read, encoding="utf-8"), os.fdopen(out, "w", encoding="utf-8")
        self.replies, self.news, self._count, self._asking = {}, queue.Queue(), 0, threading.Lock()
        self._link = Link(store, *self._ends)
        self.served = threading.Thread(target=self._link.serve, daemon=True)
        self.served.start()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        for line in self._from:
            found = json.loads(line)
            if "event" in found:
                self.news.put(found)
            else:
                self.replies[found["id"]] = found

    def write(self, line):
        self._to.write(line + "\n")
        self._to.flush()

    def ask(self, method, **params):
        with self._asking:
            self._count += 1
            mine = self._count
        self.write(json.dumps({"id": mine, "method": method, "params": params}))
        end = time.monotonic() + 20
        while mine not in self.replies:
            if time.monotonic() > end:
                raise AssertionError(f"no reply to {method}")
            time.sleep(0.01)
        return self.replies[mine]

    def get(self, method, **params):
        found = self.ask(method, **params)
        if "error" in found:
            raise AssertionError(found["error"])
        return found["result"]

    def until(self, event, kind=None):
        while True:
            found = self.news.get(timeout=20)
            if found["event"] == event and (kind is None or found.get("kind") == kind):
                return found

    def close(self):
        if not self._to.closed:
            self._to.close()
        self.served.join(20)
        self._ends[1].close()
        self._reader.join(5)
        self._from.close()
        self._ends[0].close()


class LinkTests(ClaudeTest):
    def setUp(self):
        super().setUp()
        self.repo = self.top / "project"
        self.repo.mkdir()
        for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Test"), ("config", "user.email", "test@example.com"), ("commit", "-q", "--allow-empty", "-m", "Start")):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)
        self.mode = "edit"
        patcher = patch.dict(engine.PROVIDERS, claude=lambda: Claude([sys.executable, str(FAKE), self.mode, str(self.notes)]))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = App(self.store)
        self.addCleanup(self.app.close)
        self.project = self.app.get("add_project", path=str(self.repo))[0]

    def start(self, mode="edit", **extra):
        self.mode = mode
        return self.app.get("start", agent="claude", prompt="Add hello", project=self.project, write=True, **extra)["ticket"]

    def branches(self):
        return subprocess.run(["git", "-C", str(self.repo), "branch", "--format=%(refname:short)"], capture_output=True, text=True).stdout.split()

    def test_from_prompt_to_commit(self):
        ticket = self.start()
        began, asked = self.app.until("began"), self.app.until("run", "approval_needed")
        self.assertEqual((began["ticket"], asked["ticket"]), (ticket, ticket))
        self.assertEqual(asked["data"]["path"], "hello.py")
        running = self.app.get("state")["runs"][0]
        self.assertEqual((running["ticket"], running["status"], running["project"]), (ticket, "running", self.project))
        self.app.get("answer", ticket=ticket, request=asked["data"]["id"], allow=True)
        finished = self.app.until("finished")
        self.assertEqual((finished["status"], finished["workspace"]), ("done", began["workspace"]))
        found = self.app.get("review", workspace=began["workspace"])
        self.assertIn("+def hello():", found["diff"])
        done = self.app.get("accept", workspace=began["workspace"], snapshot=found["snapshot"], message="Added hello", branch="hello")
        self.assertEqual(done["branch"], "hello")
        self.assertEqual(self.branches(), ["hello", "main"])
        after = self.app.get("state")["runs"][0]
        self.assertEqual((after["changes"], after["branch"], after["ticket"]), ("accepted", "hello", None))
        self.assertEqual(self.app.get("events", run=began["run"])[0]["kind"], "prompt")

    def test_no_with_a_note_then_nothing_to_keep(self):
        ticket = self.start()
        asked = self.app.until("run", "approval_needed")
        self.app.get("answer", ticket=ticket, request=asked["data"]["id"], allow=False, note="Not that file")
        self.assertIsNone(self.app.until("finished")["workspace"])
        self.assertEqual(self.noted()["answer"]["response"]["message"], "Not that file")

    def test_only_a_clear_yes_to_the_open_question_counts(self):
        ticket = self.start()
        asked = self.app.until("run", "approval_needed")
        self.assertIn("isn't open", self.app.ask("answer", ticket=ticket, request="other", allow=True)["error"])
        self.app.get("answer", ticket=ticket, request=asked["data"]["id"], allow="yes")
        self.app.until("finished")
        self.assertEqual(self.noted()["answer"]["response"]["behavior"], "deny")

    def test_stopping_one_run(self):
        for mode, moment in (("hang", ("run", "text")), ("edit", ("run", "approval_needed"))):
            ticket = self.start(mode)
            self.app.until(*moment)
            self.app.get("stop", ticket=ticket)
            self.assertEqual(self.app.until("finished")["status"], "stopped")
            self.assertTrue(gone(self.noted()["pid"], self.notes))
        self.assertFalse(self.store.paused)
        self.assertIn("already ended", self.app.ask("stop", ticket=ticket)["error"])

    def test_pause_ends_a_run_that_is_waiting_for_an_answer(self):
        self.start()
        self.app.until("run", "approval_needed")
        self.app.get("pause")
        self.assertEqual(self.app.until("finished")["status"], "stopped")
        self.assertNotIn("answer", self.noted())
        self.start()
        self.assertIn("paused", self.app.until("finished")["error"])
        self.app.get("resume")
        self.assertFalse(self.app.get("state")["paused"])

    def test_closing_the_window_stops_everything(self):
        self.start("hang")
        self.app.until("run", "text")
        self.app.close()
        self.assertFalse(self.app.served.is_alive())
        self.assertTrue(gone(self.noted()["pid"], self.notes) and gone(self.noted()["child"], self.notes))
        self.assertEqual(self.store.runs()[0]["status"], "stopped")

    def test_changes_made_after_the_review_are_not_kept(self):
        ticket = self.start()
        self.app.get("answer", ticket=ticket, request=self.app.until("run", "approval_needed")["data"]["id"], allow=True)
        workspace = self.app.until("finished")["workspace"]
        found = self.app.get("review", workspace=workspace)
        (self.top / "home" / "workspaces" / workspace / "hello.py").write_text("other")
        self.assertIn("changed since", self.app.ask("accept", workspace=workspace, snapshot=found["snapshot"], message="x")["error"])

    def test_bad_requests_do_not_break_the_connection(self):
        for line in ("nonsense", "[]", "{}", '{"id": 90, "method": "serve"}', '{"id": 91, "method": "state", "params": []}'):
            self.app.write(line)
        self.assertIn("error", self.app.ask("events", run="../x"))
        self.assertEqual(self.app.ask("events", nothing=1)["error"], "Something went wrong (TypeError).")
        self.assertEqual(self.app.get("hello")["agents"], ["claude", "codex", "agy", "local"])
        self.assertIn("wasn't understood", self.app.replies[90]["error"])

    def test_projects(self):
        self.assertIn("error", self.app.ask("add_project", path=str(self.top)))
        self.assertIn("Add that project or work area first.", self.app.ask("start", agent="claude", prompt="x", project=str(self.top))["error"])
        self.assertEqual(self.app.get("add_project", path=str(self.repo)), [self.project])
        self.assertEqual(self.app.get("remove_project", path=self.project), [])
        self.assertTrue(self.repo.exists())

    def test_coffee_readings_reach_the_desktop(self):
        ticket = self.start("coffee")
        plan = self.app.until("plan")
        self.assertEqual((plan["ticket"], plan["boxed"], plan["limits"][0]["used"]), (ticket, False, 8))
        live = self.app.until("run", "plan_live")
        self.assertEqual((live["ticket"], live["data"]["used"]), (ticket, 72))
        self.assertEqual(self.app.until("finished")["status"], "done")

    def test_usage_check_and_models(self):
        self.assertEqual(self.app.get("usage", agent="claude")["limits"][0]["used"], 8)
        self.assertEqual(self.app.get("check", agent="claude")["plan"], "Claude Pro")
        self.assertIsNone(self.app.get("usage", agent="local"))


class ProcessTests(unittest.TestCase):
    def test_the_real_command_speaks_only_json_and_ends_with_its_pipe(self):
        import tempfile
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
            process = subprocess.Popen([sys.executable, "-m", "ezhx", "connect"], env={**os.environ, "EZHX_HOME": home}, text=True, encoding="utf-8",
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            out, errors = process.communicate('{"id": 1, "method": "hello"}\n{"id": 2, "method": "state"}\n', timeout=20)
            self.assertEqual((process.returncode, errors), (0, ""))
            self.assertTrue(all("result" in json.loads(line) for line in out.splitlines()), out)
            self.assertFalse(Store(home).runs())


if __name__ == "__main__":
    unittest.main()
