import json
import subprocess
from datetime import datetime, timedelta, timezone

from ezhx import archive

from .test_tools import InABox


class ArchiveTests(InABox):
    def ask(self, app, prompt="Hi"):
        self.mode = "fine"
        app.get("start", agent="claude", prompt=prompt, project=self.project)
        app.until("finished")
        return app.get("state")["runs"][0]["workspace"]

    def kept(self, app):
        return {run["workspace"]: run["archived"] for run in app.get("state")["runs"]}

    def test_away_back_and_gone(self):
        app = self.app()
        one, two = self.ask(app, "First"), self.ask(app, "Second")
        self.assertEqual(app.get("archive_put", keys=[one, "nothing"]), 1)
        self.assertTrue(self.kept(app)[one])
        self.assertIsNone(self.kept(app)[two])
        app.get("archive_back", keys=[one])
        self.assertIsNone(self.kept(app)[one])
        app.get("archive_put", keys=[one])
        notes = list((self.home / "history").rglob("*First*.md"))
        self.assertEqual((len(notes), app.get("archive_delete", keys=[one])), (1, 1))
        self.assertEqual(list(self.kept(app)), [two])
        self.assertFalse(notes[0].exists())
        self.assertFalse((self.home / "workspaces" / f"{one}.json").exists())
        self.assertEqual(len(list((self.home / "runs").glob("*.jsonl"))), 1)
        self.assertEqual(json.loads((self.home / "archive.json").read_text())["chats"], {})

    def test_changes_that_wait_are_never_put_away_or_deleted(self):
        app = self.app()
        waiting = self.run_once(app)["workspace"]
        self.assertEqual(app.get("archive_put", keys=[waiting]), 0)
        self.assertIn("Keep or discard", app.ask("archive_delete", keys=[waiting])["error"])
        self.assertEqual(app.get("review", workspace=waiting)["files"], ["hello.py"])

    def test_a_kept_branch_outlives_its_chat(self):
        app = self.app()
        done = self.run_once(app)["workspace"]
        app.get("accept", workspace=done, snapshot=app.get("review", workspace=done)["snapshot"], message="Hello")
        self.assertEqual(app.get("archive_delete", keys=[done]), 1)
        self.assertIn(f"ezhx/{done}", subprocess.run(["git", "-C", str(self.repo), "branch"], capture_output=True, text=True).stdout)

    def test_tidying_up_leaves_the_newest_three(self):
        app = self.app()
        waiting = self.run_once(app)["workspace"]
        chats = [self.ask(app, f"Chat {number}") for number in range(5)]
        self.assertEqual(app.get("archive")["older"], 2)
        self.assertEqual(app.get("archive_older"), 2)
        self.assertEqual({key for key, when in self.kept(app).items() if when}, set(chats[:2]))
        self.assertIsNone(self.kept(app)[waiting])
        self.assertEqual(app.get("archive_older"), 0)

    def test_going_on_with_one_takes_it_out(self):
        app = self.app()
        one = self.ask(app)
        app.get("archive_put", keys=[one])
        app.get("start", agent="claude", prompt="More", into=one)
        app.until("finished")
        self.assertIsNone(self.kept(app)[one])

    def test_the_timer(self):
        app = self.app()
        one, two = self.ask(app), self.ask(app)
        app.get("archive_put", keys=[one, two])
        store = app._link.store
        saved = archive.listed(store)
        saved["chats"][one] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        archive._save(store, saved)
        for days in (0, -1, 4000, "7", True):
            self.assertIn("error", app.ask("archive_days", days=days))
        self.assertEqual(app.get("archive_days", days=7), {"due": 1})  # it says so first
        self.assertEqual(len(self.kept(app)), 2)
        self.assertEqual(app.get("archive_days", days=7, sure=True), {"due": 0, "deleted": 1})
        self.assertEqual(list(self.kept(app)), [two])
        self.assertEqual(archive.due(store, 7, datetime.now(timezone.utc) + timedelta(days=7)), [two])
        app.get("archive_days", days=None)
        self.assertIsNone(app.get("archive")["days"])
