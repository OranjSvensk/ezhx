import inspect
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ezhx import github
from ezhx.core.model import HarnessError
from ezhx.core.store import Store
from ezhx.link import Link
from ezhx.workspace import Workspaces

FAKE = Path(__file__).with_name("fake_gh.py")
KEY = "sk-" + "test0123456789abcdef"  # made up


class GitHubTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.repo, self.hub, self.notes = self.top / "my project", self.top / "hub.git", self.top / "gh.json"
        self.repo.mkdir()
        self.sh("init", "-q", "-b", "main")
        self.sh("config", "user.name", "Me")
        self.sh("config", "user.email", "1+me@users.noreply.github.com")
        (self.repo / "app.py").write_text("one\n")
        self.commit("Start")
        subprocess.run(["git", "clone", "-q", "--bare", str(self.repo), str(self.hub)], check=True, capture_output=True)
        self.sh("remote", "add", "origin", "https://github.com/me/thing.git")
        self.notes.write_text(json.dumps({"asked": [], "login": "Me", "private": True, "push": True, "main": self.sh("rev-parse", "HEAD")}))
        for each in (patch.object(github, "program", lambda: [sys.executable, str(FAKE), str(self.notes)]), patch.object(github, "PROTOCOL", "file"),
                     patch.object(github, "address", lambda repository: self.hub.as_uri())):
            each.start()
            self.addCleanup(each.stop)
        self.work = Workspaces(Store(self.top / "home"))

    def sh(self, *args, where=None):
        return subprocess.run(["git", "-C", str(where or self.repo), *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    def commit(self, message):
        self.sh("add", "-A")
        self.sh("commit", "-q", "-m", message)

    def known(self, **change):
        found = {**json.loads(self.notes.read_text()), **change}
        self.notes.write_text(json.dumps(found))
        return found

    def keep(self, message="Added hello\n\nIt says hi.", branch=None, **files):
        record = self.work.create(self.repo)
        for name, text in (files or {"hello.py": "hi\n"}).items():
            path = Path(record["tree"]) / name.replace("__", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return self.work.accept(record["id"], self.work.review(record["id"]).snapshot, message, branch)

    def on_hub(self):
        return dict(line.split()[::-1] for line in self.sh("for-each-ref", "--format=%(objectname) %(refname)", where=self.hub).splitlines())

    # The usual way --------------------------------------------------------------------
    def test_a_kept_change_becomes_a_draft_pull_request(self):
        record, main = self.keep(), self.on_hub()["refs/heads/main"]
        seen = github.preview(self.work, record["id"])
        self.assertEqual((seen["repository"], seen["account"], seen["title"], seen["body"], seen["files"], seen["problems"], seen["warnings"]),
                         ("Me/Thing", "Me", "Added hello", "It says hi.", ["hello.py"], [], []))
        self.assertEqual(list(self.on_hub()), ["refs/heads/main"])  # looking sends nothing
        done = github.send(self.work, record["id"], seen, "Add hello", "Says hi")
        self.assertEqual(done, {"url": "https://github.com/Me/Thing/pull/7", "new": True})
        self.assertEqual(self.on_hub(), {"refs/heads/main": main, f"refs/heads/{record['branch']}": record["commit"]})
        self.assertEqual(self.known()["asked"][-1][1], {"title": "Add hello", "body": "Says hi", "head": record["branch"], "base": "main", "draft": True})
        self.assertEqual(self.work.get(record["id"])["pull"], done["url"])

    def test_newer_commits_join_the_same_pull_request(self):
        record = self.keep()
        github.send(self.work, record["id"], github.preview(self.work, record["id"]), "One")
        self.sh("switch", "-q", record["branch"])
        (self.repo / "more.py").write_text("more\n")
        self.commit("More")
        done = github.send(self.work, record["id"], github.preview(self.work, record["id"]), "Two")
        self.assertFalse(done["new"])
        self.assertEqual(self.on_hub()[f"refs/heads/{record['branch']}"], self.sh("rev-parse", "HEAD"))

    # What it won't do -------------------------------------------------------------------
    def test_only_what_was_seen_is_sent(self):
        record = self.keep()
        seen = github.preview(self.work, record["id"])
        for change in ({"private": False}, {"login": "Someone"}):
            before = self.known()
            self.known(**change)
            with self.subTest(change), self.assertRaisesRegex(HarnessError, "changed since"):
                github.send(self.work, record["id"], seen, "x")
            self.notes.write_text(json.dumps(before))
        self.sh("switch", "-q", record["branch"])
        (self.repo / "late.py").write_text("late\n")
        self.commit("Slipped in")
        for given in (seen, {}, None):
            with self.assertRaisesRegex(HarnessError, "changed since"):
                github.send(self.work, record["id"], given, "x")
        self.assertEqual(list(self.on_hub()), ["refs/heads/main"])

    def test_a_secret_that_was_deleted_again_still_counts(self):
        (self.repo / "old.txt").write_text(f"{KEY}\n")
        self.commit("Added a key")
        (self.repo / "old.txt").unlink()
        self.commit("Removed it")
        seen = github.preview(self.work, self.keep()["id"])
        self.assertEqual(len(seen["commits"]), 3)
        self.assertTrue(any("old.txt:1 looks like it holds an API key" in each for each in seen["problems"]))
        self.assertNotIn(KEY, json.dumps(seen))
        self.assertTrue(any("3 commits" in each for each in seen["warnings"]))
        with self.assertRaisesRegex(HarnessError, "need fixing"):
            github.send(self.work, self.work.all()[0]["id"], seen, "x")
        self.assertEqual(list(self.on_hub()), ["refs/heads/main"])

    def test_private_files_and_secrets_in_words(self):
        (self.repo / "AGENTS.md").write_text("private\n")
        self.commit(f"Used {KEY}")
        record = self.keep()
        found = " ".join(github.preview(self.work, record["id"])["problems"])
        self.assertIn("AGENTS.md is a private file", found)
        self.assertIn("commit message", found)
        for title, body in ((KEY, ""), ("x", KEY), ("", "x"), ("two\nlines", "")):
            with self.subTest(title), self.assertRaises(HarnessError):
                github.send(self.work, record["id"], {}, title, body)

    def test_warnings_worth_reading(self):
        self.known(private=False)
        self.sh("config", "user.email", "me@example.com")
        warnings = " ".join(github.preview(self.work, self.keep(**{".github__workflows__go.yml": "on: push\n"})["id"])["warnings"])
        for words in ("public", ".github/workflows/go.yml", "me@example.com"):
            self.assertIn(words, warnings)

    def test_never_the_main_branch_and_never_by_force(self):
        self.sh("switch", "-q", "--detach")
        self.sh("branch", "-q", "-D", "main")
        for name in ("main", "MASTER"):
            record = self.keep(branch=name)
            with self.subTest(name), self.assertRaisesRegex(HarnessError, "never the main"):
                github.preview(self.work, record["id"])
        record = self.keep(branch="feature")
        other = self.sh("commit-tree", "HEAD^{tree}", "-m", "Someone else's")
        self.sh("push", "-q", str(self.hub), f"{other}:refs/heads/feature")
        with self.assertRaisesRegex(HarnessError, "didn't take it"):
            github.send(self.work, record["id"], github.preview(self.work, record["id"]), "x")
        self.assertEqual(self.on_hub()["refs/heads/feature"], other)
        code = inspect.getsource(github)
        for word in ("--force", "/merge", '"+', "auto_merge", "DELETE"):
            self.assertNotIn(word, code)

    def test_the_projects_own_settings_and_hooks_are_ignored(self):
        record, trap = self.keep(), self.top / "trap.txt"
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        for name in ("pre-push", "reference-transaction"):
            (hooks / name).write_text(f"#!/bin/sh\necho caught >> '{trap.as_posix()}'\n")
            (hooks / name).chmod(0o755)
        self.sh("config", "credential.helper", f"!echo caught >> '{trap.as_posix()}'")
        self.sh("config", f"url.{(self.top / 'elsewhere').as_uri()}.insteadOf", self.hub.as_uri())
        trap.unlink(missing_ok=True)
        github.send(self.work, record["id"], github.preview(self.work, record["id"]), "x")
        self.assertIn(f"refs/heads/{record['branch']}", self.on_hub())
        self.assertFalse(trap.exists())

    def test_problems_are_said_plainly(self):
        record = self.keep()
        for change, words in (({"push": False}, "can't push"), ({"main": "1" * 40}, "git fetch")):
            before = self.known()
            self.known(**change)
            with self.subTest(change), self.assertRaisesRegex(HarnessError, words):
                github.preview(self.work, record["id"])
            self.notes.write_text(json.dumps(before))
        self.known(refuse="Draft pull requests are not supported in this repository.")
        with self.assertRaisesRegex(HarnessError, "branch is on GitHub, but.*not supported"):
            github.send(self.work, record["id"], github.preview(self.work, record["id"]), "x")
        for url in ("https://gitlab.com/me/thing.git", "https://github.com.evil.example/me/thing", "https://evil.example/github.com/me/thing", "../thing"):
            self.sh("remote", "set-url", "origin", url)
            with self.subTest(url), self.assertRaisesRegex(HarnessError, "isn't connected"):
                github.preview(self.work, record["id"])
        for url in ("git@github.com:me/thing.git", "ssh://git@github.com/me/thing", "https://github.com/me/thing"):
            self.assertEqual(github.REPOSITORY.fullmatch(url)[1], "me/thing")
        with self.assertRaisesRegex(HarnessError, "Keep the changes"):
            github.preview(self.work, self.work.create(self.repo)["id"])

    def test_a_pause_stops_it(self):
        record = self.keep()
        seen = github.preview(self.work, record["id"])
        self.work.store.pause()
        with self.assertRaisesRegex(HarnessError, "paused"):
            github.send(self.work, record["id"], seen, "x")

    def test_the_app_can_look_and_send(self):
        link = Link(self.work.store, None, None)
        record = self.keep()
        seen = json.loads(json.dumps(link.do_github_look(record["id"])))  # as it comes back from the page
        self.assertEqual(link.do_github_send(record["id"], seen, "x")["url"], "https://github.com/Me/Thing/pull/7")
        with self.assertRaises(HarnessError):
            link.do_github_send(record["id"], "yes", "x")


if __name__ == "__main__":
    unittest.main()
