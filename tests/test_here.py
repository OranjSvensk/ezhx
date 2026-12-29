import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ezhx import engine
from ezhx.core.model import Decision, Event, RunSpec
from ezhx.link import Asker
from ezhx.providers import here
from ezhx.providers.paths import handed, inside
from ezhx.runtime import ezbx

from .test_tools import InABox

TESTS = Path(__file__).parent


class HereTests(InABox):
    """Runs straight on this computer. No box may be touched, and the project itself is never changed."""

    def setUp(self):
        super().setUp()
        for name in ("claude", "codex", "agy"):
            self.harness("box", name)

        def pretend(agent):
            made = here.here(agent)
            made._program = [sys.executable, str(TESTS / f"fake_{agent}.py"), self.mode, str(self.top / f"{agent}.json")]
            return made
        for each in (patch.object(engine, "on_this_computer", pretend), patch.object(ezbx.Box, "up", lambda *a: self.fail("a box was started"))):
            each.start()
            self.addCleanup(each.stop)

    def go(self, app, agent, mode, allow=True, rest=False, **extra):
        self.mode = mode
        ticket = app.get("start", agent=agent, prompt="Add hello", **{"project": self.project, "write": True, "no_box": True, **extra})["ticket"]
        asked = []
        while True:
            found = app.news.get(timeout=30)
            if found["event"] == "run" and found["kind"] == "approval_needed":
                asked.append(found["data"])
                app.get("answer", ticket=ticket, request=found["data"]["id"], allow=allow, rest=rest)
            elif found["event"] == "finished":
                return found, asked

    def test_all_three_work_in_a_copy_that_is_reviewed(self):
        app = self.app()
        for agent in ("claude", "codex", "agy"):
            with self.subTest(agent):
                ended, asked = self.go(app, agent, "edit")
                self.assertEqual((ended["status"], len(asked), asked[0]["path"]), ("done", 1, "hello.py"), ended)
                self.assertFalse((self.repo / "hello.py").exists())
                self.assertEqual(app.get("review", workspace=ended["workspace"])["files"], ["hello.py"])
                run = app.get("state")["runs"][0]
                self.assertEqual((run["here"], run["box"]), (True, None))
                self.assertFalse(list((self.home / "workspaces").glob("*.extra")))
                app.get("reject", workspace=ended["workspace"])

    def test_edits_outside_the_copy_are_refused(self):
        app = self.app()
        for agent in ("claude", "codex", "agy"):
            with self.subTest(agent):
                self.assertEqual(self.go(app, agent, "outside")[1], [])

    def test_no_keys_and_a_git_history_of_its_own(self):
        app = self.app()
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x", "OPENAI_API_KEY": "x", "GH_TOKEN": "x"}):
            for agent in ("claude", "codex", "agy"):
                with self.subTest(agent):
                    self.go(app, agent, "fails" if agent == "codex" else "fine")
                    env = self.noted(agent)["env"]
                    self.assertFalse({"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GH_TOKEN"} & set(env))
                    self.assertLessEqual({"GIT_DIR", "GIT_WORK_TREE", "PYTHONDONTWRITEBYTECODE"}, set(env))

    def test_the_throwaway_history_is_not_the_projects(self):
        copy = self.top / "copy"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "--detach", str(copy)], check=True)
        env = {**os.environ, **here.lay_out(RunSpec("claude", "x", copy))}
        (copy / "new.txt").write_text("x")

        def git(*args):
            return subprocess.run(["git", *args], cwd=copy, env=env, capture_output=True, text=True)
        self.assertEqual(git("status", "--short").stdout, "?? new.txt\n")
        self.assertEqual(git("remote").stdout, "")
        git("add", "-A")
        self.assertEqual(git("-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "-qm", "Mine").returncode, 0)
        self.assertNotIn("Mine", subprocess.run(["git", "-C", str(self.repo), "log", "--all", "--format=%s"], capture_output=True, text=True).stdout)
        here.sweep(here.beside(copy))
        self.assertFalse(here.beside(copy).exists())

    def test_allowing_everything_covers_edits_but_not_commands(self):
        asker = Asker()
        asker.careful = True

        def ask(tool, request):
            got = []
            waiting = threading.Thread(target=lambda: got.append(asker.ask(Event("approval_needed", {"id": request, "tool": tool, "input": {}}))))
            waiting.start()
            waiting.join(0.3)
            return waiting, got
        waiting, got = ask("Command", "1")
        asker.answer("1", Decision(True), True)
        waiting.join()
        waiting, got = ask("Edit", "2")
        self.assertEqual(got, [])  # a yes to a command never became a yes to everything
        asker.answer("2", Decision(True), True)
        waiting.join()
        self.assertTrue(ask("Edit", "3")[1][0].allow)
        waiting, got = ask("Bash", "4")
        self.assertEqual(got, [])
        asker.give_up()
        waiting.join()

    def test_codex_leaves_your_own_tools_out(self):
        app = self.app()
        ended, _ = self.go(app, "codex", "edit")
        args = " ".join(self.noted("codex")["args"])
        for off in ("mcp_servers.mine.enabled=false", "features.plugins=false", "features.computer_use=false", "features.hooks=false", "network_access=false", 'trust_level="untrusted"', json.dumps(str(self.repo)), json.dumps(str(self.home / "workspaces"))[:-1]):
            self.assertIn(off, args)
        self.assertEqual(self.sent("codex", "thread/start")[0]["sandbox"], "workspace-write")
        app.get("reject", workspace=ended["workspace"])
        self.assertEqual(self.go(app, "codex", "own-tools")[0]["status"], "failed")
        self.assertEqual(self.sent("codex", "turn/start"), [])  # stopped before the prompt was sent
        self.go(app, "codex", "fails", write=False)
        self.assertEqual(self.sent("codex", "thread/start")[0]["sandbox"], "read-only")

    def test_codex_gets_its_lighter_sandbox_only_when_asked(self):
        app, lighter = self.app(), 'windows.sandbox="unelevated"'
        self.go(app, "codex", "fails")
        self.assertNotIn(lighter, self.noted("codex")["args"])
        self.go(app, "codex", "fails", light=True)
        self.assertIn(lighter, self.noted("codex")["args"])
        self.assertIn("network_access=false", " ".join(self.noted("codex")["args"]))
        self.assertIn("only for Codex", self.go(app, "claude", "fine", light=True)[0]["error"])
        self.assertIn("only for Codex", self.go(app, "codex", "fine", light=True, no_box=False)[0]["error"])

    def test_antigravity_is_told_and_your_settings_are_left_alone(self):
        app = self.app()
        self.go(app, "agy", "fine")
        said = self.sent("agy", "session/prompt")[0]["prompt"][-1]["text"]
        self.assertIn("don't search or open the web or start helper agents", said)
        self.assertEqual(app.get("state")["runs"][0]["prompt"], "Add hello")
        self.assertEqual(self.go(app, "agy", "search")[0]["status"], "failed")

    def test_skills_and_past_conversations_are_given_and_cleared_away(self):
        app = self.app()
        folder = self.top / "greet"
        folder.mkdir()
        (folder / "SKILL.md").write_text("---\nname: greet\ndescription: Says hello.\n---\nHi\n")
        app.get("add_skill", path=str(folder))
        self.go(app, "agy", "fine")
        laid = {}
        real = here.lay_out

        def watch(spec, more=None):
            laid.update(spec.skills)
            return real(spec, more)
        with patch.object(here, "lay_out", watch):
            self.go(app, "agy", "fine", abilities=["skills", "memory"])
        self.assertIn(".agents/skills/greet/SKILL.md", laid)
        self.assertIn(".agents/history/index.md", laid)
        said = self.sent("agy", "session/prompt")[0]["prompt"][-1]["text"]
        self.assertIn("- greet: Says hello.", said)
        self.assertIn("index.md", said)
        self.go(app, "claude", "fine", abilities=["skills", "memory"])
        self.assertIn(".extra", " ".join(self.noted("claude")["args"]))

    def test_a_follow_up_stays_where_it_began(self):
        app = self.app()
        ended, _ = self.go(app, "claude", "edit")
        ended, _ = self.go(app, "claude", "fine", project=None, into=ended["workspace"], no_box=False)
        self.assertEqual(ended["status"], "done")
        self.assertTrue(app.get("state")["runs"][0]["here"])

    def test_connected_tools_go_through_the_gate(self):
        app = self.app()
        app.get("add_tools", name="notes", where=f'"{sys.executable}" "{TESTS / "fake_tools.py"}" "{self.top / "tools.json"}"')
        app.get("choose_tools", project=self.project, name="notes", on=True)
        self.go(app, "claude", "fine", abilities=["tools"])
        given = self.noted("claude")["args"]
        server = json.loads(given[given.index("--mcp-config") + 1])["mcpServers"]["tools"]
        self.assertTrue(server["url"].startswith("http://127.0.0.1:"))
        self.assertEqual(server["headers"]["Authorization"], "Bearer ${EZHX_TOOLS_KEY}")  # the key itself isn't in the command
        self.go(app, "codex", "fails", abilities=["tools"])
        self.assertIn('bearer_token_env_var="EZHX_TOOLS_KEY"', " ".join(self.noted("codex")["args"]))
        self.go(app, "agy", "fine", abilities=["tools"])
        self.assertTrue(self.sent("agy", "session/new")[0]["mcpServers"][0]["headers"][0]["value"].startswith("Bearer "))

    def test_the_local_model_stays_in_its_box(self):
        self.assertIn("only in its box", self.go(self.app(), "local", "fine")[0]["error"])

    def test_paths_on_this_computer(self):
        copy, given = self.top / "copy", self.top / "copy.extra" / ".agents"
        given.mkdir(parents=True)
        (copy / "src").mkdir(parents=True)
        spec = RunSpec("agy", "x", copy, given=str(given))
        for name in ("src/a.py", str(copy / "a.py"), (copy / "a b.py").as_uri(), *([f"/{(copy / 'a.py').as_posix()}"] if os.name == "nt" else [])):
            self.assertIsNotNone(inside(spec, name), name)
        for name in ("../other", str(self.top / "copy2" / "a"), ".git", ".GIT/config", str(copy) + "/../x", str(given / "a")):
            self.assertIsNone(inside(spec, name), name)
        self.assertTrue(handed(spec, str(given / "skills/a/SKILL.md")))
        self.assertFalse(handed(spec, str(given / "../run.git/config")))
        self.assertFalse(handed(RunSpec("agy", "x", copy), str(given / "a")))

    def test_codex_quotes_dotted_mcp_server_names(self):
        self.assertEqual(here.HereCodex._toml_key("mine"), "mine")
        self.assertEqual(here.HereCodex._toml_key("my-tool_1"), "my-tool_1")
        self.assertEqual(here.HereCodex._toml_key("my.server"), '"my.server"')
        self.assertEqual(here.HereCodex._toml_key("my server"), '"my server"')


if __name__ == "__main__":
    unittest.main()
