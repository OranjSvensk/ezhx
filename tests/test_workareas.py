"""Tests for hub work areas, Git repo discovery, and safe non-Git work area runs."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ezhx import files, github
from ezhx.core.model import HarnessError
from ezhx.core.store import Store
from ezhx.link import Link
from ezhx.providers.here import HereCodex
from ezhx.workspace import Workspaces, discover_git_repos, git, validate_workarea


def init_repo(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-q", str(path))
    git("-C", str(path), "config", "user.name", "Tester")
    git("-C", str(path), "config", "user.email", "tester@example.com")
    (path / "README.md").write_text("hello\n", encoding="utf-8")
    git("-C", str(path), "add", "-A")
    git("-C", str(path), "commit", "-q", "-m", "Initial")
    return path


class FakeApp:
    """Drive Link directly in memory."""

    def __init__(self, store: Store):
        self.store = store
        self.out = io.StringIO()
        self.link = Link(store, io.StringIO(), self.out)

    def call(self, method, **params):
        return getattr(self.link, f"do_{method}")(**params)


class WorkareaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name).resolve()
        self.store = Store(self.root / "ezhx-home")
        self.work = Workspaces(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_validate_workarea_refuses_drive_root_and_home(self):
        home = Path.home().resolve()
        with self.assertRaises(HarnessError):
            validate_workarea(home)
        drive = Path(home.anchor)
        with self.assertRaises(HarnessError):
            validate_workarea(drive)

    def test_discover_git_repos_respects_depth_and_skips(self):
        hub = self.root / "hub"
        hub.mkdir()
        top_repo = init_repo(hub / "alpha")
        nested_repo = init_repo(hub / "repos" / "beta")
        # Repo inside another repo should not be discovered separately
        init_repo(top_repo / "subrepo")
        # Too deep (depth 3)
        init_repo(hub / "a" / "b" / "too-deep")
        # Skipped folders
        init_repo(hub / "node_modules" / "ignored-mod")
        init_repo(hub / "credentials" / "secret-repo")

        found = discover_git_repos(hub)
        self.assertEqual(sorted(found), sorted([str(top_repo.resolve()), str(nested_repo.resolve())]))

    def test_non_git_lifecycle_exclusions_review_and_accept(self):
        area = self.root / "notes-hub"
        area.mkdir()
        (area / "AGENTS.md").write_text("# Local hub rules\n", encoding="utf-8", newline="\n")
        (area / "todo.txt").write_text("first\nsecond\n", encoding="utf-8", newline="\n")
        (area / "crlf.txt").write_bytes(b"line1\r\nline2\r\n")
        (area / "old.txt").write_text("remove me\n", encoding="utf-8", newline="\n")
        (area / ".env").write_text("SECRET=1234567890\n", encoding="utf-8", newline="\n")
        (area / ".env.example").write_text("EXAMPLE=value\n", encoding="utf-8", newline="\n")
        (area / "key.pem").write_text("dummy\n", encoding="utf-8", newline="\n")
        (area / "workforce.json").write_text("{}\n", encoding="utf-8", newline="\n")
        (area / "credentials").mkdir()
        (area / "credentials" / "token.txt").write_text("nope\n", encoding="utf-8", newline="\n")
        init_repo(area / "nested-repo")

        # files.listed / read_commit work on non-Git folder and block secrets
        listed = files.listed(area, None)
        self.assertIn("AGENTS.md", listed)
        self.assertIn("todo.txt", listed)
        self.assertIn(".env.example", listed)
        self.assertNotIn(".env", listed)
        self.assertNotIn("key.pem", listed)
        self.assertNotIn("credentials/token.txt", listed)
        self.assertNotIn("nested-repo/README.md", listed)
        self.assertEqual(files.read_commit(area, None, "todo.txt")["text"], "first\nsecond\n")
        with self.assertRaises(HarnessError):
            files.read_commit(area, None, ".env")

        # Create non-Git copy
        record = self.work.create(area, here=True)
        self.assertEqual(record["kind"], "workarea")
        copy = Path(record["tree"])
        git_dir = Path(record["git_dir"])
        self.assertTrue(copy.is_dir())
        self.assertTrue(git_dir.is_dir())
        self.assertFalse((copy / ".git").exists())
        self.assertTrue((copy / "AGENTS.md").is_file())
        self.assertTrue((copy / ".env.example").is_file())
        self.assertFalse((copy / ".env").exists())
        self.assertFalse((copy / "key.pem").exists())
        self.assertFalse((copy / "workforce.json").exists())
        self.assertFalse((copy / "credentials").exists())
        self.assertFalse((copy / "nested-repo").exists())
        self.assertIn("credentials", record["excluded"]["skipped_dirs"])
        self.assertIn("nested-repo", record["excluded"]["nested_repos"])
        self.assertIn(".env", record["excluded"]["skipped_files"])

        # HereCodex._untrusted works cleanly on a non-Git work area copy
        untrusted = HereCodex._untrusted(copy)
        self.assertIn('trust_level="untrusted"', untrusted)

        # Adding a .env file is blocked by review, while editing AGENTS.md is allowed
        (copy / ".env").write_text("TOKEN=abcdef1234567890\n", encoding="utf-8")
        bad = self.work.review(record["id"])
        self.assertTrue(any(".env" in p for p in bad.problems))
        (copy / ".env").unlink()

        (copy / "AGENTS.md").write_text("# Updated rules\n", encoding="utf-8", newline="\n")
        (copy / "todo.txt").write_text("first\nupdated\n", encoding="utf-8", newline="\n")
        (copy / "crlf.txt").write_bytes(b"line1\r\nline2-updated\r\n")
        (copy / "new.txt").write_text("brand new\n", encoding="utf-8", newline="\n")
        (copy / "old.txt").unlink()
        reviewed = self.work.review(record["id"])
        self.assertEqual(reviewed.problems, [])
        self.assertEqual(sorted(reviewed.files), ["AGENTS.md", "crlf.txt", "new.txt", "old.txt", "todo.txt"])

        # GitHub PR preview is refused for non-Git work areas
        with self.assertRaises(HarnessError):
            github.preview(self.work, record["id"])

        # External conflict stops accept without touching any files
        (area / "todo.txt").write_text("external edit\n", encoding="utf-8", newline="\n")
        with self.assertRaises(HarnessError):
            self.work.accept(record["id"], reviewed.snapshot, "")
        self.assertFalse((area / "new.txt").exists())
        self.assertTrue((area / "old.txt").exists())
        (area / "todo.txt").write_text("first\nsecond\n", encoding="utf-8", newline="\n")

        # External file appearing where 'A' wants to write also stops accept
        (area / "new.txt").write_text("already here\n", encoding="utf-8", newline="\n")
        with self.assertRaises(HarnessError):
            self.work.accept(record["id"], reviewed.snapshot, "")
        (area / "new.txt").unlink()

        # Now accept applies cleanly and cleans up copy + shadow git dir
        done = self.work.accept(record["id"], reviewed.snapshot, "")
        self.assertEqual(done["state"], "accepted")
        self.assertEqual(done["applied"], 5)
        self.assertIsNone(done["branch"])
        self.assertIsNone(done["commit"])
        self.assertTrue(done["cleaned"])
        self.assertFalse(copy.exists())
        self.assertFalse(git_dir.exists())
        self.assertEqual((area / "AGENTS.md").read_text(encoding="utf-8"), "# Updated rules\n")
        self.assertEqual((area / "todo.txt").read_text(encoding="utf-8"), "first\nupdated\n")
        self.assertEqual((area / "crlf.txt").read_bytes(), b"line1\r\nline2-updated\r\n")
        self.assertEqual((area / "new.txt").read_text(encoding="utf-8"), "brand new\n")
        self.assertFalse((area / "old.txt").exists())

        # carry_on creates a fresh copy + shadow git dir; reject cleans both
        reopened = self.work.carry_on(record["id"])
        self.assertEqual(reopened["state"], "open")
        self.assertTrue(Path(reopened["tree"]).is_dir())
        self.assertTrue(Path(reopened["git_dir"]).is_dir())
        rejected = self.work.reject(record["id"])
        self.assertTrue(rejected["cleaned"])
        self.assertFalse(Path(reopened["tree"]).exists())
        self.assertFalse(Path(reopened["git_dir"]).exists())
        self.assertTrue(self.work.forget(record["id"]))

    def test_link_workarea_rpcs(self):
        hub = self.root / "my-hub"
        repo = init_repo(hub / "repos" / "proj")
        plain = self.root / "plain-area"
        plain.mkdir()
        (plain / "note.md").write_text("hi\n", encoding="utf-8", newline="\n")

        app = FakeApp(self.store)
        app.call("add_workarea", path=str(hub))
        app.call("add_workarea", path=str(plain))
        state = app.call("state")
        self.assertEqual(len(state["workareas"]), 2)
        self.assertIn(str(repo.resolve()), state["projects"])
        self.assertNotIn(str(plain.resolve()), state["projects"])
        kinds = {t["path"]: t["kind"] for t in state["targets"]}
        self.assertEqual(kinds[str(repo.resolve())], "project")
        self.assertEqual(kinds[str(plain.resolve())], "workarea")

        # Non-Git work area files/read RPCs work
        self.assertEqual(app.call("files", project=str(plain.resolve())), ["note.md"])
        self.assertEqual(app.call("read", path="note.md", project=str(plain.resolve()))["text"], "hi\n")

        # Lounge requires a Git project
        with self.assertRaises(HarnessError):
            app.call("lounge_look", project=str(plain.resolve()))

        # Accept via Link works with empty message and refuses workforce
        rec = self.work.create(plain, here=True)
        (Path(rec["tree"]) / "note.md").write_text("updated\n", encoding="utf-8", newline="\n")
        rev = app.call("review", workspace=rec["id"])
        with self.assertRaises(HarnessError):
            app.call("accept", workspace=rec["id"], snapshot=rev["snapshot"], message="", workforce=True)
        res = app.call("accept", workspace=rec["id"], snapshot=rev["snapshot"], message="")
        self.assertEqual(res["kind"], "workarea")
        self.assertEqual(res["applied"], 1)
        self.assertEqual((plain / "note.md").read_text(encoding="utf-8"), "updated\n")

        # github_look refuses non-Git work area
        with self.assertRaises(HarnessError):
            app.call("github_look", workspace=rec["id"])

        # Removing work area never touches files on disk
        app.call("remove_workarea", path=str(plain.resolve()))
        self.assertTrue((plain / "note.md").is_file())


if __name__ == "__main__":
    unittest.main()
