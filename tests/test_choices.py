import tempfile
import unittest
from datetime import date
from pathlib import Path

from ezhx import billing
from ezhx.choices import by_family, titled
from ezhx.core.model import HarnessError
from ezhx.core.store import Store

from .test_tools import InABox


class ChoiceTests(InABox):
    def go(self, app, agent, mode="fine", **extra):
        self.harness("box", agent)
        self.mode = mode
        app.get("start", agent=agent, prompt="Hi", project=self.project, **extra)
        return app.until("finished")

    def test_the_model_and_effort_reach_each_agent(self):
        app = self.app()
        self.go(app, "claude", model="opus", effort="high")
        args = self.noted("claude")["args"]
        self.assertEqual((args[args.index("--model") + 1], args[args.index("--effort") + 1]), ("opus", "high"))
        self.assertNotIn("Workflow", args[args.index("--tools") + 1])
        self.assertNotIn("enableWorkflows", " ".join(args))
        self.go(app, "codex", "fails", model="gpt-a", effort="ultra")
        self.assertEqual((self.sent("codex", "thread/start")[0]["model"], self.sent("codex", "turn/start")[0]["effort"]), ("gpt-a", "ultra"))
        self.go(app, "agy", model="gemini-a", effort="high")
        self.assertEqual(self.sent("agy", "session/set_model")[0]["modelId"], "gemini-a-high")
        said = app.get("events", run=app.get("state")["runs"][0]["id"])[0]["data"]
        self.assertEqual((said["model"], said["effort"]), ("gemini-a", "high"))

    def test_ultracode_is_for_one_run_and_only_claude(self):
        app = self.app()
        self.go(app, "claude", effort="ultracode")
        args = self.noted("claude")["args"]
        tools = args[args.index("--tools") + 1].split(",")
        self.assertLessEqual({"Workflow", "Agent"}, set(tools))
        self.assertEqual(args[args.index("--settings") + 1], '{"enableWorkflows":true}')
        self.assertEqual(self.go(app, "claude", "no-workflows", effort="ultracode")["status"], "failed")
        self.assertIn("dynamic workflows", app.get("state")["runs"][0]["detail"])
        for agent, extra in (("codex", {"effort": "ultracode"}), ("claude", {"effort": "loud"}), ("agy", {"effort": "high"})):
            with self.subTest(agent):
                self.assertIn("effort", self.go(app, agent, **extra)["error"])

    def test_a_chat_waits_for_the_helpers_it_sent_off(self):
        app = self.app()
        self.assertEqual(self.go(app, "claude", "workflow", effort="ultracode")["status"], "done")
        said = [each["data"]["text"] for each in app.get("events", run=app.get("state")["runs"][0]["id"]) if each["kind"] == "text"]
        self.assertEqual(said, ["They are working.", "All back."])

    def test_names(self):
        self.assertEqual([titled(each) for each in ("gpt-6.2-sol", "claude-opus-5-5", "gemini-4-neon", "claude-sonnet-5")], ["GPT 6.2 Sol", "Claude Opus 5.5", "Gemini 4 Neon", "Claude Sonnet 5"])
        found = by_family(["g-4-low", "g-4-high", "plain-one"])
        self.assertEqual([(each["id"], each["efforts"], each["usual"]) for each in found], [("g-4", ["low", "high"], "high"), ("plain-one", [], None)])


class BillingTests(unittest.TestCase):
    def test_dates_are_counted_on(self):
        for first, every, today, wanted in (((2026, 1, 31), "month", (2026, 2, 3), (2026, 2, 28)), ((2026, 1, 31), "month", (2026, 3, 1), (2026, 3, 31)), ((2024, 2, 29), "year", (2026, 12, 27), (2027, 2, 28)),
                                            ((2026, 12, 27), "month", (2026, 12, 27), (2026, 12, 27)), ((2027, 1, 5), "month", (2026, 12, 27), (2027, 1, 5))):
            self.assertEqual(billing.upcoming(date(*first), every, date(*today)), date(*wanted))

    def test_saved_and_taken_away(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            store = Store(Path(folder))
            billing.choose(store, "claude", "2026-12-20")
            self.assertEqual(billing.listed(store, date(2026, 12, 27))["claude"], {"date": "2026-12-20", "every": "month", "next": "2027-01-20", "days": 24})
            for agent, day, every in (("local", "2026-12-20", "month"), ("codex", "soon", "month"), ("codex", "2026-12-20", "week"), ("codex", "0001-01-01", "month")):
                with self.assertRaises(HarnessError):
                    billing.choose(store, agent, day, every)
            self.assertEqual(billing.choose(store, "claude", None), {})
            (store.home / "billing.json").write_text("broken")
            self.assertEqual(billing.listed(store), {})


if __name__ == "__main__":
    unittest.main()
