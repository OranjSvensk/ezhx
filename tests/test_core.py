import ast
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import ezhx.core
from ezhx.core import runner
from ezhx.core.model import Decision, Event, HarnessError, RunSpec
from ezhx.core.store import Store, put, read

from .fake import ASK, DONE, FakeApprover, FakeSession


class CoreTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.store = Store(self.home)

    def go(self, session, approver=None, mode="write", **extra):
        spec = RunSpec("fake", "Add a hello function", self.home, mode)
        run_id = runner.run(self.store, spec, lambda spec: session, approver or FakeApprover(), **extra)
        return self.store.run(run_id), [e["kind"] for e in self.store.events(run_id)]


class RunTests(CoreTest):
    def test_a_run_is_saved_from_prompt_to_ending(self):
        session, shown = FakeSession(Event("text", {"text": "héllo\u2028"}), DONE), []
        run, kinds = self.go(session, show=shown.append)
        self.assertEqual((run["status"], run["provider"], run["mode"]), ("done", "fake", "write"))
        self.assertTrue(run["ended"])
        self.assertEqual(kinds, ["prompt", "text", "done", "ended"])
        self.assertEqual([e.kind for e in shown], kinds)
        self.assertEqual(self.store.events(run["id"])[1]["data"]["text"], "héllo\u2028")
        self.assertTrue(session.stopped)
        self.assertFalse(list(self.home.glob("runs/*.lock")))

    def test_every_event_is_saved_before_it_is_shown(self):
        def show(event):
            run_id = self.store.runs()[0]["id"]
            self.assertEqual(self.store.events(run_id)[-1]["kind"], event.kind)
        self.assertEqual(self.go(FakeSession(DONE), show=show)[0]["status"], "done")

    def test_allow_and_deny_reach_the_agent(self):
        for reply in (Decision(True), Decision(False, "Not that file")):
            session = FakeSession(ASK, DONE)
            _, kinds = self.go(session, FakeApprover(reply))
            self.assertEqual(session.answers, [("a1", reply)])
            self.assertIn("approval_answered", kinds)

    def test_anything_but_a_clear_yes_is_a_no(self):
        for reply in (None, True, "yes", Decision("yes")):
            session = FakeSession(ASK, DONE)
            self.go(session, FakeApprover(reply))
            self.assertIs(session.answers[0][1].allow, False)

    def test_a_read_only_run_is_refused_without_asking(self):
        session, approver = FakeSession(ASK, DONE), FakeApprover()
        self.go(session, approver, mode="read")
        self.assertEqual(approver.asked, [])
        self.assertIs(session.answers[0][1].allow, False)

    def test_other_endings(self):
        secret = "sk-not-a-real-key"
        for script, status, detail in ((Event("failed", {"detail": "Signed out"}), "failed", "Signed out"),
                                       (Event("text"), "failed", "The agent ended without finishing."),
                                       (KeyboardInterrupt(), "stopped", "Stopped with Ctrl+C."),
                                       (RuntimeError(secret), "failed", "RuntimeError")):
            session = FakeSession(script)
            run, _ = self.go(session)
            self.assertEqual((run["status"], run["detail"]), (status, detail))
            self.assertTrue(session.stopped)

    def test_an_agent_that_cannot_be_stopped_is_reported(self):
        session = FakeSession(DONE)
        session.stop = lambda: 1 / 0
        run, _ = self.go(session)
        self.assertEqual(run["status"], "failed")
        self.assertIn("may still be running", run["detail"])


class PauseTests(CoreTest):
    def test_nothing_starts_while_paused(self):
        self.store.pause()
        with self.assertRaises(HarnessError):
            self.go(FakeSession(DONE))
        self.assertEqual(self.store.runs(), [])
        self.store.resume()
        self.assertEqual(self.go(FakeSession(DONE))[0]["status"], "done")

    def test_pause_stops_a_running_agent(self):
        session = FakeSession(Event("text"), hang=True)
        timer = threading.Timer(0.2, Store(self.home).pause)  # as another terminal would
        timer.start()
        self.addCleanup(timer.join)
        run, kinds = self.go(session)
        self.assertEqual((run["status"], run["detail"]), ("stopped", "Paused."))
        self.assertTrue(session.stopped)
        self.assertEqual(kinds.count("ended"), 1)

    def test_pause_keeps_trying_until_the_agent_stops(self):
        session, stop, tries = FakeSession(hang=True), FakeSession.stop, []

        def stubborn():
            tries.append(1)
            if len(tries) == 1:
                raise OSError
            stop(session)
        session.stop = stubborn
        timer = threading.Timer(0.2, self.store.pause)
        timer.start()
        self.addCleanup(timer.join)
        self.assertEqual(self.go(session)[0]["status"], "stopped")

    def test_a_yes_given_after_a_pause_does_not_count(self):
        session = FakeSession(ASK, DONE)
        run, kinds = self.go(session, FakeApprover(before=self.store.pause))
        self.assertEqual(session.answers, [])
        self.assertNotIn("approval_answered", kinds)
        self.assertEqual(run["status"], "stopped")


class StoreTests(CoreTest):
    CRASH = ("import os, sys; from pathlib import Path; from ezhx.core.model import *; from ezhx.core.store import Store\n"
             "store = Store(sys.argv[1])\n"
             "with store.running(RunSpec('fake', 'x', Path('.'))) as run_id:\n"
             "    store.log(run_id, Event('text', {'text': 'kept'})); print(run_id, flush=True); sys.stdin.readline(); os._exit(1)")

    def test_a_run_whose_program_died_is_interrupted_and_keeps_its_log(self):
        process = subprocess.Popen([sys.executable, "-c", self.CRASH, str(self.home)], text=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        run_id = process.stdout.readline().strip()
        self.assertEqual(self.store.recover(), [])  # still alive in the other program
        self.assertEqual(self.store.run(run_id)["status"], "running")
        process.communicate("\n", timeout=10)
        with (self.home / "runs" / f"{run_id}.jsonl").open("a") as file:
            file.write('{"at": "cut sho')
        self.assertEqual(self.store.recover(), [run_id])
        self.assertEqual(self.store.run(run_id)["status"], "interrupted")
        self.assertEqual([e["data"]["text"] for e in self.store.events(run_id)], ["kept"])
        self.assertEqual(self.store.recover(), [])

    def test_the_first_ending_wins(self):
        run, _ = self.go(FakeSession(DONE))
        self.assertFalse(self.store.finish(run["id"], "failed"))
        self.assertEqual(self.store.run(run["id"])["status"], "done")

    def test_a_run_id_cannot_leave_the_folder(self):
        for bad in ("../harness", "", "20260101-000000-abcdef12/.."):
            with self.assertRaises(HarnessError):
                self.store.events(bad)

    def test_bad_input_is_refused(self):
        with self.assertRaises(ValueError):
            Event("made_up")
        with self.assertRaises(ValueError):
            RunSpec("fake", "x", self.home, "admin")
        with self.assertRaises(ValueError):
            RunSpec("fake", "  ", self.home)


class BoundaryTests(unittest.TestCase):
    def test_core_only_uses_the_standard_library_and_itself(self):
        windows_only = {"ctypes", "msvcrt", "winreg", "_winapi", "winsound"}
        for path in Path(ezhx.core.__file__).parent.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
                if isinstance(node, ast.ImportFrom):
                    self.assertLessEqual(node.level, 1, path.name)
                    names = [] if node.level else [node.module]
                for name in names:
                    top = name.split(".")[0]
                    self.assertIn(top, sys.stdlib_module_names, path.name)
                    self.assertNotIn(top, windows_only, path.name)


class StartingProgramsTests(unittest.TestCase):
    def test_no_program_shares_the_apps_connection(self):
        """The app talks to the engine over standard input. On Windows, a program that inherits it can freeze."""
        import ast
        import ezhx
        for path in Path(ezhx.__file__).parent.rglob("*.py"):
            if path.name == "cli.py":  # only used from a terminal, where you type to the program
                continue
            for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in ("run", "Popen") and getattr(call.func.value, "id", "") == "subprocess":
                    given = {each.arg for each in call.keywords}
                    self.assertTrue(given & {"stdin", "input", None}, f"{path.name}:{call.lineno}")



class SavingTests(unittest.TestCase):
    def test_a_file_can_be_read_while_it_is_saved(self):
        """Windows refuses both at once, which made a run fail when the window looked at the same moment."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path, over, wrong = Path(folder) / "one.json", threading.Event(), []
            put(path, "0" * 4000)

            def look():
                while not over.is_set():
                    try:
                        if len(set(read(path))) != 1:
                            wrong.append("half a file")
                    except OSError as error:
                        wrong.append(type(error).__name__)
            looking = [threading.Thread(target=look) for _ in range(4)]
            for each in looking:
                each.start()
            try:
                for number in range(300):
                    put(path, str(number % 10) * 4000)
            finally:
                over.set()
                for each in looking:
                    each.join()
            self.assertEqual(wrong, [])
            self.assertEqual([each.name for each in Path(folder).iterdir()], ["one.json"])


if __name__ == "__main__":
    unittest.main()
