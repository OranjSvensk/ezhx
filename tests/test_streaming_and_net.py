"""Tests for ephemeral live token streaming, live usage updates, secret safety, and ezbx network controls."""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ezhx.core import runner
from ezhx.core.model import Event, HarnessError, RunSpec
from ezhx.core.store import Store
from ezhx.link import Link
from ezhx.providers.agy import AgySession
from ezhx.providers.claude import ClaudeSession
from ezhx.providers.codex import CodexSession
from ezhx.providers.common import LiveText
from ezhx.runtime import ezbx
from ezhx.runtime.ezbx import Box, GatewayWatch

from .fake import FakeApprover, FakeSession

FAKE_EZBX = Path(__file__).with_name("fake_ezbx.py")


class FakeProcess:
    def __init__(self, lines):
        self._lines = [json.dumps(line) for line in lines]
        self.sent = []

    def send(self, line):
        self.sent.append(json.loads(line))

    def lines(self, seconds=None):
        yield from self._lines

    def last_error(self):
        return ""

    def stop(self):
        pass


class LiveStreamingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name)
        self.store = Store(self.top / "home")

    def test_live_text_redacts_split_secrets(self):
        stream = LiveText()
        first = stream.add("token: ghp_")
        self.assertEqual(first.kind, "text_delta")
        second = stream.add("1234567890abcdef")
        self.assertEqual(second.data["text"], "token: [removed]")
        stream.reset()
        self.assertIsNone(stream.add(""))
        self.assertEqual(stream.add("fresh").data["text"], "fresh")
        # Long stream past sliding window still redacts secrets split across chunks.
        stream.reset()
        for _ in range(30):
            stream.add("hello world line of prose\n" * 3)
        stream.add("secret ghp_")
        last = stream.add("1234567890abcdef done")
        self.assertIn("secret [removed] done", last.data["text"])
        self.assertNotIn("1234567890abcdef", last.data["text"])

    def test_runner_does_not_persist_ephemeral_events(self):
        shown = []

        class StreamSession(FakeSession):
            def events(self):
                yield Event("text_delta", {"text": "Hel"})
                yield Event("text_delta", {"text": "Hello"})
                yield Event("usage_live", {"input_tokens": 10, "output_tokens": 2})
                yield Event("text", {"text": "Hello"})
                yield Event("usage", {"input_tokens": 10, "output_tokens": 3})
                yield Event("done")

        run_id = runner.run(self.store, RunSpec("claude", "Hi", self.top), lambda spec: StreamSession([]), FakeApprover(), show=shown.append)
        shown_kinds = [ev.kind for ev in shown]
        saved_kinds = [ev["kind"] for ev in self.store.events(run_id)]
        self.assertEqual(shown_kinds, ["prompt", "text_delta", "text_delta", "usage_live", "text", "usage", "done", "ended"])
        self.assertEqual(saved_kinds, ["prompt", "text", "usage", "done", "ended"])

    def test_claude_session_emits_partial_stream_events(self):
        proc = FakeProcess([
            {"type": "control_response", "response": {"subtype": "success", "response": {"account": {"subscriptionType": "pro"}}}},
            {"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "text"}}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi "}}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "there"}}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Hi there"}]}},
            {"type": "result", "subtype": "success", "is_error": False, "usage": {"input_tokens": 5, "output_tokens": 2}},
        ])
        session = ClaudeSession(proc, RunSpec("claude", "Say hi", self.top), set())
        events = list(session.events())
        self.assertEqual([(e.kind, e.data.get("text")) for e in events if e.kind in ("text_delta", "text")],
                         [("text_delta", "Hi "), ("text_delta", "Hi there"), ("text", "Hi there")])

    def test_codex_session_emits_deltas_and_live_usage(self):
        proc = FakeProcess([
            {"id": 1, "result": {}},
            {"id": 2, "result": {"account": {"type": "chatgpt", "planType": "plus"}}},
            {"id": 3, "result": {"approvalPolicy": "untrusted", "approvalsReviewer": "user", "thread": {"id": "th-1"}}},
            {"id": 4, "result": {"turn": {"id": "tu-1"}}},
            {"method": "item/agentMessage/delta", "params": {"delta": "Hello "}},
            {"method": "item/agentMessage/delta", "params": {"delta": "world"}},
            {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": {"total": {"inputTokens": 40, "outputTokens": 12, "cachedInputTokens": 8}}}},
            {"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "Hello world"}}},
            {"method": "turn/completed", "params": {"threadId": "th-1", "turn": {"status": "completed"}}},
        ])
        session = CodexSession(proc, RunSpec("codex", "Say hi", self.top))
        events = list(session.events())
        deltas = [e.data["text"] for e in events if e.kind == "text_delta"]
        live = [e.data for e in events if e.kind == "usage_live"]
        self.assertEqual(deltas, ["Hello ", "Hello world"])
        self.assertEqual(live, [{"input_tokens": 40, "output_tokens": 12, "cache_read_input_tokens": 8}])
        self.assertEqual([e.data["text"] for e in events if e.kind == "text"], ["Hello world"])

    def test_agy_session_emits_redacted_deltas_and_joined_text(self):
        proc = FakeProcess([
            {"id": 1, "result": {}},
            {"id": 2, "result": {"sessionId": "s1", "_meta": {"antigravity": {"tier": {"id": "free-1", "name": "Free"}}}}},
            {"id": 3, "result": {}},
            {"method": "session/update", "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "key: ghp_"}}}},
            {"method": "session/update", "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "1234567890abcdef"}}}},
            {"id": 4, "result": {"stopReason": "end_turn"}},
        ])
        session = AgySession(proc, RunSpec("agy", "Hi", self.top))
        events = list(session.events())
        deltas = [e.data["text"] for e in events if e.kind == "text_delta"]
        self.assertEqual(deltas[-1], "key: [removed]")
        self.assertEqual([e.data["text"] for e in events if e.kind == "text"], ["key: ghp_1234567890abcdef"])


class NetworkControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name)
        self.store = Store(self.top / "home")
        self.notes = self.top / "ezbx.json"
        self.mode = "plain"
        self.box = Box(self.store, "claude")

    def _program(self):
        import sys
        return [sys.executable, str(FAKE_EZBX), str(self.notes), self.mode]

    def _set_up_box(self):
        with patch.object(ezbx, "program", self._program):
            self.box.set_up()

    def test_net_status_stopped_and_running_with_controls(self):
        self._set_up_box()
        with patch.object(ezbx, "program", self._program):
            stopped = self.box.net_status()
            self.assertFalse(stopped["running"])
            self.assertTrue(stopped["gatewayEvents"])

            # Adding a host while stopped must still be reflected by net_status().
            after_stopped_allow = self.box.net_allow("pypi.org")
            self.assertFalse(after_stopped_allow["running"])
            self.assertIn("pypi.org", after_stopped_allow["allow"])
            after_stopped_remove = self.box.net_remove("pypi.org")
            self.assertNotIn("pypi.org", after_stopped_remove["allow"])

            # Simulate running box
            data = json.loads(self.notes.read_text())
            data["state"] = "running"
            self.notes.write_text(json.dumps(data))

            running = self.box.net_status()
            self.assertTrue(running["running"])
            self.assertEqual(running["recentlyBlocked"][0]["host"], "registry.npmjs.org")

            after_mode = self.box.net_mode("airgap")
            self.assertEqual(after_mode["networkMode"], "airgap")

            after_allow = self.box.net_allow("registry.npmjs.org")
            self.assertIn("registry.npmjs.org", after_allow["allow"])

            after_remove = self.box.net_remove("registry.npmjs.org")
            self.assertNotIn("registry.npmjs.org", after_remove["allow"])

    def test_net_validation_rejects_bad_modes_and_hosts(self):
        self._set_up_box()
        with patch.object(ezbx, "program", self._program):
            with self.assertRaises(HarnessError):
                self.box.net_mode("yolo")
            for bad in ("", "-flag", "foo bar", "evil.com;rm", "https://evil.com/path"):
                with self.subTest(bad=bad), self.assertRaises(HarnessError):
                    self.box.net_allow(bad)

    def test_gateway_watch_deduplicates_and_checks_feature(self):
        self._set_up_box()
        seen, done = [], threading.Event()
        ended_with = []
        with patch.object(ezbx, "program", self._program):
            watch = GatewayWatch(self.box, seen.append, lambda problem: (ended_with.append(problem), done.set()))
            watch.start()
            self.assertTrue(done.wait(timeout=5))
            watch.close()
        self.assertEqual([ev["id"] for ev in seen], ["e1", "e2"])
        self.assertEqual(ended_with, [""])

        # Heavy stderr output must not deadlock the event stream.
        self.mode = "loud-stderr"
        seen2, done2 = [], threading.Event()
        with patch.object(ezbx, "program", self._program):
            watch = GatewayWatch(self.box, seen2.append, lambda _: done2.set())
            watch.start()
            self.assertTrue(done2.wait(timeout=5))
            watch.close()
        self.assertEqual([ev["id"] for ev in seen2], ["e1", "e2"])

        self.mode = "no-gateway-events"
        with patch.object(ezbx, "program", self._program), self.assertRaises(HarnessError):
            GatewayWatch(self.box, lambda _: None, lambda _: None).start()

    def test_link_net_rpcs_and_cleanup(self):
        self._set_up_box()
        sent, done = [], threading.Event()

        class Sink:
            def write(self, text):
                msg = json.loads(text)
                sent.append(msg)
                if msg.get("event") == "network-closed":
                    done.set()

            def flush(self):
                pass

        link = Link(self.store, iter(()), Sink())
        with patch.object(ezbx, "program", self._program):
            self.assertEqual(link.do_net_status("claude")["box"], "claude")
            self.assertEqual(link.do_net_watch("claude"), {"watching": "claude"})
            self.assertTrue(done.wait(timeout=5))
            link.do_net_unwatch("claude")
            link.close()
        net_events = [m["record"]["id"] for m in sent if m.get("event") == "network"]
        self.assertEqual(net_events, ["e1", "e2"])
