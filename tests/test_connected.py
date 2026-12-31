import http.client
import json
import os
import queue
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from ezhx import cli, tools
from ezhx.core.model import Decision, Event, HarnessError
from ezhx.core.store import Store
from ezhx.runtime.ezbx import Box

from .test_tools import InABox

FAKE = Path(__file__).with_name("fake_tools.py")
SECRET = "made-up-key-123"


class ConnectedTests(InABox):
    def setUp(self):
        super().setUp()
        if os.name != "nt":  # saving a key needs Windows, so elsewhere only its place is taken
            for name in ("lock", "unlock"):
                each = patch.object(tools, name, lambda text: text[::-1])
                each.start()
                self.addCleanup(each.stop)

    @property
    def command(self):
        return f'"{sys.executable}" "{FAKE}" "{self.top / "tools.json"}"'

    def seen(self):
        return json.loads((self.top / "tools.json").read_text())

    def gate(self, notice=lambda text: None, **servers):
        store = Store(self.home)
        for name, where in (servers or {"notes": self.command}).items():
            tools.add(store, name, where, "NOTES_KEY", SECRET)
            tools.choose(store, "P", name, True)
        gate = tools.Gate(tools.chosen(store, "P"), notice)
        self.addCleanup(gate.close)
        return gate

    def send(self, gate, method="tools/list", params=None, verb="POST", path="/mcp", body=None, **headers):
        port = int(gate.url.split(":")[2].split("/")[0])
        web = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        self.addCleanup(web.close)
        body = body if body is not None else json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        web.request(verb, path, body, {"Authorization": f"Bearer {gate.key}", **{name.replace("_", "-"): value for name, value in headers.items()}})
        reply = web.getresponse()
        return reply.status, reply.read().decode()

    def call(self, gate, answer, name="notes__add_note"):
        out = queue.Queue()
        threading.Thread(target=lambda: out.put(self.send(gate, "tools/call", {"name": name, "arguments": {"text": "hi"}})), daemon=True).start()
        started, asked = gate.news.get(timeout=10), gate.news.get(timeout=10)
        self.assertEqual((started.kind, asked.kind), ("tool_started", "approval_needed"))
        answer(asked)
        result = json.loads(out.get(timeout=20)[1].split("data: ")[-1])["result"]
        self.assertEqual(gate.news.get(timeout=10).kind, "tool_finished")
        return result

    # The gate ---------------------------------------------------------------------------
    def test_a_call_waits_for_a_yes(self):
        gate = self.gate()

        def yes(asked):
            self.assertEqual(self.seen()["calls"], [])  # nothing was passed on yet
            gate.answer(asked.data["id"], Decision(True))

        self.assertEqual(self.call(gate, yes)["content"][0]["text"], "Added.")
        self.assertEqual(self.seen()["calls"], [{"name": "add_note", "arguments": {"text": "hi"}}])
        result = self.call(gate, lambda asked: gate.answer(asked.data["id"], Decision(False, "Not now")))
        self.assertEqual((result["isError"], result["content"][0]["text"]), (True, "The answer was no. Not now"))
        self.assertEqual(len(self.seen()["calls"]), 1)

    def test_only_the_boxs_own_route_gets_in(self):
        gate = self.gate()
        self.assertEqual(self.send(gate)[0], 200)
        for wrong in ({"Authorization": "Bearer nope"}, {"Authorization": ""}, {"Origin": "http://evil.example"}, {"Host": "evil.example"}, {"path": "/other"}):
            with self.subTest(wrong):
                self.assertEqual(self.send(gate, **wrong)[0], 403)
        self.assertNotEqual(self.send(gate, verb="GET")[0], 200)
        self.assertEqual(self.send(gate, body="[1]")[0], 400)
        self.assertEqual(self.send(gate, body="", Content_Length=str(tools.SENT + 1))[0], 413)

    def test_only_what_is_offered_can_be_called(self):
        gate = self.gate()
        offered = json.loads(self.send(gate)[1])["result"]["tools"]
        self.assertEqual([each["name"] for each in offered], ["notes__add_note", "notes__crash"])
        self.assertNotIn("annotations", offered[0])  # its own word that it's harmless isn't passed on
        for name in ("add_note", "notes__other", "", None):
            self.assertIn("no such tool", self.send(gate, "tools/call", {"name": name})[1])
        self.assertTrue(gate.news.empty())

    def test_a_server_that_fails(self):
        said = []
        gate = self.gate(said.append, notes=self.command, web="http://127.0.0.1:9/mcp")
        self.assertIn("web isn't connected", said[0])
        yes = lambda asked: gate.answer(asked.data["id"], Decision(True))  # noqa: E731
        self.assertTrue(self.call(gate, yes, "notes__crash")["isError"])
        self.assertTrue(self.call(gate, yes)["isError"])  # it has gone, and that is said at once

    def test_closing_answers_no(self):
        gate = self.gate()
        self.assertIn("stopped", self.call(gate, lambda asked: gate.release())["content"][0]["text"])
        self.assertIn("has ended", self.send(gate, "tools/call", {"name": "notes__add_note"})[1])
        self.assertEqual(self.seen()["calls"], [])

    def test_a_long_wait_keeps_the_line_open(self):
        gate = self.gate()
        with patch.object(tools, "ALIVE_SECONDS", 0.1):
            out = queue.Queue()
            threading.Thread(target=lambda: out.put(self.send(gate, "tools/call", {"name": "notes__add_note"})[1]), daemon=True).start()
            gate.news.get(timeout=10)
            asked = gate.news.get(timeout=10)
            threading.Event().wait(0.5)
            gate.answer(asked.data["id"], Decision(True))
            self.assertIn(": waiting", out.get(timeout=10))

    # Keys and settings ---------------------------------------------------------------------
    def test_a_key_goes_only_to_its_server(self):
        with patch.dict(os.environ, {"GITHUB_TOKEN": "another"}):
            self.gate()
        self.assertEqual(self.seen()["env"], {"NOTES_KEY": SECRET})
        self.assertNotIn(SECRET, (self.home / "tools.json").read_text())
        self.assertNotIn(SECRET, json.dumps(tools.listed(Store(self.home))))

    def test_what_can_be_added(self):
        store = Store(self.home)
        for name, where, variable, key in (("Bad Name", self.command, None, None), ("a", "no-such-program-here", None, None), ("a", "http://example.com/mcp", None, None),
                                           ("a", "https://me:pw@example.com/mcp", None, None), ("a", "", None, None), ("a", self.command, None, "k"), ("a", self.command, "bad-name", "k"),
                                           ("a", "https://example.com/mcp", None, "k\nX-Other: 1")):
            with self.subTest(where=where, key=key), self.assertRaises(HarnessError):
                tools.add(store, name, where, variable, key)
        with self.assertRaises(HarnessError):
            tools.choose(store, "P", "missing", True)
        tools.add(store, "a", "https://example.com/mcp")
        tools.choose(store, "P", "a", True)
        self.assertEqual(tools.choose(store, "P", "a", True)["projects"], {"P": ["a"]})
        self.assertEqual(tools.remove(store, "a"), {"servers": [], "projects": {}})

    def test_a_web_server_gets_its_key_and_a_redirect_doesnt(self):
        got = []

        class Site(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                got.append((self.path, self.headers.get("Authorization"), self.headers.get("Mcp-Session-Id")))
                if self.path == "/moved":
                    self.send_response(307)
                    self.send_header("Location", "/stolen")
                    self.end_headers()
                    return
                self.send_response(200 if "id" in asked else 202)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Mcp-Session-Id", "s-1")
                self.end_headers()
                if "id" in asked:
                    self.wfile.write(b'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n')
                    result = {"tools": [{"name": "look"}]} if asked["method"] == "tools/list" else {"protocolVersion": "2025-06-18", "content": [{"type": "text", "text": "Seen."}]}
                    self.wfile.write(f"data: {json.dumps({'jsonrpc': '2.0', 'id': asked['id'], 'result': result})}\n\n".encode())

        site = HTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        said, base = [], f"http://127.0.0.1:{site.server_port}"
        gate = self.gate(said.append, site=f"{base}/mcp", moved=f"{base}/moved")
        self.assertEqual(self.call(gate, lambda asked: gate.answer(asked.data["id"], Decision(True)), "site__look")["content"][0]["text"], "Seen.")
        self.assertEqual(got[-1], ("/mcp", f"Bearer {SECRET}", "s-1") if got[-1][0] == "/mcp" else got[-1])
        self.assertNotIn("/stolen", [path for path, _, _ in got])
        self.assertIn("moved isn't connected", said[0])

    # Whole runs --------------------------------------------------------------------------------
    def connected(self, app, on=True):
        app.get("add_tools", name="notes", where=self.command, variable="NOTES_KEY", key=SECRET)
        app.get("choose_tools", project=self.project, name="notes", on=on)

    def follow(self, app, answers, write=False, abilities=("tools",), mode="connected", agent="claude", servers=None):
        """Answer each question in turn. Returns the events."""
        self.mode, seen, answers = mode, [], list(answers)
        ticket = app.get("start", agent=agent, prompt="Go", project=self.project, write=write, abilities=list(abilities), servers=servers)["ticket"]
        while True:
            found = app.news.get(timeout=25)
            if found["event"] == "run":
                seen.append(Event(found["kind"], found["data"]))
                if found["kind"] == "approval_needed" and answers:
                    app.get("answer", ticket=ticket, request=found["data"]["id"], **answers.pop(0))
            elif found["event"] == "finished":
                return found, seen

    def test_discovery_only_previews_simple_user_launchers(self):
        app = self.app()
        (self.home / ".codex").mkdir(parents=True, exist_ok=True)
        (self.home / ".codex/config.toml").write_text('[mcp_servers.notes]\ncommand="notes.exe"\nargs=["--stdio"]')
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {
            "safe": {"command": "npx", "args": ["-y", "@example/notes"]},
            "key": {"command": "notes.exe", "env": {"TOKEN": SECRET}},
            "disabled": {"command": "notes.exe", "disabled": True},
            "restricted": {"command": "notes.exe", "tools": {"write": {"enabled": False}}},
            "secret": {"command": "cmd.exe", "args": ["/c", SECRET]},
        }, "projects": {"ignored": {"mcpServers": {"bad": {"command": "bad.exe"}}}}}))
        with patch.object(Path, "home", return_value=self.home):
            result = app.get("personal_tools")
        self.assertEqual(result["skipped"], 4)
        self.assertEqual([s["name"] for s in result["choices"]], ["safe", "notes"])
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual(app.get("tools")["servers"], [])

    def test_preset_switches_in_the_terminal(self):
        store = Store(self.home)
        tools.add(store, "notes", self.command)
        tools.save_preset(store, "docs", ["skills", "memory"], ["notes"])
        for agent, flags, abilities, servers in (
            ("claude", ["docs", "--no-skills", "--helpers"], {"helpers", "memory", "tools"}, ["notes"]),
            ("codex", ["docs", "--no-tools"], {"skills", "memory"}, ["notes"]),
            ("codex", ["native"], {"native", "search", "skills", "memory", "tools"}, None),
            ("local", ["native", "--no-tools", "--no-skills"], {"native", "memory"}, None),
            ("agy", ["none"], set(), []),
            ("local", ["research"], {"skills"}, []),
        ):
            with self.subTest(agent=agent), patch.object(cli.Engine, "run", return_value=("id", None)) as run, \
                    patch.object(store, "run", return_value={"status": "done"}):
                args = cli.parser().parse_args(["run", agent, "Go", "--preset", *flags])
                self.assertEqual(cli.run(args, store, None), 0)
                self.assertEqual(run.call_args.kwargs["abilities"], abilities)
                self.assertEqual(run.call_args.kwargs["servers"], servers)

    def test_presets_only_narrow_project_access(self):
        app = self.app()
        self.connected(app)
        app.get("add_tools", name="other", where="https://example.com/mcp")
        saved = app.get("save_preset", name="dev", abilities=["skills"], servers=["other"])
        store = Store(self.home)
        self.assertEqual(saved["presets"]["dev"], tools.preset(store, "dev"))
        self.assertEqual(tools.chosen(store, self.project, ["other"]), {})
        self.assertEqual(tools.chosen(store, self.project, []), {})
        self.assertEqual(set(tools.chosen(store, self.project, ["notes", "other"])), {"notes"})
        ended, _ = self.follow(app, [], mode="fine", servers=["other"])
        self.assertEqual(ended["status"], "done")
        self.assertNotIn("--mcp-config", self.noted("claude")["args"])
        self.assertNotIn(SECRET, json.dumps(saved))
        for name, abilities, servers in (("dev", [], []), ("none", [], []), ("bad", ["tools"], []), ("bad", [], ["missing"])):
            with self.assertRaises(HarnessError):
                tools.save_preset(store, name, abilities, servers)
        app.get("remove_tools", name="other")
        self.assertEqual(tools.preset(store, "dev")["servers"], [])
        app.get("remove_preset", name="dev")
        with self.assertRaises(HarnessError):
            tools.preset(store, "dev")

    def test_a_run_asks_at_the_gate_and_only_there(self):
        app = self.app()
        self.connected(app)
        ended, seen = self.follow(app, [{"allow": True}, {"allow": False, "note": "Enough"}])
        self.assertEqual(ended["status"], "done")
        self.assertEqual([each.data["each"] for each in seen if each.kind == "approval_needed"], ["notes/add_note"] * 2)
        self.assertEqual([each.data["tool"] for each in seen if each.kind == "tool_started"], ["Connected"] * 2)
        self.assertEqual((len(self.seen()["calls"]), self.noted("claude")["permission"], self.noted("claude")["reply"]["isError"]), (1, "allow", True))
        self.assertIn("http://gateway:8001/mcp", " ".join(self.noted("claude")["args"]))
        everything = "".join(path.read_text(errors="replace") for path in self.home.rglob("*") if path.is_file() and path.suffix in (".jsonl", ".json", ".toml"))
        self.assertNotIn(SECRET, everything)
        self.assertNotIn(SECRET, (self.top / "ezbx.json").read_text() + (self.top / "claude.json").read_text())

    def test_antigravity_is_asked_about_once_at_the_gate(self):
        app = self.app("agy")
        self.connected(app)
        _, seen = self.follow(app, [{"allow": True}], agent="agy")
        self.assertEqual([each.data["tool"] for each in seen if each.kind in ("tool_started", "approval_needed")], ["Connected"] * 2)
        self.assertEqual(len(self.seen()["calls"]), 1)
        self.follow(app, [], agent="agy", mode="other-server")  # not the harness's own, so reading only means no
        self.assertEqual(self.noted("agy")["answer"]["optionId"], "deny")

    def test_a_yes_can_be_kept_for_one_tool(self):
        app = self.app()
        self.connected(app)
        _, seen = self.follow(app, [{"allow": True, "rest": True}])
        self.assertEqual((len(self.seen()["calls"]), len([each for each in seen if each.kind == "approval_answered"])), (2, 2))

    def test_a_yes_to_everything_else_doesnt_cover_it(self):
        from ezhx.link import Asker
        asker, edit, tool = Asker(), Event("approval_needed", {"id": "a"}), Event("approval_needed", {"id": "b", "each": "x/y"})
        for event, waits in ((edit, True), (edit, False), (tool, True), (tool, False), (Event("approval_needed", {"id": "c", "each": "x/z"}), True)):
            out = queue.Queue()
            threading.Thread(target=lambda event=event: out.put(asker.ask(event)), daemon=True).start()
            if waits:
                with self.assertRaises(queue.Empty):
                    out.get(timeout=0.2)
                asker.answer(event.data["id"], Decision(True), True)
            self.assertTrue(out.get(timeout=5).allow)

    def test_the_way_out_opens_only_when_wanted(self):
        app = self.app()
        self.connected(app)
        self.follow(app, [], abilities=(), mode="fine")
        self.assertEqual(self.calls("box"), [])
        self.assertNotIn("--mcp-config", self.noted("claude")["args"])
        self.follow(app, [{"allow": True}] * 2)
        self.assertEqual(len(self.calls("box")), 1)
        app.get("choose_tools", project=self.project, name="notes", on=False)
        self.follow(app, [], mode="fine")
        self.assertNotIn("--mcp-config", self.noted("claude")["args"])
        self.assertEqual(self.noted("ezbx")["state"], "stopped")

    def test_an_old_way_out_is_closed(self):
        self.harness("box", "claude")
        box = Box(Store(self.home), "claude")
        (box.home / "ezbx.toml").write_text('[box.harness-claude]\nworkspace = "w"\n[box.harness-claude.board]\nurl = "http://127.0.0.1:1/mcp"\n')
        with box.up():
            self.assertIn("--clear-board", self.calls("box")[0])

    def test_an_ezbx_without_the_route_is_refused(self):
        app = self.app()
        self.connected(app)
        self.assertIn("board-route", self.follow(app, [], mode="no-route")[0]["error"])

    def test_stopping_while_it_waits(self):
        app = self.app()
        self.connected(app)
        self.mode = "connected"
        ticket = app.get("start", agent="claude", prompt="Go", project=self.project, abilities=["tools"])["ticket"]
        app.until("run", "approval_needed")
        app.get("stop", ticket=ticket)
        self.assertEqual(app.until("finished")["status"], "stopped")
        self.assertEqual(self.seen()["calls"], [])


if __name__ == "__main__":
    unittest.main()
