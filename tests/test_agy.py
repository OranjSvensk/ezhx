import sys
import tempfile
import unittest
from pathlib import Path

from ezhx.core.model import HarnessError, RunSpec
from ezhx.providers.agy import Agy

from .test_boxed import BoxedTest


class AgyTests(BoxedTest):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.harness("box", "agy")[0], 0)

    def agy(self, mode, *extra, **settings):
        return self.go(*extra, kind="agy", mode=mode, **settings)

    def sent(self, method):
        return [each["params"] for each in self.noted("agy")["got"] if each.get("method") == method]

    def test_from_prompt_to_commit(self):
        code, out = self.agy("edit", "--model", "gemini-a-high")
        self.assertEqual(code, 0, out)
        for part in ("Running in the agy box", "\nEdit hello.py\nhello.py\n", "\n+def hello():", "ezhx accept"):
            self.assertIn(part, out)
        self.assertEqual(self.noted()["state"], "stopped")
        self.assertEqual(self.noted("agy")["answer"], {"outcome": "selected", "optionId": "once"})
        self.assertEqual(self.sent("session/set_mode")[0]["modeId"], "default")
        self.assertEqual(self.sent("session/set_model")[0]["modelId"], "gemini-a-high")
        self.assertNotIn("GITHUB_TOKEN", self.noted("agy")["env"])
        self.assertEqual(self.harness("accept", "-m", "Added hello")[0], 0)

    def test_words_are_joined_before_they_are_saved(self):
        self.agy("edit")
        log = next((self.home / "runs").glob("*.jsonl")).read_text(encoding="utf-8")
        self.assertIn("I'll add it with [removed] now.", log)

    def test_its_box_is_set_up_for_an_account(self):
        self.assertIn("--harness agy --tools none --network allow --account agy", " ".join(self.calls("create")[0]))

    def test_a_reason_for_no_follows_as_a_message(self):
        _, out = self.agy("edit", reply="Use another name")
        self.assertIn("Nothing was changed.", out)
        self.assertEqual(self.noted("agy")["answer"], {"outcome": "selected", "optionId": "no"})
        self.assertEqual([each["prompt"][0]["text"] for each in self.sent("session/prompt")], ["Add hello", "Use another name"])

    def test_a_command_is_shown(self):
        self.assertIn("command: npm test", self.agy("command")[1])

    def test_steps_it_may_not_take_are_refused_without_asking(self):
        for mode, answer in (("outside", {"outcome": "selected", "optionId": "no"}), ("always-only", {"outcome": "cancelled"})):
            _, out = self.agy(mode, reply=None)
            self.assertEqual(self.noted("agy")["answer"], answer)
            self.assertIn("Refused a step outside", out)

    def test_it_gets_no_files_through_the_harness(self):
        self.assertEqual(self.agy("asks-files")[0], 0)
        self.assertEqual(self.noted("agy")["files"]["error"]["code"], -32601)

    def test_problems_end_the_run_and_the_box(self):
        for mode, detail in (("signed-out", "Authentication required"), ("business", "isn't signed in with a personal Google AI plan"),
                             ("stops", "stopped early (max_tokens)"), ("full", "limit is used up")):
            with self.subTest(mode):
                code, out = self.agy(mode)
                self.assertEqual((code, detail in out), (1, True), out)
                self.assertEqual(self.noted()["state"], "stopped")
                if mode in ("signed-out", "business"):
                    self.assertEqual(self.sent("session/prompt"), [])

    def test_each_kind_of_model_has_its_own_limit(self):
        self.assertIn("limit is used up", self.agy("full")[1])
        self.assertEqual(self.agy("full", "--model", "claude-x")[0], 0)


class AgyFreeCallTests(unittest.TestCase):
    def test_check_usage_and_no_box(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            agy = Agy([sys.executable, str(Path(__file__).with_name("fake_agy.py")), "edit", str(Path(folder) / "n.json")])
            self.assertEqual(agy.check(), {"name": "Antigravity", "version": "1.6.4", "plan": "Google AI Pro", "newer_than_tested": False, "models": ["gemini-a-high"],
                                           "choices": [{"id": "gemini-a", "name": "Gemini A", "about": "", "efforts": ["high"], "usual": "high"}]})
            found = agy.usage()["limits"]
            with self.assertRaises(HarnessError):
                agy.open(RunSpec("agy", "x", Path(folder), "write"))
        self.assertEqual([(each["label"], round(each["used"])) for each in found],
                         [("Gemini, Week", 62), ("Gemini, 5 hours", 16), ("other models, Week", 50), ("other models, 5 hours", 0)])
        self.assertIsNone(found[3]["resets"])


if __name__ == "__main__":
    unittest.main()
