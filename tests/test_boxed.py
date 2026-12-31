import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ezhx import cli
from ezhx.core.model import HarnessError
from ezhx.core.store import Store
from ezhx.runtime import ezbx

from .test_claude import gone

FAKE = Path(__file__).with_name("fake_ezbx.py")


class BoxedTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.home, self.repo = self.top / "home", self.top / "project"
        self.repo.mkdir()
        for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Test"), ("config", "user.email", "test@example.com"),
                     ("commit", "-q", "--allow-empty", "-m", "Start")):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def harness(self, *args, mode="edit", reply="y"):
        out = io.StringIO()
        fake = [sys.executable, str(FAKE), str(self.top / "ezbx.json"), mode]
        with (patch.dict(os.environ, EZHX_HOME=str(self.home), GITHUB_TOKEN="fake"), patch.object(ezbx, "program", lambda: fake),
              patch.object(cli, "program", lambda: fake), patch("builtins.input", side_effect=[reply]),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(out)):
            code = cli.main([str(a) for a in args])
        return code, out.getvalue()

    def go(self, *extra, kind="claude", **settings):
        return self.harness("run", kind, "Add hello", "--write", "--repo", self.repo, *extra, **settings)

    def noted(self, name="ezbx"):
        path = self.top / f"{name}.json"
        for _ in range(20):
            if not path.exists():
                return {}
            try:
                return json.loads(path.read_text())
            except (ValueError, PermissionError):
                time.sleep(0.02)
        return json.loads(path.read_text())

    def calls(self, name):
        return [call for call in self.noted()["calls"] if call[0] == name]

    def open_copies(self):
        return [r for r in (json.loads(p.read_text()) for p in (self.home / "workspaces").glob("*.json")) if r["state"] == "open"]


class BoxedRunTests(BoxedTest):
    def test_from_prompt_to_commit_in_a_box(self):
        self.assertEqual(self.harness("box", "claude")[0], 0)
        code, out = self.go()
        self.assertEqual(code, 0, out)
        for part in ("Running in the claude box", "\nWrite hello.py\n", "+def hello():"):
            self.assertIn(part, out)
        self.assertEqual(self.noted()["state"], "stopped")
        sent = self.noted("claude")
        self.assertIn("Bash", sent["args"][sent["args"].index("--tools") + 1])
        self.assertNotIn("GITHUB_TOKEN", sent["env"])
        code, out = self.harness("accept", "-m", "Added hello", "--branch", "hello")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.open_copies(), [])
        self.assertEqual(list((self.home / "boxes" / "claude").iterdir()), [])

    def test_a_box_sees_only_its_own_copies(self):
        self.harness("box", "claude")
        self.go()
        seen = Path(self.calls("create")[0][self.calls("create")[0].index("--workspace") + 1])
        record = self.open_copies()[0]
        self.assertEqual(Path(record["tree"]).parent, seen)
        for private in (self.home / "workspaces", self.home / "runs", self.home / "ezhx.sqlite3", self.home / "ezbx", Path(record["git_dir"])):
            self.assertTrue(private.exists(), private)
            self.assertFalse(private.is_relative_to(seen), private)

    def test_the_two_boxes_are_set_up_differently(self):
        self.harness("box", "claude")
        self.harness("box", "local", "--url", "http://127.0.0.1:8080")
        plan, local = (" ".join(call) for call in self.calls("create"))
        self.assertIn("--network allow --account claude", plan)
        self.assertIn("--network off --url http://127.0.0.1:8080", local)
        self.assertNotIn("--account", local)
        self.assertIn("--url", self.harness("box", "local")[1])

    def test_box_accepts_per_agent_readonly_and_allow_settings(self):
        docs = self.top / "docs"
        docs.mkdir()
        note = self.top / "note.md"
        note.write_text("hi\n")
        code, out = self.harness("box", "claude", "--allow", "Registry.NPMJS.org", "--readonly", docs, "--readonly", note)
        self.assertEqual(code, 0, out)
        created = self.calls("create")[0]
        self.assertIn("registry.npmjs.org", created)
        self.assertEqual(created.count("--readonly"), 2)
        self.assertIn(str(docs.resolve()), created)
        self.assertIn(str(note.resolve()), created)

        # Single files require readonly-files from ezbx.
        code, out = self.harness("box", "codex", "--readonly", note, mode="no-ro-files")
        self.assertEqual(code, 1)
        self.assertIn("readonly-files", out)

        # Overlapping ezhx's own folder is refused before calling ezbx.
        code, out = self.harness("box", "agy", "--readonly", self.home)
        self.assertEqual(code, 1)
        self.assertIn("ezhx's own folder", out)

    def test_box_config_updates_settings_without_rebuild(self):
        self.assertEqual(self.harness("box", "claude")[0], 0)
        docs = self.top / "docs"
        docs.mkdir()
        code, out = self.harness("box-config", "claude", "--add-allow", "Example.COM", "--remove-allow", "old.example", "--readonly", docs, "--tools", "pack:coding")
        self.assertEqual(code, 0, out)
        update = self.calls("box")[-1]
        self.assertEqual(update[:4], ["box", "update", "--box", "harness-claude"])
        self.assertIn("--add-allow", update)
        self.assertIn("example.com", update)
        self.assertIn("--remove-allow", update)
        self.assertIn("old.example", update)
        self.assertIn("--readonly", update)
        self.assertIn(str(docs.resolve()), update)
        self.assertIn("--tools", update)
        self.assertIn("pack:coding", update)
        self.assertIn("rebuild", out)

        # --show reads blocked hosts when running.
        state_file = self.top / "ezbx.json"
        state_file.write_text(json.dumps({**self.noted(), "state": "running"}))
        code, out = self.harness("box-config", "claude", "--show")
        self.assertEqual(code, 0, out)
        self.assertIn("registry.npmjs.org", out)

    def test_box_config_refuses_conflicting_flags(self):
        self.harness("box", "claude")
        code, out = self.harness("box-config", "claude", "--clear-allow", "--add-allow", "example.com")
        self.assertEqual(code, 1)
        self.assertIn("--clear-allow", out)

    def test_box_rebuild_preserves_saved_settings(self):
        self.assertEqual(self.harness("box", "claude")[0], 0)
        docs = self.top / "docs"
        docs.mkdir()
        code, out = self.harness("box-config", "claude", "--add-allow", "registry.npmjs.org", "--readonly", docs, "--tools", "pack:coding")
        self.assertEqual(code, 0, out)
        code, out = self.harness("box", "claude")
        self.assertEqual(code, 0, out)
        created = self.calls("create")[-1]
        self.assertIn("registry.npmjs.org", created)
        self.assertIn(str(docs.resolve()), created)
        self.assertEqual(created[created.index("--tools") + 1], "pack:coding")

    def test_native_local_tools_stay_offline(self):
        self.harness("box", "local", "--url", "http://127.0.0.1:8080")
        code, out = self.go("--preset", "native", kind="local", mode="fine")
        self.assertEqual(code, 0, out)
        args = self.noted("claude")["args"]
        names = args[args.index("--tools") + 1].split(",")
        self.assertIn("NotebookEdit", names)
        self.assertNotIn("WebFetch", names)
        self.assertNotIn("WebSearch", names)

    def test_a_local_model_needs_no_plan(self):
        self.harness("box", "local", "--url", "http://127.0.0.1:8080")
        code, out = self.go("--model", "my-model", kind="local", mode="edit")
        self.assertEqual(code, 0, out)
        self.assertNotIn("extra charges", out)
        args = self.noted("claude")["args"]
        self.assertIn("--settings", args)
        self.assertEqual(args[-2:], ["--model", "my-model"])
        self.harness("reject")
        self.assertEqual(self.go(kind="local", mode="api-key")[0], 0)  # no sign-in is expected here

    def test_a_command_is_shown_and_can_be_refused(self):
        self.harness("box", "claude")
        _, out = self.go(mode="command", reply="n")
        self.assertIn("command: npm test", out)
        self.assertEqual(self.noted("claude")["answer"]["response"]["behavior"], "deny")

    def test_an_edit_to_another_copy_is_refused(self):
        self.harness("box", "claude")
        self.go(mode="outside")
        self.assertEqual(self.noted("claude")["answer"]["response"]["behavior"], "deny")


class BoxSafetyTests(BoxedTest):
    def test_it_never_falls_back_to_running_outside(self):
        self.harness("box", "claude")
        code, out = self.go(mode="no-start")
        self.assertEqual((code, "Docker isn't running" in out), (1, True))
        self.assertEqual(self.noted("claude"), {})
        self.assertEqual(self.open_copies(), [])

    def test_problems_before_a_run_starts(self):
        self.assertIn("ezhx box local", self.go(kind="local")[1])
        self.assertIn("account-login", self.harness("box", "claude", mode="old-ezbx")[1])
        self.assertEqual(self.harness("box", "claude", mode="no-build")[0], 1)
        self.assertFalse((self.home / "ezbx" / "claude" / "ezbx.toml").exists())

    def test_a_full_limit_or_a_failed_run_still_stops_the_box(self):
        self.harness("box", "claude")
        for mode, detail in (("full", "limit is used up"), ("overage", "paid extra usage"), ("api-key", "isn't signed in with a plan")):
            code, out = self.go(mode=mode)
            self.assertEqual((code, detail in out), (1, True), out)
            self.assertEqual(self.noted()["state"], "stopped")
        self.assertEqual(self.open_copies(), [])

    def test_waiting_changes_are_safe_from_the_next_agent(self):
        self.harness("box", "claude")
        self.go()
        first = self.open_copies()[0]
        self.assertEqual(self.go()[0], 0)
        waiting = next(each for each in self.open_copies() if each["id"] == first["id"])
        self.assertFalse(Path(waiting["aside"]).is_relative_to(self.home / "boxes"))
        self.assertFalse(Path(waiting["tree"]).exists())
        self.assertIn("different place", self.harness("run", "claude", "Again", "--write", "--no-box", "--in", first["id"][-8:])[1])

    def test_a_box_left_running_is_stopped_before_a_review(self):
        self.harness("box", "claude")
        self.go()
        path = self.top / "ezbx.json"
        path.write_text(json.dumps({**self.noted(), "state": "running"}))
        self.assertEqual(self.harness("diff")[0], 0)
        self.assertEqual(self.noted()["state"], "stopped")

    def test_pause_stops_a_box_left_running_and_a_live_one(self):
        self.harness("box", "claude")
        (self.top / "ezbx.json").write_text(json.dumps({**self.noted(), "state": "running"}))
        self.harness("pause")
        self.assertEqual(self.noted()["state"], "stopped")
        self.harness("resume")

        def pause():
            while "child" not in self.noted("claude"):
                time.sleep(0.1)
            Store(self.home).pause()
        helper = threading.Thread(target=pause)
        helper.start()
        _, out = self.go(mode="hang")
        helper.join()
        self.assertIn("Run stopped. Paused.", out)
        self.assertEqual(self.noted()["state"], "stopped")
        self.assertTrue(gone(self.noted("claude")["child"], self.top / "claude.json"))

    def test_one_run_at_a_time_in_a_box(self):
        self.harness("box", "claude")
        with Store(self.home).lock("box-claude") as held:
            self.assertTrue(held)
            self.assertIn("still working in that box", self.go()[1])

    def test_ezbx_must_be_a_real_path(self):
        with patch.dict(os.environ, EZHX_EZBX="ezbx"), self.assertRaises(HarnessError):
            ezbx.program()

    def test_the_harness_uses_its_own_ezbx_first(self):
        own = self.home / "bin" / ("ezbx.exe" if os.name == "nt" else "ezbx")
        own.parent.mkdir(parents=True)
        own.write_text("")
        with patch.dict(os.environ, EZHX_HOME=str(self.home)):
            os.environ.pop("EZHX_EZBX", None)
            self.assertEqual(ezbx.program(), [str(own)])


if __name__ == "__main__":
    unittest.main()
