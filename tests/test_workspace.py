import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ezhx import workspace
from ezhx.core import runner
from ezhx.core.model import Event, HarnessError, RunSpec
from ezhx.core.safety import private_path, redact, secrets_in
from ezhx.core.store import Store
from ezhx.workspace import LINK_FROM_LINUX, Workspaces, raw

from .fake import DONE, FakeApprover, FakeSession

KEY = "sk-" + "test0123456789abcdef"  # made up


def sh(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.repo = self.top / "my project"
        self.repo.mkdir()
        sh(self.repo, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("core.autocrlf", "true")):
            sh(self.repo, "config", key, value)
        (self.repo / "app.py").write_text("one\ntwo\nthree\n")
        (self.repo / "old.txt").write_text("old\n")
        (self.repo / ".gitignore").write_text("build/\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "Start")
        self.store = Store(self.top / "home")
        self.work = Workspaces(self.store)
        self.before = self.state()
        self.record = self.work.create(self.repo)
        self.id, self.tree = self.record["id"], Path(self.record["tree"])

    def state(self):
        return [sh(self.repo, *args) for args in (("for-each-ref",), ("status", "--porcelain"), ("rev-parse", "HEAD"),
                                                  ("worktree", "list"), ("symbolic-ref", "HEAD"))]

    def booby_trap(self, folder):
        """A Git folder that leaves a mark if Git ever uses its settings."""
        mark = self.top / "ran"
        sh(folder.parent, "init", "-q", str(folder))
        sh(folder, "config", "core.fsmonitor", f"touch '{mark.as_posix()}'; false")
        sh(folder, "status")  # plain Git falls for it, so the tests below mean something
        self.assertTrue(mark.exists())
        mark.unlink()
        return mark

    # Accept and reject --------------------------------------------------------
    def test_an_old_git_is_named_before_anything_starts(self):
        for said, fine in (("git version 2.39.5", False), ("git version 2.41.0.windows.1", True), ("git version 3.0", True), ("strange", False)):
            with self.subTest(said), patch.object(workspace, "git", return_value=said):
                if fine:
                    workspace.check_git()
                else:
                    with self.assertRaisesRegex(HarnessError, "2.41 or later"):
                        workspace.check_git()

    def test_accept_makes_one_commit_on_a_new_branch(self):
        (self.tree / "app.py").write_text("one\nTWO\nthree\n")
        (self.tree / "nå é.txt").write_text("new\n", encoding="utf-8")
        (self.tree / "old.txt").unlink()
        found = self.work.review(self.id)
        self.assertEqual((sorted(found.files), found.problems), (["app.py", "nå é.txt", "old.txt"], []))
        self.assertIn("-two\n+TWO", found.diff)
        done = self.work.accept(self.id, found.snapshot, "Changed things", "feature/one")
        self.assertEqual(sh(self.repo, "log", "--format=%s %an", "feature/one"), "Changed things Test\nStart Test")
        self.assertEqual(sh(self.repo, "show", "feature/one:app.py"), "one\nTWO\nthree")
        self.assertTrue(done["cleaned"])
        self.assertFalse(self.tree.exists())
        sh(self.repo, "branch", "-D", "feature/one")
        self.assertEqual(self.state(), self.before)  # that branch was the only change

    def test_reject_leaves_the_project_as_it_was(self):
        (self.tree / "app.py").write_text("changed\n")
        (self.tree / "app.py").chmod(0o444)
        self.work.review(self.id)
        self.assertTrue(self.work.reject(self.id)["cleaned"])
        self.assertEqual(self.state(), self.before)
        self.assertFalse(self.tree.exists())
        with self.assertRaisesRegex(HarnessError, "already rejected"):
            self.work.review(self.id)

    def test_only_the_reviewed_files_can_be_accepted(self):
        (self.tree / "app.py").write_text("reviewed\n")
        found = self.work.review(self.id)
        self.assertEqual(self.work.review(self.id).snapshot, found.snapshot)
        (self.tree / "app.py").write_text("sneaky\n")
        with self.assertRaisesRegex(HarnessError, "changed since"):
            self.work.accept(self.id, found.snapshot, "x")

    def test_accept_refuses_an_existing_branch_or_nothing_to_do(self):
        with self.assertRaisesRegex(HarnessError, "no changes"):
            self.work.accept(self.id, self.work.review(self.id).snapshot, "x")
        (self.tree / "app.py").write_text("changed\n")
        found = self.work.review(self.id)
        for branch in ("main", "../bad", "-x"):
            with self.assertRaises(HarnessError):
                self.work.accept(self.id, found.snapshot, "x", branch)
        self.assertEqual(sh(self.repo, "rev-parse", "main"), self.record["base"])
        self.assertEqual(self.work.get(self.id)["state"], "open")

    def test_uncommitted_and_ignored_files_are_reported(self):
        (self.repo / "draft.txt").write_text("mine\n")
        self.assertEqual(self.work.create(self.repo)["left_out"], 1)
        (self.tree / "build").mkdir()
        (self.tree / "build" / "out.bin").write_text("x")
        found = self.work.review(self.id)
        self.assertEqual((found.files, found.ignored), ([], ["build/"]))

    def test_nothing_happens_while_an_agent_is_working(self):
        def show(event):
            if event.kind == "text":
                for step in (self.work.review, self.work.reject):
                    with self.assertRaisesRegex(HarnessError, "still working"):
                        step(self.id)
        spec = RunSpec("fake", "x", self.tree, "write")
        run_id = runner.run(self.store, spec, lambda _: FakeSession(Event("text"), DONE), FakeApprover(), show)
        self.assertEqual(self.store.run(run_id)["status"], "done")
        self.work.reject(self.id)

    def test_a_folder_still_in_use_is_removed_later(self):
        with patch("ezhx.workspace.shutil.rmtree", side_effect=PermissionError):
            self.assertFalse(self.work.reject(self.id)["cleaned"])
        self.assertEqual([r["cleaned"] for r in self.work.tidy()], [True])
        self.assertEqual(self.state(), self.before)

    @unittest.skipUnless(os.name == "nt", "only Windows has these limits")
    def test_files_windows_cannot_keep_are_named(self):
        for name in ("aux.txt", "dot.", "a\uf03ab.txt"):
            Path(raw(self.tree / name)).write_text("x", encoding="utf-8")
        with self.assertRaises(HarnessError) as caught:
            self.work.review(self.id)
        for name in ("aux.txt", "dot.", "a\uf03ab.txt"):
            self.assertIn(f"{name} has a name Windows can't use", str(caught.exception))
        self.assertTrue(self.work.reject(self.id)["cleaned"])
        self.assertFalse(self.tree.exists())

    @unittest.skipUnless(os.name == "nt", "only Windows has these limits")
    def test_a_linux_link_is_named_unless_git_ignores_it(self):
        (self.tree / "build").mkdir()
        (self.tree / "build" / "link").write_text("x")
        with patch("ezhx.workspace.os.lstat", return_value=SimpleNamespace(st_reparse_tag=LINK_FROM_LINUX)):
            self.assertEqual(self.work.review(self.id).ignored, ["build/"])
            (self.tree / "link").write_text("x")
            with self.assertRaisesRegex(HarnessError, "link is a link made in Linux"):
                self.work.review(self.id)

    # Tricks a hostile agent could try -----------------------------------------
    def test_a_swapped_git_file_is_ignored(self):
        mark = self.booby_trap(self.top / "evil")
        (self.tree / ".git").unlink()
        (self.tree / ".git").write_text(f"gitdir: {(self.top / 'evil' / '.git').as_posix()}\n")
        (self.tree / "app.py").write_text("changed\n")
        found = self.work.review(self.id)
        self.assertEqual(found.files, ["app.py"])
        self.assertTrue(self.work.accept(self.id, found.snapshot, "x")["cleaned"])
        self.assertFalse(mark.exists())

    def test_a_nested_git_project_is_refused(self):
        mark = self.booby_trap(self.tree / "lib")
        with self.assertRaisesRegex(HarnessError, "another Git project inside: lib"):
            self.work.review(self.id)
        self.assertFalse(mark.exists())
        self.assertTrue(self.work.reject(self.id)["cleaned"])
        self.assertFalse(mark.exists())

    def test_hooks_never_run(self):
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        for name in ("post-checkout", "reference-transaction", "pre-commit"):
            (hooks / name).write_text(f"#!/bin/sh\ntouch '{(self.top / 'ran').as_posix()}'\n")
            (hooks / name).chmod(0o755)
        record = self.work.create(self.repo)
        (Path(record["tree"]) / "app.py").write_text("changed\n")
        self.work.accept(record["id"], self.work.review(record["id"]).snapshot, "x")
        self.assertFalse((self.top / "ran").exists())

    def test_changes_cannot_be_hidden_as_binary(self):
        (self.tree / ".gitattributes").write_text("* -diff\n")
        (self.tree / "app.py").write_text("one\nbad\nthree\n")
        self.assertIn("+bad", self.work.review(self.id).diff)

    def test_a_secret_or_private_file_blocks_accept(self):
        (self.tree / "app.py").write_text(f"one\ntwo\nthree\n++ b/fake\n{KEY}\n")
        (self.tree / "data.bin").write_bytes(b"\0\1" + KEY.encode())
        (self.tree / ".env").write_text("x")
        found = self.work.review(self.id)
        self.assertEqual(sorted(found.problems), [".env is a private file", "app.py:5 looks like it holds an API key",
                                                  "data.bin:1 looks like it holds an API key"])
        with self.assertRaises(HarnessError) as caught:
            self.work.accept(self.id, found.snapshot, "x")
        self.assertNotIn(KEY, str(caught.exception))
        self.assertEqual(self.work.get(self.id)["state"], "open")

    def test_non_markdown_handoff_blocks_accept(self):
        (self.tree / "HANDOFF.txt").write_text("private notes")
        review = self.work.review(self.id)
        self.assertIn("HANDOFF.txt is a private file", review.problems)
        with self.assertRaises(HarnessError):
            self.work.accept(self.id, review.snapshot, "x")
        self.assertEqual(self.work.get(self.id)["state"], "open")

    def test_a_workspace_id_cannot_leave_the_folder(self):
        for bad in ("..", "", "../../x"):
            with self.assertRaises(HarnessError):
                self.work.reject(bad)

    @unittest.skipIf(os.name == "nt", "symlink creation may require elevated privileges on Windows")
    def test_type_change_diff_does_not_crash_secret_scan(self):
        (self.tree / "app.py").unlink()
        (self.tree / "app.py").symlink_to("other.py")
        (self.tree / "other.py").write_text(f"{KEY}\n")
        found = self.work.review(self.id)
        self.assertEqual(found.problems, ["other.py:1 looks like it holds an API key"])


class SafetyTests(unittest.TestCase):
    def test_secrets_are_found_and_ordinary_code_is_not(self):
        for bad in (KEY, "ghp_" + "a1" * 10, 'password = "hunter2hunter2"', "API_KEY=abcd1234abcd1234abcd1234",
                    "-----BEGIN RSA PRIVATE KEY-----", "Authorization: Bearer " + "a1b2" * 8):
            self.assertTrue(secrets_in(bad), bad)
        for fine in ("token = get_token()", "risk-assessment-framework", "password: str", "Bearer authentication works", "max_tokens: 4096",
                     "secret = os.environ['SECRET']"):
            self.assertEqual(secrets_in(fine), [], fine)

    def test_private_files(self):
        self.assertTrue(all(map(private_path, (".env", "a/.env.local", "docs/CLAUDE.md", "agents/x.py", "key.PEM"))))
        self.assertFalse(any(map(private_path, ("", ".", ".env.example", "src/agent.py", "README.md"))))

    def test_handoff_paths_are_private_in_review_and_workforce_push(self):
        from ezhx.workforce.push import private_path as push_private

        for check in (private_path, push_private):
            for path in ("HANDOFF", "HANDOFF.txt", "docs/Handoff-1.md", "a/b/haNdOfF_notes.json", "a/HANDOFFS/b/note.txt"):
                with self.subTest(scanner=check.__module__, path=path):
                    self.assertTrue(check(path))
            self.assertFalse(check("docs/team-handoff.md"))
            self.assertFalse(check("docs/handbook.md"))

    def test_saved_logs_and_prompts_are_screened(self):
        with tempfile.TemporaryDirectory() as home:
            store = Store(home)
            with store.running(RunSpec("fake", f"use {KEY}", Path("."))) as run_id:
                store.log(run_id, Event("tool_started", {"input": {"lines": [f"a {KEY} b"], "count": 2}}))
                store.finish(run_id, "done")
            self.assertEqual(store.run(run_id)["prompt"], "use [removed]")
            self.assertEqual(store.events(run_id)[0]["data"], {"input": {"lines": ["a [removed] b"], "count": 2}})
        self.assertIsNone(redact(None))


if __name__ == "__main__":
    unittest.main()
