import base64
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ezhx import files
from ezhx.core.model import HarnessError
from ezhx.core.store import Store
from ezhx.runtime import ezbx

from .test_boxed import FAKE, BoxedTest
from .test_link import App

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()


class InABox(BoxedTest):
    """Runs through the app's connection, with a pretend box and agent."""

    def setUp(self):
        super().setUp()
        self.mode = "edit"
        for each in (patch.object(ezbx, "program", lambda: [sys.executable, str(FAKE), str(self.top / "ezbx.json"), self.mode]),):
            each.start()
            self.addCleanup(each.stop)
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "note.md").write_text("hello\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "Docs"], check=True)

    def app(self, agent="claude"):
        self.harness("box", agent)
        app = App(Store(self.home))
        self.addCleanup(app.close)
        self.project = app.get("add_project", path=str(self.repo))[0]
        return app

    def run_once(self, app, agent="claude", mode="edit", **extra):
        self.mode = mode
        ticket = app.get("start", agent=agent, prompt="Add hello", project=self.project, write=True, **extra)["ticket"]
        asked = app.until("run", "approval_needed")
        app.get("answer", ticket=ticket, request=asked["data"]["id"], allow=True)
        return app.until("finished")

    def sent(self, name, method):
        return [each["params"] for each in self.noted(name)["got"] if each.get("method") == method]


class InABoxTests(InABox):
    # Boxes ------------------------------------------------------------------------------
    def test_a_box_is_set_up_and_checked_from_the_window(self):
        app = self.app()
        app.get("box_set_up", kind="codex")
        self.assertEqual(app.until("box"), {"event": "box", "kind": "codex", "text": "built <b>one</b>"})
        self.assertTrue(app.get("state")["boxes"]["codex"])
        self.assertEqual([each["name"] for each in app.get("box_check", kind="codex")], ["Memory"])
        self.assertEqual(self.noted("ezbx")["state"], "stopped")
        self.assertEqual([each["url"] for each in app.get("servers")], ["http://127.0.0.1:8080"])
        saved = self.home / "ezbx" / "local" / "ezbx.toml"
        saved.parent.mkdir(parents=True)
        saved.write_text('[engine]\nurl = "http://127.0.0.1:8084"\n')
        servers = app.get("servers")
        self.assertEqual([each["url"] for each in servers], ["http://127.0.0.1:8084", "http://127.0.0.1:8080"])
        self.assertEqual([each["configured"] for each in servers], [True, False])
        self.assertEqual(servers[0]["models"], [{"id": "demo-7b", "loaded": True}])
        self.mode = "no-model"
        self.assertEqual(app.get("servers"), [])
        for url in ("http://example.com:80", "http://127.0.0.1:80 --network on", "http://127.0.0.1:80\n"):
            self.assertIn("this computer", app.ask("box_set_up", kind="local", url=url)["error"])
        self.assertIn("error", app.ask("box_set_up", kind="../claude"))

    # Several chats ---------------------------------------------------------------------------
    def kept_here(self, app):
        return {each["id"]: each for each in app._link.engine.work.all()}

    def test_a_new_chat_can_start_while_another_waits(self):
        app = self.app()
        first = self.run_once(app)["workspace"]
        second = self.run_once(app)["workspace"]
        box = self.home / "boxes" / "claude"
        self.assertEqual([each.name for each in box.iterdir()], [second])  # the one that waits is out of the agent's reach
        for each in (first, second):
            self.assertEqual(app.get("review", workspace=each)["files"], ["hello.py"])
        self.assertIn("hello.py", app.get("files", workspace=first))
        self.assertIn("hi", app.get("read", path="hello.py", workspace=first)["text"])
        (Path(self.kept_here(app)[first]["aside"]) / "mine.log").write_text("x")
        # Going back to the first one swaps them, with everything that was in it.
        self.run_once(app, into=first)
        self.assertEqual([each.name for each in box.iterdir()], [first])
        self.assertTrue((box / first / "mine.log").exists())
        for each in (first, second):
            found = app.get("review", workspace=each)
            app.get("accept", workspace=each, snapshot=found["snapshot"], message="Added hello")
        self.assertEqual(list(box.iterdir()), [])
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "worktree", "list"], capture_output=True, text=True).stdout.count("\n"), 1)

    def test_a_finished_chat_goes_on_where_it_was(self):
        app = self.app()
        self.mode = "fine"
        ticket = app.get("start", agent="claude", prompt="What is this?", project=self.project)["ticket"]
        self.assertTrue(ticket)
        self.assertIsNone(app.until("finished")["workspace"])
        run = app.get("state")["runs"][0]
        self.assertEqual(run["changes"], "unchanged")
        tree = self.kept_here(app)[run["workspace"]]["tree"]
        ended = self.run_once(app, into=run["workspace"])
        self.assertEqual((ended["workspace"], self.kept_here(app)[run["workspace"]]["tree"]), (run["workspace"], tree))
        self.assertIn("--resume", self.noted("claude")["args"])

    def test_a_kept_chat_goes_on_from_what_was_kept(self):
        app = self.app()
        first = self.run_once(app)["workspace"]
        app.get("accept", workspace=first, snapshot=app.get("review", workspace=first)["snapshot"], message="One")
        branch = self.kept_here(app)[first]["branch"]
        self.assertIsNone(self.run_once(app, into=first)["workspace"])  # the same edit again, so nothing new
        self.assertEqual((self.kept_here(app)[first]["state"], self.kept_here(app)[first]["branch"]), ("accepted", branch))
        work = app._link.engine.work
        (Path(work.carry_on(first)["tree"]) / "two.py").write_text("2\n")
        app.get("accept", workspace=first, snapshot=app.get("review", workspace=first)["snapshot"], message="Two")
        again = self.kept_here(app)[first]["branch"]
        self.assertEqual(again, f"{branch}-2")
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "log", "--format=%s", "-2", again], capture_output=True, text=True).stdout.split(), ["Two", "One"])

    def test_a_chat_that_cannot_go_on_stays_finished(self):
        app = self.app()
        first = self.run_once(app)["workspace"]
        app.get("reject", workspace=first)
        self.mode = "full"
        app.get("start", agent="claude", prompt="More", into=first)
        self.assertIn("used up", app.until("finished")["error"])
        self.assertEqual(self.kept_here(app)[first]["state"], "unchanged")

    def test_a_failed_update_leaves_the_old_box(self):
        app = self.app()
        settings = self.home / "ezbx" / "claude" / "ezbx.toml"
        before = settings.read_text()
        self.mode = "no-build"
        self.assertIn("built", app.ask("box_set_up", kind="claude")["error"])
        self.assertEqual(settings.read_text(), before)
        self.mode = "updated-ezbx"
        self.assertIn("set up again", app.ask("box_check", kind="claude")["error"])
        self.mode = "no-build"
        self.assertIn("error", app.ask("box_set_up", kind="codex"))
        self.assertFalse(app.get("state")["boxes"]["codex"])

    def test_pause_ends_a_build(self):
        app = self.app()
        self.mode = "slow-build"
        replies = []
        asking = threading.Thread(target=lambda: replies.append(app.ask("box_set_up", kind="codex")))
        asking.start()
        app.until("box")
        app.get("pause")
        asking.join(15)
        self.assertIn("error", replies[0])

    # Follow-ups and pictures ------------------------------------------------------------
    def test_a_follow_up_carries_on_the_same_conversation(self):
        app = self.app()
        workspace = self.run_once(app)["workspace"]
        self.assertNotIn("--resume", self.noted("claude")["args"])
        self.run_once(app, into=workspace)
        args = self.noted("claude")["args"]
        self.assertEqual(args[args.index("--resume") + 1], "c-1")

    def test_codex_and_antigravity_carry_on_too(self):
        for agent, first, method, name in (("codex", "thread/start", "thread/resume", "threadId"), ("agy", "session/new", "session/resume", "sessionId")):
            with self.subTest(agent):
                app = self.app(agent)
                workspace = self.run_once(app, agent)["workspace"]
                self.assertEqual((len(self.sent(agent, first)), self.sent(agent, method)), (1, []))
                self.run_once(app, agent, into=workspace)
                self.assertEqual((self.sent(agent, first), self.sent(agent, method)[0][name]), ([], {"codex": "T", "agy": "S"}[agent]))
                app.close()

    def test_a_lost_conversation_is_said_and_then_started_again(self):
        app = self.app()
        workspace = self.run_once(app)["workspace"]
        self.mode = "forgot"
        app.get("start", agent="claude", prompt="More", into=workspace, write=True)
        self.assertEqual(app.until("finished")["status"], "failed")
        self.run_once(app, into=workspace)
        self.assertNotIn("--resume", self.noted("claude")["args"])

    def test_pictures_reach_each_agent_and_stay_out_of_the_log(self):
        for agent, find in (("claude", lambda: self.noted("claude")["prompt"][0]["source"]["data"]), ("codex", lambda: self.sent("codex", "turn/start")[0]["input"][0]["url"].split(",")[1]),
                            ("agy", lambda: self.sent("agy", "session/prompt")[0]["prompt"][0]["data"])):
            with self.subTest(agent):
                app = self.app(agent)
                run = self.run_once(app, agent, images=[PNG])["run"]
                self.assertEqual(find(), PNG)
                log = (self.home / "runs" / f"{run}.jsonl").read_text()
                self.assertNotIn(PNG, log)
                self.assertEqual(app.get("events", run=run)[0]["data"]["images"], 1)
                app.close()

    # The terminal -------------------------------------------------------------------------
    def until_text(self, app, wanted):
        said = ""
        while wanted not in said:
            said += app.until("terminal")["text"]
        return said

    def test_a_terminal_in_the_box_and_its_changes(self):
        app = self.app()
        workspace = self.run_once(app)["workspace"]
        first = app.get("review", workspace=workspace)["snapshot"]
        terminal = app.get("terminal_open", workspace=workspace, columns=80, rows=24)["terminal"]
        self.until_text(app, "ready")
        self.assertEqual(self.noted()["state"], "running")
        for number in range(8):
            app.get("terminal_type", terminal=terminal, text=f"make file{number}.txt\n")
        self.until_text(app, "file7.txt")
        self.assertIn("already open", app.ask("terminal_open", workspace=workspace, columns=80, rows=24)["error"])
        app.get("terminal_resize", terminal=terminal, columns=120, rows=40)
        # Keeping changes ends the terminal first, then notices the new files.
        self.assertIn("changed since", app.ask("accept", workspace=workspace, snapshot=first, message="x")["error"])
        self.assertEqual(self.noted()["state"], "stopped")
        self.assertEqual(app.until("terminal-closed")["terminal"], terminal)
        self.assertEqual(len(app.get("review", workspace=workspace)["files"]), 9)
        self.assertIn("has closed", app.ask("terminal_type", terminal=terminal, text="x")["error"])

    def test_looking_twice_at_once_takes_turns(self):
        app = self.app()
        workspace = self.run_once(app)["workspace"]
        app.get("terminal_open", workspace=workspace, columns=80, rows=24)
        self.until_text(app, "ready")
        replies = []
        lookers = [threading.Thread(target=lambda: replies.append(app.ask("review", workspace=workspace))) for _ in range(3)]
        for each in lookers:
            each.start()
            time.sleep(0.05)
        for each in lookers:
            each.join()
        self.assertEqual([each.get("error") for each in replies], [None] * 3)

    def test_a_terminal_or_a_note_waits_for_a_review_to_finish(self):
        app = self.app()
        workspace = self.run_once(app)["workspace"]

        def during_a_review(action):
            looking = threading.Thread(target=app.ask, args=("review",), kwargs={"workspace": workspace})
            self.mode = "slow-box"
            looking.start()
            time.sleep(0.5)
            self.mode = "edit"
            found = action()
            looking.join()
            return found

        during_a_review(lambda: app.get("terminal_open", workspace=workspace, columns=80, rows=24))
        self.until_text(app, "ready")
        self.assertIsNone(app.ask("review", workspace=workspace).get("error"))
        self.assertEqual(during_a_review(lambda: self.run_once(app, into=workspace))["status"], "done")

    def test_a_terminal_beside_a_working_agent_ends_with_it(self):
        app = self.app()
        self.mode = "edit"
        ticket = app.get("start", agent="claude", prompt="Add hello", project=self.project, write=True)["ticket"]
        workspace = app.until("began")["workspace"]
        asked = app.until("run", "approval_needed")
        starts = len(self.calls("start"))
        terminal = app.get("terminal_open", workspace=workspace, columns=80, rows=24)["terminal"]
        self.until_text(app, "ready")
        self.assertEqual(len(self.calls("start")), starts)
        app.get("answer", ticket=ticket, request=asked["data"]["id"], allow=True)
        app.until("finished")
        self.assertIn("hello.py", app.get("review", workspace=workspace)["files"])
        self.assertIn("has closed", app.ask("terminal_type", terminal=terminal, text="x")["error"])
        self.assertEqual(self.noted()["state"], "stopped")

    def test_when_a_terminal_is_refused(self):
        app = self.app()
        workspace = self.run_once(app)["workspace"]
        for size in ((0, 24), (80, 5000), ("80; calc", 24), (True, 24)):
            self.assertIn("terminal size", app.ask("terminal_open", workspace=workspace, columns=size[0], rows=size[1])["error"])
        self.mode = "no-start"
        app.get("terminal_open", workspace=workspace, columns=80, rows=24)
        self.assertIn("Docker isn't running", app.until("terminal-closed")["problem"])
        app.get("reject", workspace=workspace)
        self.assertIn("still in a box", app.ask("terminal_open", workspace=workspace, columns=80, rows=24)["error"])

    def test_closing_the_app_or_pausing_ends_a_terminal(self):
        app = self.app()
        workspace = self.run_once(app)["workspace"]
        for end in (lambda: app.get("pause"), app.close):
            app.get("resume")
            app.get("terminal_open", workspace=workspace, columns=80, rows=24)
            self.until_text(app, "ready")
            end()
            self.assertEqual(self.noted()["state"], "stopped")

    # Files -----------------------------------------------------------------------------------
    def test_files_of_a_project_a_copy_and_a_finished_copy(self):
        app = self.app()
        self.assertEqual(app.get("files", project=self.project), ["docs/note.md"])
        self.assertEqual(app.get("read", project=self.project, path="docs/note.md"), {"text": "hello\n"})
        workspace = self.run_once(app)["workspace"]
        self.assertEqual(app.get("files", workspace=workspace), ["docs/note.md", "hello.py"])
        self.assertIn("def hello", app.get("read", workspace=workspace, path="hello.py")["text"])
        found = app.get("review", workspace=workspace)
        app.get("accept", workspace=workspace, snapshot=found["snapshot"], message="Added hello")
        self.assertEqual(app.get("files", workspace=workspace), ["docs/note.md", "hello.py"])
        self.assertIn("def hello", app.get("read", workspace=workspace, path="hello.py")["text"])
        self.assertIn("error", app.ask("files", project=str(self.top)))


class FileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name)
        self.tree = self.top / "tree"
        self.tree.mkdir()
        (self.top / "secret.txt").write_text("private")

    def read(self, name):
        return files.read_copy({"tree": str(self.tree)}, name)

    def test_only_files_inside_the_copy(self):
        (self.tree / ".git").write_text("gitdir: x")
        for bad in ("../secret.txt", "a/../../secret.txt", str(self.top / "secret.txt"), "/etc/passwd", ".git", ".GIT/config", "", ".", "..\\secret.txt", "app.py:hidden", "C:secret.txt"):
            with self.assertRaises(HarnessError, msg=bad):
                self.read(bad)

    def test_links_are_not_followed(self):
        try:
            os.symlink(self.top / "secret.txt", self.tree / "link.txt")
            os.symlink(self.top, self.tree / "folder", target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.tree / "folder"), str(self.top)], check=True, capture_output=True)
            (self.tree / "link.txt").write_text("x")
        else:
            self.assertIn("link", self.read("link.txt")["note"])
        self.assertIn("link", self.read("folder/secret.txt")["note"])

    def test_large_and_other_files(self):
        (self.tree / "big.txt").write_bytes(b"a" * (files.LARGEST + 1))
        (self.tree / "data.bin").write_bytes(b"a\0b")
        self.assertIn("Too large", self.read("big.txt")["note"])
        self.assertIn("Not text", self.read("data.bin")["note"])

    def test_pictures_are_checked(self):
        self.assertEqual(files.images_from([PNG])[0].kind, "image/png")
        big = base64.b64encode(b"\xff\xd8\xff" + b"0" * files.IMAGE_BYTES).decode()
        for bad in (["not base64!"], [base64.b64encode(b"<svg onload=x>").decode()], [PNG] * 6, "x", [None], [big]):
            with self.assertRaises(HarnessError):
                files.images_from(bad)


if __name__ == "__main__":
    unittest.main()
