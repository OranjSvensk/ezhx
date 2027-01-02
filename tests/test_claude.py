import contextlib
import ctypes
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from ezhx import cli
from ezhx.core import runner
from ezhx.core.model import Decision, Event, HarnessError, RunSpec
from ezhx.core.store import Store
from ezhx.process import child_env, find
from ezhx.providers.claude import Claude, ClaudeSession
from ezhx.terminal import TerminalApprover, plain, proposed

from .fake import FakeApprover

FAKE = Path(__file__).with_name("fake_claude.py")


def alive(pid, noted):
    """Whether the program that wrote its number down is still running. Windows soon gives a number to a new program, so one that began after "noted" is another."""
    if os.name == "nt":
        kernel, began, other = ctypes.WinDLL("kernel32"), ctypes.c_ulonglong(), ctypes.c_ulonglong()
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel.OpenProcess(0x101000, False, pid))
        if not handle:
            return False
        try:
            if kernel.WaitForSingleObject(handle, 0) == 0:
                return False  # it has ended, and something still holds on to its number
            kernel.GetProcessTimes(handle, ctypes.byref(began), *[ctypes.byref(other)] * 3)
            return began.value / 1e7 - 11644473600 <= noted + 0.05  # Windows counts from 1601
        finally:
            kernel.CloseHandle(handle)
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def gone(pid, notes):
    noted, end = notes.stat().st_mtime, time.monotonic() + 10
    while alive(pid, noted) and time.monotonic() < end:
        time.sleep(0.1)
    return not alive(pid, noted)


def pause_after_child(notes, store):
    """Avoid opening the notes during replacement on Windows. Never wait forever on startup failure."""
    ready = notes.with_suffix(".ready")
    deadline = time.monotonic() + 25
    while not ready.exists():
        if time.monotonic() >= deadline:
            store.pause()
            raise AssertionError("Fake Claude did not announce its child within 25 seconds")
        time.sleep(0.05)
    store.pause()


class ClaudeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.notes = self.top / "notes.json"
        self.store = Store(self.top / "home")

    def claude(self, mode):
        return Claude([sys.executable, str(FAKE), mode, str(self.notes)])

    def noted(self):
        return json.loads(self.notes.read_text(encoding="utf-8"))


class SessionTests(ClaudeTest):
    def go(self, mode, approver=None, kind="write", model=None):
        work = self.top / "a" / "b" / "work"
        work.mkdir(parents=True, exist_ok=True)
        run_id = runner.run(self.store, RunSpec("claude", "Add a hello function", work, kind, model), self.claude(mode).open, approver or FakeApprover())
        self.assertTrue(gone(self.noted()["pid"], self.notes))
        return self.store.run(run_id), self.store.events(run_id), work

    def test_an_allowed_edit(self):
        run, events, work = self.go("edit", model="haiku")
        self.assertEqual(run["status"], "done")
        self.assertTrue((work / "hello.py").is_file())
        self.assertEqual([e["kind"] for e in events], ["prompt", "conversation", "text", "tool_started", "approval_needed", "approval_answered", "tool_finished",
                                                       "file_changed", "usage", "done", "ended"])
        self.assertEqual(events[-3]["data"]["output_tokens"], 7)
        self.assertEqual(self.noted()["prompt"], "Add a hello function")
        self.assertEqual(self.noted()["args"][-2:], ["--model", "haiku"])

    def test_a_refused_edit_carries_the_reason(self):
        run, _, work = self.go("edit", FakeApprover(Decision(False, "Use another name")))
        self.assertEqual(run["status"], "done")
        self.assertFalse((work / "hello.py").exists())
        self.assertEqual(self.noted()["answer"]["response"], {"behavior": "deny", "message": "Use another name"})

    def test_an_edit_outside_the_folder_is_refused_without_asking(self):
        approver = FakeApprover()
        self.go("outside", approver)
        self.assertEqual(approver.asked, [])
        self.assertEqual(self.noted()["answer"]["response"]["behavior"], "deny")
        self.assertFalse((self.top / "outside.py").exists())

    def test_paths_inside_a_box(self):
        def check(name, seen_as="/workspace/run-1"):
            session = ClaudeSession(None, RunSpec("claude", "x", self.top, "write", seen_as=seen_as), set())
            given = {"file_path": name}
            return session._inside(given), session._shown(given)
        self.assertEqual(check("/workspace/run-1/src/a.py"), (True, "src/a.py"))
        self.assertEqual(check("src/../a.py"), (True, "a.py"))
        for bad in ("/workspace/run-2/a.py", "/workspace/run-1/../run-2/a.py", "/workspace/run-10/a.py", "../run-2/a.py", "/etc/passwd",
                    "/workspace/run-1/.git/config", "/workspace/run-1/lib/.GIT/config"):
            self.assertFalse(check(bad)[0], bad)
        self.assertEqual(check(str(self.top / "a.py"), None), (True, "a.py"))

    def test_what_each_mode_may_use(self):
        for kind, tools in (("read", "Read,Grep,Glob"), ("write", "Read,Grep,Glob,Edit,Write")):
            self.go("plain", kind=kind)
            args = self.noted()["args"]
            self.assertEqual(args[args.index("--tools") + 1], tools)
            self.assertLessEqual({"--restricted", "--strict-mcp-config"}, set(args))
            self.assertFalse([a for a in args if "danger" in a or "bare" in a])

    def test_keys_never_reach_the_agent(self):
        keys = dict.fromkeys(("ANTHROPIC_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY", "CLAUDE_CODE_USE_BEDROCK", "ANTHROPIC_BASE_URL"), "fake")
        with patch.dict(os.environ, keys):
            self.go("plain")
            self.assertFalse(set(keys) & set(self.noted()["env"]))
            self.assertIn("PATH", {name.upper() for name in child_env()})

    def test_no_prompt_is_sent_without_a_plan(self):
        run, _, _ = self.go("api-key")
        self.assertIn("isn't signed in with a plan", run["detail"])
        self.assertNotIn("prompt", self.noted())

    def test_only_five_hour_usage_streams_without_persistence(self):
        work = self.top / "coffee"
        work.mkdir()
        seen = []
        run = runner.run(self.store, RunSpec("claude", "Check", work, "write", None),
                         self.claude("coffee").open, FakeApprover(), show=seen.append)
        self.assertEqual([e.data for e in seen if e.kind == "plan_live"],
                         [{"label": "5 hours", "used": 72, "resets": 1900000000000}])
        self.assertFalse(any(e["kind"] == "plan_live" for e in self.store.events(run)))

    def test_problems_end_the_run(self):
        for mode, detail in (("extra-tool", "doesn't allow"), ("overage", "paid extra usage began"), ("fails", "Limit reached"), ("closes", "something broke")):
            with self.subTest(mode):
                run, _, _ = self.go(mode)
                self.assertEqual(run["status"], "failed")
                self.assertIn(detail, run["detail"])

    def test_pause_ends_the_agent_and_what_it_started(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            helper = pool.submit(pause_after_child, self.notes, self.store)
            run, _, _ = self.go("hang")
            helper.result()
        self.assertEqual((run["status"], run["detail"]), ("stopped", "Paused."))
        self.assertTrue(gone(self.noted()["child"], self.notes))

    def test_a_bad_model_name_is_refused(self):
        with self.assertRaises(HarnessError):
            self.claude("plain").open(RunSpec("claude", "x", self.top, "read", "--dangerous"))

    def test_check_and_usage(self):
        found = self.claude("plain").check()
        self.assertEqual((found["plan"], found["newer_than_tested"], found["models"]), ("Claude Pro", False, ["default", "haiku"]))
        self.assertEqual(self.claude("plain").usage(), {"limits": [{"label": "5 hours", "used": 8, "resets": "2026-12-26T23:20:00+00:00"}], "extra": True})
        self.assertIsNone(self.claude("no-usage").usage())

    def test_programs_in_the_current_folder_are_not_used(self):
        name = "planted-tool"
        for each in (name, f"{name}.bat"):
            (self.top / each).write_text("")
            (self.top / each).chmod(0o755)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.top)
        self.assertIsNone(find(name))
        os.chdir(self.top.parent)


class CommandTests(ClaudeTest):
    def setUp(self):
        super().setUp()
        self.repo = self.top / "project"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("commit", "-q", "--allow-empty", "-m", "Start")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout.strip()

    def harness(self, *args, mode="edit", reply="y"):
        out = io.StringIO()
        with (patch.dict(os.environ, EZHX_HOME=str(self.top / "home")), patch.dict(cli.PROVIDERS, {"claude": lambda: self.claude(mode)}, clear=True),
              patch("builtins.input", side_effect=[reply] if isinstance(reply, str) else reply),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(out)):
            code = cli.main([str(a) for a in args])
        return code, out.getvalue()

    def start(self, **extra):
        return self.harness("run", "claude", "Add a hello function", "--write", "--repo", self.repo, **extra)

    def test_from_prompt_to_commit(self):
        code, out = self.start()
        self.assertEqual(code, 0, out)
        for part in ("I'll add it.", "Run done.", "+def hello():", "ezhx accept"):
            self.assertIn(part, out)
        self.assertNotIn("\x1b", out)
        self.assertIn("\nWrite hello.py\n", out)  # the short path, not the full one
        self.assertIn("waiting for you", self.harness("runs")[1])
        code, out = self.harness("accept", "-m", "Added hello", "--branch", "hello")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.git("log", "--format=%s", "hello"), "Added hello\nStart")
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertIn("accepted", self.harness("runs")[1])

    def test_reject_and_nothing_waiting(self):
        self.start()
        self.assertEqual(self.harness("reject")[0], 0)
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "main")
        self.assertIn("Nothing is waiting", self.harness("diff")[1])

    def test_a_refused_edit_leaves_nothing_waiting(self):
        self.assertIn("Nothing was changed.", self.start(reply="n")[1])
        self.assertIn("unchanged", self.harness("runs")[1])
        self.assertIn("Nothing is waiting", self.harness("diff")[1])

    def test_accept_needs_the_version_that_was_shown(self):
        self.start()
        tree = next(p for p in (self.top / "home" / "workspaces").iterdir() if p.is_dir())
        (tree / "hello.py").write_text("other")
        self.assertIn("changed since", self.harness("accept", "-m", "x")[1])
        self.assertIn("+other", self.harness("diff")[1])
        self.assertEqual(self.harness("accept", "-m", "x")[0], 0)

    def test_carrying_on_in_the_same_copy(self):
        self.start()
        code, out = self.harness("run", "claude", "Again", "--write", "--in", self.harness("runs")[1][:8])
        self.assertEqual(code, 0, out)
        self.assertEqual(len(list((self.top / "home" / "workspaces").glob("*.json"))), 1)

    def test_a_read_only_run_leaves_no_copy(self):
        code, _ = self.harness("run", "claude", "Explain", "--repo", self.repo, mode="plain")
        self.assertEqual(code, 0)
        self.assertEqual([p for p in (self.top / "home" / "workspaces").iterdir() if p.is_dir()], [])

    def test_nothing_starts_when_a_limit_is_full_or_paused(self):
        code, out = self.start(mode="full")
        self.assertEqual((code, "limit is used up" in out), (1, True))
        self.harness("pause")
        self.assertIn("paused", self.start()[1])
        self.harness("resume")
        self.assertEqual(self.store.runs(), [])
        self.assertEqual(self.start()[0], 0)

    def test_doctor_and_usage(self):
        code, out = self.harness("doctor", mode="plain")
        self.assertEqual(code, 0, out)
        self.assertIn("signed in with Claude Pro", out)
        self.assertEqual(self.harness("doctor", mode="api-key")[0], 1)
        out = self.harness("usage")[1]
        self.assertIn("8% used", out)
        self.assertIn("extra usage is switched on", out)


class TerminalTests(unittest.TestCase):
    ASK = Event("approval_needed", {"id": "1", "tool": "Edit", "input": {"file_path": "a.py", "old_string": "a\nb", "new_string": "a\nc"}})

    def ask(self, approver, reply):
        with patch("builtins.input", side_effect=reply), contextlib.redirect_stdout(io.StringIO()) as out:
            return approver.ask(self.ASK), out.getvalue()

    def test_answers(self):
        for reply, wanted in (("y", Decision(True)), ("n", Decision(False)), ("", Decision(False)), ("use tabs", Decision(False, "use tabs"))):
            decision, out = self.ask(TerminalApprover(), [reply])
            self.assertEqual(decision, wanted)
            self.assertIn("-b\n+c", out)
        self.assertFalse(self.ask(TerminalApprover(), EOFError)[0].allow)

    def test_all_covers_the_rest_of_the_run_only(self):
        approver = TerminalApprover()
        self.assertTrue(self.ask(approver, ["a"])[0].allow)
        self.assertTrue(self.ask(approver, [])[0].allow)
        self.assertFalse(self.ask(TerminalApprover(), ["n"])[0].allow)

    def test_agent_text_cannot_control_the_terminal(self):
        self.assertEqual(plain("ok\tå\n\x1b[2J\r\u202e"), "ok\tå\n\ufffd[2J\ufffd\ufffd")
        self.assertIn("everywhere", proposed("Edit", {"old_string": "a", "new_string": "b", "replace_all": True}))


if __name__ == "__main__":
    unittest.main()
