import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from ezhx import history, maintenance
from ezhx.core.model import Event, HarnessError, RunSpec
from ezhx.core.store import Store
from ezhx.providers.paths import handed
from ezhx.workspace import Workspaces

from .test_tools import InABox

INDEX = ".agents/history/index.md"


class HistoryTests(InABox):
    def spoken(self, agent="claude", prompt="Fix the login bug", said="Fixed it.", repo=None, status="done"):
        """A finished conversation, written straight to the logs."""
        store = Store(self.home)
        work, now = Workspaces(store), datetime.now(timezone.utc)
        self.made = getattr(self, "made", 0) + 1
        name = f"{now:%Y%m%d-%H%M%S}-{self.made:08x}"
        record = work._save({"id": name, "repo": repo or self.project, "tree": str(self.top / name), "state": "accepted", "box": agent, "cleaned": True})
        with store.running(RunSpec(agent, prompt, Path(record["tree"]))) as run:
            for event in (Event("prompt", {"text": prompt}), Event("tool_started", {"id": "1", "tool": "Bash", "input": {"command": "npm test"}, "path": ""}),
                          Event("tool_finished", {"id": "1", "worked": False, "result": "a long result"}), Event("text", {"text": said})):
                store.log(run, event)
            store.finish(run, status)
        return store, work, record

    def files(self):
        return sorted(path.relative_to(self.home / "history").as_posix() for path in (self.home / "history").rglob("*.md"))

    def test_cleanup_only_removes_selected_generated_exports(self):
        for agent in history.NAMES:
            store, work, _ = self.spoken(agent, repo=str(self.top / 'project'))
        self.assertEqual(maintenance.history_entries(store, "agy"), [])
        history.sync(store, work)
        exports = {agent: maintenance.history_entries(store, agent) for agent in history.NAMES}
        for agent, paths in exports.items():
            self.assertEqual(len(paths), 1)
            self.assertEqual(paths[0].parent.name, history.NAMES[agent])
        note = exports["agy"][0].with_name("personal.md")
        note.write_text("keep")
        cats = ["conversation_history"]
        plan = maintenance.manage(store, "agy", "cleanup_preview", categories=cats)
        self.assertEqual(len(plan["items"]), 1)
        maintenance.manage(store, "agy", "cleanup_apply", "agy", plan["planId"], categories=cats)
        self.assertFalse(exports["agy"][0].exists())
        self.assertTrue(all(paths[0].exists() for agent, paths in exports.items() if agent != "agy"))
        self.assertEqual(note.read_text(), "keep")
        history.sync(store, work)
        self.assertTrue(exports["agy"][0].exists())

    def test_each_agent_has_its_own_folder_for_a_project(self):
        app = self.app()
        self.run_once(app)
        found = self.files()
        self.assertEqual(len(found), 1)
        self.assertRegex(found[0], rf"^{self.repo.name}/Claude/\d{{4}}-\d\d-\d\d \d\d-\d\d Add hello \([0-9a-f]{{8}}\)\.md$")
        words = (self.home / "history" / found[0]).read_text(encoding="utf-8")
        self.assertIn("## You\n\nAdd hello", words)
        self.assertRegex(words, r"- (Edited|Wrote) `hello\.py`")

    def test_older_runs_are_sorted_when_the_app_opens(self):
        app = self.app()
        app.close()
        self.spoken()
        self.spoken("codex", status="failed")
        self.assertEqual(self.files(), [])
        self.app().get("state")
        self.assertEqual([name.split("/")[1] for name in self.files()], ["Claude", "Codex"])
        words = (self.home / "history" / self.files()[1]).read_text(encoding="utf-8")
        self.assertIn("- Ran `npm test` (didn't work)", words)
        self.assertIn("It didn't finish.", words)
        self.assertNotIn("a long result", words)

    def test_two_projects_with_one_name_stay_apart(self):
        self.app()
        self.spoken()
        store, work, _ = self.spoken(repo=str(self.top / "elsewhere" / self.repo.name))
        history.sync(store, work)
        self.assertEqual(len({name.split("/")[0] for name in self.files()}), 2)
        history.sync(store, work)
        self.assertEqual(len(self.files()), 2)

    def test_names_that_would_not_work_are_changed(self):
        for text, name in (("CON", "_CON"), ("../../x", "x"), ("a/b\\c:d", "a b c d"), ("...", "_"), ("x" * 90, "x" * 50)):
            with self.subTest(text):
                self.assertEqual(history._safe(text).replace(".. .. x", "x"), name)
                self.assertNotRegex(history._safe(text), r'[/\\:]|^\.+$|[. ]$')

    def test_an_agent_gets_only_its_own_and_only_when_switched_on(self):
        app = self.app()
        self.spoken(prompt="Mine about ducks", said="Quack")
        self.spoken("codex", prompt="Not mine", said="A Codex secret")
        self.spoken(prompt="Another project", repo=str(self.top / "other"))
        self.mode = "fine"
        app.get("start", agent="claude", prompt="Go", project=self.project, abilities=["memory"])
        app.until("finished")
        laid = {name: data[0] for name, data in self.noted()["laid"].items() if "/history/" in name}
        self.assertEqual(len(laid), 2)
        self.assertIn("Mine about ducks", laid[INDEX])
        self.assertNotIn("Codex secret", str(laid))
        self.assertNotIn("Another project", str(laid))
        self.assertIn("index.md", str(self.noted("claude")["prompt"]))
        self.assertIn("--add-dir /home/agent/.agents/history", " ".join(self.noted("claude")["args"]))
        self.assertEqual(app.get("state")["runs"][0]["prompt"], "Go")  # what you wrote stays as you wrote it
        self.assertNotIn("index.md", str(app.get("events", run=app.get("state")["runs"][0]["id"])))
        app.get("start", agent="claude", prompt="Go", project=self.project)
        app.until("finished")
        self.assertNotIn("/history/", str(list(self.noted()["laid"])))
        self.assertNotIn("index.md", str(self.noted("claude")["prompt"]))

    def test_the_conversation_it_is_in_is_left_out(self):
        self.app()
        store, work, record = self.spoken()
        self.assertEqual(history.gather(store, work, self.project, "claude", but=record["id"]), {})
        self.assertEqual(history.hint({}), "")

    def test_lounge_runs_are_excluded_from_history(self):
        from ezhx import lounge
        self.app()
        store, work, _ = self.spoken(prompt="Agent Lounge: Topic", said="Thoughts")
        run_id = store.runs()[0]["id"]
        lounge._save(store, {"id": "m1", "runs": [run_id], "state": "closed", "started": "2026-01-01T00:00:00+00:00"})
        self.assertEqual(list(history.conversations(store, work)), [])
        self.assertEqual(history.gather(store, work, self.project, "claude"), {})

    def test_a_very_long_one_is_cut(self):
        self.app()
        store, work, _ = self.spoken(said="word " * 40_000)
        self.assertLess(max(len(data) for data, _ in history.gather(store, work, self.project, "claude").values()), history.LONGEST + 200)

    def test_only_a_known_folder_opens(self):
        app = self.app()
        self.spoken()
        with patch.object(history, "_open") as opened:
            app.get("open_history", project=self.project, agent="claude")
            self.assertEqual(opened.call_args.args[0], self.home / "history" / self.repo.name / "Claude")
            for given in ({"project": "C:/Windows", "agent": "claude"}, {"project": self.project, "agent": "../.."}):
                self.assertIn("error", app.ask("open_history", **given))
            self.assertEqual(opened.call_count, 1)
        with self.assertRaises(HarnessError):
            history.show(Store(self.home), Workspaces(Store(self.home)), "nowhere", "claude")

    def test_what_the_harness_put_there_can_be_read_without_asking(self):
        for name, fine in (("/home/agent/.agents/skills/a/SKILL.md", True), ("../../home/agent/.agents/history/index.md", True), ("/home/agent/.agents", True),
                           ("/home/agent/.agents/../.claude/.credentials.json", False), ("/home/agent/.agentsx/a", False), ("app.py", False)):
            with self.subTest(name):
                self.assertEqual(handed(RunSpec("agy", "x", Path("x"), seen_as="/workspace/x"), name), fine)
        app = self.app("agy")
        for mode, wanted in (("reads-skill", "once"), ("reads-secret", "no"), ("edits-skill", "no")):
            with self.subTest(mode):
                self.mode = mode
                app.get("start", agent="agy", prompt="Go", project=self.project, abilities=["skills"])
                app.until("finished")
                self.assertEqual(self.noted("agy")["answer"]["optionId"], wanted)


if __name__ == "__main__":
    unittest.main()
