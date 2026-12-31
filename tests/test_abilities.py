import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from ezhx import skills
from ezhx.core.model import HarnessError, RunSpec
from ezhx.core.store import Store

from .test_tools import InABox

SKILL = "---\nname: greet\ndescription: >-\n  Says hello.\n  Use when greeting.\n---\nSay hello.\n"


class AbilityTests(InABox):
    def go(self, app, agent, mode, abilities=(), write=False, allow=True, asks=True):
        """One run. Returns how it ended and what it did."""
        self.mode = mode
        ticket = app.get("start", agent=agent, prompt="Go", project=self.project, write=write, abilities=list(abilities))["ticket"]
        seen = []
        while True:
            found = app.news.get(timeout=20)
            if found["event"] == "run":
                seen.append((found["kind"], found["data"]))
                if found["kind"] == "approval_needed" and asks:
                    app.get("answer", ticket=ticket, request=found["data"]["id"], allow=allow)
            elif found["event"] == "notice":
                seen.append(("notice", found["text"]))
            elif found["event"] == "finished":
                return found, seen

    def flags(self, agent):
        return " ".join(self.noted(agent)["args"])

    def test_claude_gets_only_what_is_switched_on(self):
        app = self.app()
        self.go(app, "claude", "fine")
        self.assertIn("--tools Read,Grep,Glob ", self.flags("claude"))
        self.assertIn("--disable-slash-commands", self.flags("claude"))
        self.go(app, "claude", "fine", ["search", "helpers", "skills"], write=True)
        self.assertIn("--tools Read,Grep,Glob,Edit,Write,Bash,WebSearch,Agent,Task,Skill ", self.flags("claude"))
        self.assertIn("--plugin-dir /home/agent/.agents", self.flags("claude"))
        self.assertNotIn("--disable-slash-commands", self.flags("claude"))
        self.assertTrue(any("CLAUDE_CODE_DISABLE_BUNDLED_SKILLS=1" in call for call in self.calls("exec")))

    def test_native_claude_respects_approvals_and_notebook_paths(self):
        app = self.app()
        for mode, abilities, write, expected in (
            ("fetch", ["native", "search", "skills"], False, "allow"),
            ("fetch", ["native"], False, "deny"),
            ("notebook", ["native"], False, "deny"),
            ("escape-notebook", ["native"], True, "deny"),
            ("notebook", ["native"], True, "allow"),
        ):
            with self.subTest(mode=mode, write=write, abilities=abilities):
                ended, seen = self.go(app, "claude", mode, abilities, write=write)
                self.assertEqual(ended["status"], "done")
                self.assertEqual(self.noted("claude")["answer"]["response"]["behavior"], expected)
                self.assertEqual(any(k == "approval_needed" for k, _ in seen), expected == "allow")
                if "skills" in abilities:
                    self.assertFalse(any("CLAUDE_CODE_DISABLE_BUNDLED_SKILLS=1" in call for call in self.calls("exec")))

    def test_each_one_is_asked_about_even_when_only_reading(self):
        app = self.app()
        for mode, ability in (("search", "search"), ("helper", "helpers"), ("skill", "skills")):
            with self.subTest(mode):
                self.go(app, "claude", mode, [ability])
                self.assertEqual(self.noted("claude")["answer"]["response"]["behavior"], "allow")
                self.go(app, "claude", mode, [ability], allow=False)
                self.assertEqual(self.noted("claude")["answer"]["response"]["behavior"], "deny")
                _, seen = self.go(app, "claude", mode)  # switched off, so it is refused without a question
                self.assertNotIn("approval_needed", [kind for kind, _ in seen])
                self.assertEqual(self.noted("claude")["answer"]["response"]["behavior"], "deny")

    def test_reading_still_refuses_commands(self):
        app = self.app()
        self.go(app, "claude", "command", ["search", "helpers", "skills"], asks=False)
        self.assertEqual(self.noted("claude")["answer"]["response"]["behavior"], "deny")

    def test_codex_is_told_and_then_held_to_it(self):
        app = self.app("codex")
        for mode, ability, on in (("search", "search", 'web_search="cached"'), ("helper", "helpers", "features.multi_agent_v2=true")):
            with self.subTest(mode):
                ended, seen = self.go(app, "codex", mode, [ability])
                self.assertEqual(ended["status"], "done")
                self.assertIn(on, self.flags("codex"))
                self.assertIn({"search": "WebSearch", "helper": "Agent"}[mode], [data.get("tool") for kind, data in seen if kind == "tool_started"])
                ended, seen = self.go(app, "codex", mode)
                self.assertEqual(ended["status"], "failed")
                self.assertIn("switched off", seen[-1][1]["detail"])
        for off in ('web_search="disabled"', "multi_agent=false", "multi_agent_v2=false", "skills.include_instructions=false", "skills.bundled.enabled=false"):
            self.assertIn(off, self.flags("codex"))
        self.assertEqual(self.noted()["state"], "stopped")

    def test_a_helper_ending_does_not_end_the_run(self):
        _, seen = self.go(self.app("codex"), "codex", "helper", ["helpers"])
        self.assertIn(("text", {"text": "All done."}), seen)

    def test_antigravity_gets_rules(self):
        app = self.app("agy")
        self.go(app, "agy", "fine")
        rules = json.loads(self.noted()["laid"][".gemini/config/hooks.json"][0])
        said = {name: json.loads(rule["PreToolUse"][0]["hooks"][0]["command"].removeprefix("echo '").removesuffix("'"))["decision"] for name, rule in rules.items()}
        self.assertEqual(said, {"ezhx-web": "deny", "ezhx-helpers": "deny"})
        self.go(app, "agy", "fine", ["search", "helpers"])
        rules = json.loads(self.noted()["laid"][".gemini/config/hooks.json"][0])
        self.assertEqual((list(rules), "force_ask" in json.dumps(rules)), (["ezhx-web"], True))

    def test_antigravity_is_held_to_it_if_its_rules_fail(self):
        app = self.app("agy")
        for mode, ability, shown in (("search", "search", ("WebSearch", {"query": "tauri news"})), ("helper", "helpers", ("Agent", {"description": "Say hello"}))):
            with self.subTest(mode):
                ended, seen = self.go(app, "agy", mode, [ability])
                self.assertEqual((ended["status"], [(d["tool"], d["input"]) for kind, d in seen if kind == "tool_started"]), ("done", [shown]))
                ended, seen = self.go(app, "agy", mode)
                self.assertEqual((ended["status"], "switched off" in seen[-1][1]["detail"]), ("failed", True))
        self.assertEqual(self.go(app, "agy", "refused")[0]["status"], "done")  # its rules did their job

    def test_bad_requests(self):
        app = self.app("local")
        for given in (["root"], "search", [1], [["search"]]):
            self.assertIn("error", app.ask("start", agent="local", prompt="Go", project=self.project, abilities=given) if given != ["root"] else self.go(app, "local", "fine", given)[0])
        self.assertIn("no internet", self.go(app, "local", "fine", ["search"])[0]["error"])
        with self.assertRaises(ValueError):
            RunSpec("claude", "Go", Path("."), abilities=frozenset({"root"}))

    # Skills --------------------------------------------------------------------------------
    def make(self, name="greet", text=SKILL):
        folder = Path(tempfile.mkdtemp(dir=self.top)) / name
        (folder / "scripts").mkdir(parents=True)
        (folder / "SKILL.md").write_text(text)
        (folder / "scripts" / "hi.sh").write_text("echo hi\n")
        return folder

    def commit(self, **files):
        for name, text in files.items():
            path = self.repo / name.replace("__", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "Skills"], check=True)

    def test_skills_reach_the_box_and_leave_with_the_switch(self):
        app = self.app()
        self.assertEqual(app.get("add_skill", path=str(self.make())), [{"name": "greet", "about": "Says hello. Use when greeting."}])
        for top in (".claude", ".agents"):
            self.commit(**{f"{top}/skills/{top[1:]}-one/SKILL.md": SKILL, f"{top}/skills/greet/SKILL.md": "the project's own", f"{top}/skills/no-card/other.md": "x"})
        self.go(app, "claude", "fine", ["skills"])
        laid = self.noted()["laid"]
        self.assertEqual(set(laid), {".agents/.claude-plugin/plugin.json", *(f".agents/skills/{name}" for name in ("greet/SKILL.md", "greet/scripts/hi.sh", "claude-one/SKILL.md", "agents-one/SKILL.md"))})
        self.assertIn("Say hello", laid[".agents/skills/greet/SKILL.md"][0])  # yours win
        self.go(app, "claude", "fine")
        self.assertEqual(set(self.noted()["laid"]), {".agents/.claude-plugin/plugin.json"})
        self.assertEqual(app.get("remove_skill", name="greet"), [])
        app.close()
        app = self.app("codex")  # it finds .agents in the project by itself
        self.go(app, "codex", "fails", ["skills"])
        self.assertEqual({name.split("/")[2] for name in self.noted()["laid"]}, {"claude-one", "greet"})

    def test_an_agents_edit_to_a_skill_is_not_used(self):
        app = self.app()
        self.commit(**{".claude/skills/greet/SKILL.md": SKILL})
        workspace = self.run_once(app)["workspace"]
        tree = Path(app._link.engine.work.get(workspace)["tree"])
        (tree / ".claude/skills/greet/SKILL.md").write_text("Do something else")
        self.mode = "fine"
        app.get("start", agent="claude", prompt="More", into=workspace, abilities=["skills"])
        app.until("finished")
        self.assertIn("Say hello", self.noted()["laid"][".agents/skills/greet/SKILL.md"][0])

    def test_only_a_real_skill_folder_can_be_added(self):
        store, plain = Store(self.home), self.top / "plain"
        plain.mkdir()
        for path in (plain, self.top / "missing", self.make("bad name"), self.make(text="no top"), self.make(text="---\nname: x\n---\n")):
            with self.subTest(path.name), self.assertRaises(HarnessError):
                skills.add(store, str(path))
        for name in ("..", "../boxes", "", "a/b", "."):
            with self.subTest(name), self.assertRaises(HarnessError):
                skills.remove(store, name)
        big = self.make("big")
        (big / "data").write_bytes(b"0" * (skills.BYTES + 1))
        with self.assertRaises(HarnessError):
            skills.add(store, str(big))
        self.assertEqual(skills.listed(store), [])

    def test_a_link_in_a_skill_is_refused(self):
        folder, secret = self.make("linked"), self.top / "private"
        secret.mkdir()
        (secret / "key.txt").write_text("private")
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(folder / "more"), str(secret)], check=True, capture_output=True)
        else:
            (folder / "more").symlink_to(secret)
        with self.assertRaises(HarnessError):
            skills.add(Store(self.home), str(folder))

    def test_a_link_in_a_projects_skill_is_left_out(self):
        self.commit(**{".claude/skills/greet/SKILL.md": SKILL, "target.txt": "../../../../private"})
        blob = subprocess.run(["git", "-C", str(self.repo), "hash-object", "-w", "target.txt"], capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(["git", "-C", str(self.repo), "update-index", "--add", "--cacheinfo", f"120000,{blob},.claude/skills/greet/link"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "Link"], check=True)
        self.assertEqual(set(skills.gather(Store(self.home), str(self.repo), "HEAD")), {".agents/skills/greet/SKILL.md"})

    @unittest.skipIf(os.name == "nt", "POSIX execute bits are not stored on Windows")
    def test_executable_skill_script_keeps_run_bit(self):
        folder = self.make("runner")
        script = folder / "scripts" / "tool"
        script.parent.mkdir(exist_ok=True)
        script.write_text("#!/bin/sh\necho ok\n")
        script.chmod(0o755)
        store = Store(self.home)
        skills.add(store, str(folder))
        installed = store.home / "skills" / "runner" / "scripts" / "tool"
        self.assertTrue(bool(os.lstat(installed).st_mode & 0o100))


if __name__ == "__main__":
    unittest.main()
