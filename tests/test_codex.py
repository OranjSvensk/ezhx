import sys
import tempfile
import unittest
from pathlib import Path

from ezhx.core.model import Event, HarnessError, RunSpec
from ezhx.core.runner import run
from ezhx.providers.codex import Codex, limits_of

from .test_boxed import BoxedTest
from .test_claude import FakeApprover


class CodexTests(BoxedTest):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.harness("box", "codex")[0], 0)

    def codex(self, mode, **extra):
        return self.go(kind="codex", mode=mode, **extra)

    def test_from_prompt_to_commit(self):
        code, out = self.codex("edit")
        self.assertEqual(code, 0, out)
        for part in ("Running in the codex box", "\nEdit hello.py\nadd hello.py\n+def hello():", "Finished.", "ezhx accept"):
            self.assertIn(part, out)
        self.assertEqual(self.noted()["state"], "stopped")
        got = {each.get("method"): each.get("params") for each in self.noted("codex")["got"]}
        self.assertEqual((got["thread/start"]["approvalPolicy"], got["thread/start"]["approvalsReviewer"]), ("untrusted", "user"))
        self.assertEqual(got["turn/start"]["input"][0]["text"], "Add hello")
        self.assertNotIn("GITHUB_TOKEN", self.noted("codex")["env"])
        self.assertIn('web_search="disabled"', self.noted("codex")["args"])
        self.assertEqual(self.harness("accept", "-m", "Added hello")[0], 0)

    def test_its_box_is_set_up_for_an_account(self):
        self.assertIn("--harness codex --tools none --network allow --account codex", " ".join(self.calls("create")[0]))

    def test_no_and_its_reason_reach_codex(self):
        _, out = self.codex("edit", reply="Use another name")
        self.assertIn("Nothing was changed.", out)
        self.assertEqual(self.noted("codex")["answer"], {"decision": "decline"})
        steer = self.noted("codex")["got"][-1]
        self.assertEqual((steer["method"], steer["params"]["input"][0]["text"], steer["params"]["expectedTurnId"]), ("turn/steer", "Use another name", "U"))

    def test_a_read_only_run_can_read_and_nothing_more(self):
        self.harness("run", "codex", "Look around", "--repo", self.repo, mode="reads")
        self.assertEqual(self.noted("codex")["answers"], ["accept", "decline"])

    def test_a_command_is_shown_with_its_reason_and_its_failure(self):
        _, out = self.codex("command")
        for part in ("command: npm test", "reason: To check it", "1 failed"):
            self.assertIn(part, out)

    def test_edits_outside_or_to_git_are_refused_without_asking(self):
        for mode in ("outside", "git"):
            _, out = self.codex(mode, reply=None)
            self.assertEqual(self.noted("codex")["answer"], {"decision": "decline"})
            self.assertIn("Refused an edit outside", out)
            self.assertNotIn("Allow this?", out)

    def test_other_requests_are_turned_down(self):
        self.assertEqual(self.codex("surprise")[0], 0)
        self.assertEqual(self.noted("codex")["surprise"]["error"]["code"], -32601)

    def test_problems_end_the_run_and_the_box(self):
        for mode, detail in (("api-key", "isn't signed in with a ChatGPT plan"), ("careless", "didn't agree to ask"), ("paid", "paid credits began"),
                             ("fails", "Model is busy"), ("full", "limit is used up")):
            with self.subTest(mode):
                code, out = self.codex(mode)
                self.assertEqual((code, detail in out), (1, True), out)
                self.assertEqual(self.noted()["state"], "stopped")
                if mode in ("api-key", "careless"):
                    self.assertNotIn("turn/start", [each.get("method") for each in self.noted("codex")["got"]])

    def test_it_never_runs_outside_a_box_by_itself(self):
        self.assertIn("runs only in its box", self.go("--no-box", kind="local")[1])
        with self.assertRaises(HarnessError):
            Codex(["x"]).open(RunSpec("codex", "x", self.repo, "write"))


class CodexFreeCallTests(unittest.TestCase):
    def test_check_and_usage(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            codex = Codex([sys.executable, str(Path(__file__).with_name("fake_codex.py")), "edit", str(Path(folder) / "n.json")])
            self.assertEqual(codex.check(), {"name": "Codex", "version": "0.172.0", "plan": "ChatGPT Plus", "newer_than_tested": False, "models": ["gpt-a"],
                                             "choices": [{"id": "gpt-a", "name": "GPT A", "about": "", "efforts": ["low", "ultra"], "usual": "low"}]})
            found = codex.usage()
        self.assertEqual([(each["label"], each["used"]) for each in found["limits"]], [("5 hours", 12), ("Week", 13)])
        self.assertFalse(found["extra"])
        self.assertEqual(limits_of({}), {"limits": [], "extra": False})

    def test_live_rate_limit_emits_plan_live_before_paid_error(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            from ezhx.core.store import Store
            from ezhx.providers.codex import CodexSession
            from ezhx.process import Process

            store = Store(Path(folder) / "home")
            work = Path(folder) / "work"
            work.mkdir()
            spec = RunSpec("codex", "hi", work, "write", seen_as=work.as_posix())
            seen = []
            proc = Process([sys.executable, str(Path(__file__).with_name("fake_codex.py")), "paid", str(Path(folder) / "n.json")], work)
            session = CodexSession(proc, spec)
            run_id = run(store, spec, lambda _spec: session, FakeApprover(), show=seen.append)
            live = [e.data for e in seen if e.kind == "plan_live"]
            self.assertEqual(len(live), 1)
            self.assertEqual(live[0]["label"], "5 hours")
            self.assertEqual(live[0]["used"], 100)
            self.assertFalse(any(e["kind"] == "plan_live" for e in store.events(run_id)))
            self.assertEqual(store.run(run_id)["status"], "failed")
            self.assertIn("paid credits began", store.run(run_id)["detail"])


if __name__ == "__main__":
    unittest.main()
