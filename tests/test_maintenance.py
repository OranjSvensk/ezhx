import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ezhx import cli, maintenance
from ezhx.core.model import HarnessError
from ezhx.core.store import Store, put
from ezhx.process import is_desktop_bundled
from ezhx.providers import here
from ezhx.runtime import ezbx

FAKE = Path(__file__).with_name("fake_ezbx.py")


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.home = self.top / "home"
        self.store = Store(self.home)
        self.fake = [sys.executable, str(FAKE), str(self.top / "ezbx.json"), "fine"]

    def _patch_env(self):
        return patch.dict(os.environ, {"EZHX_HOME": str(self.home)}, clear=False)

    def test_desktop_bundled_executables_are_excluded(self):
        self.assertTrue(is_desktop_bundled("codex", r"C:\Users\Example\AppData\Local\Microsoft\WindowsApps\OpenAI.Codex_abc\codex.exe"))
        self.assertTrue(is_desktop_bundled("claude", r"C:\Users\Example\AppData\Local\AnthropicClaude\claude.exe"))
        self.assertTrue(is_desktop_bundled("agy", r"C:\Users\Example\AppData\Local\Programs\antigravity\Antigravity.exe"))
        self.assertFalse(is_desktop_bundled("codex", r"C:\Users\Example\.ezhx\cli\codex\codex.exe"))
        self.assertFalse(is_desktop_bundled("claude", r"C:\Users\Example\.ezhx\cli\claude\claude.exe"))
        self.assertFalse(is_desktop_bundled("agy", r"C:\Users\Example\.ezhx\cli\agy\agy.exe"))

    def test_inventory_distinguishes_ezbx_and_upstream_updates(self):
        with self._patch_env(), patch.object(maintenance, "program", lambda: self.fake), patch.object(ezbx, "program", lambda: self.fake):
            data = maintenance.inventory(self.store, online=True)
            self.assertTrue(data["agents"]["claude"]["upstreamUpdateAvailable"])
            self.assertFalse(data["agents"]["claude"]["ezbxUpdateAvailable"])
            self.assertIn("telemetry", data["privacy"]["telemetryNotice"].lower())
            self.assertIn("does not eliminate", data["privacy"]["telemetryNotice"].lower())

    def test_custom_box_label_and_pre_setup_id(self):
        box = ezbx.Box(self.store, "claude")
        self.assertEqual(box.name, "harness-claude")
        res = box.set_label("Smoke 030")
        self.assertIn("Name saved", res["message"])
        renamed = ezbx.Box(self.store, "claude")
        self.assertEqual(renamed.name, "harness-claude-smoke-030")
        self.assertEqual(renamed.label, "Smoke 030")

    def test_cleanup_preview_drift_rejection_and_before_after_report(self):
        cli_dir = self.home / "cli" / "claude"
        cli_dir.mkdir(parents=True)
        (cli_dir / "claude.exe").write_bytes(b"binary")
        put(cli_dir / "install.json", json.dumps({"kind": "claude", "version": "2.1.330", "exe": "claude.exe"}))

        cache = self.home / "agent-updates.json"
        put(cache, json.dumps({"checked": 1, "rows": {}}))

        hist_dir = self.home / "history" / "proj" / "claude"
        hist_dir.mkdir(parents=True)
        (hist_dir / "chat.md").write_text("keep me", encoding="utf-8")

        with self._patch_env():
            preview = maintenance.manage(self.store, "claude", "cleanup_preview", categories=["cli_binary", "temp_cache"])
            self.assertEqual(preview["target"], "claude")
            self.assertTrue(any("preserved by default" in k for k in preview["kept"]))
            self.assertTrue(hist_dir.exists())

            # Mutate the folder after preview to simulate drift.
            (cli_dir / "extra.tmp").write_bytes(b"drift")
            with self.assertRaises(HarnessError) as ctx:
                maintenance.manage(self.store, "claude", "cleanup_apply", confirmation="claude",
                                   plan_id=preview["planId"], categories=["cli_binary", "temp_cache"])
            self.assertIn("changed after preview", str(ctx.exception))
            self.assertTrue(cli_dir.exists())

            # Fresh preview -> apply -> verify history preserved and before/after reported.
            fresh = maintenance.manage(self.store, "claude", "cleanup_preview", categories=["cli_binary", "temp_cache"])
            report = maintenance.manage(self.store, "claude", "cleanup_apply", confirmation="claude",
                                        plan_id=fresh["planId"], categories=["cli_binary", "temp_cache"])
            self.assertFalse(cli_dir.exists())
            self.assertFalse(cache.exists())
            self.assertTrue(hist_dir.exists())
            self.assertGreaterEqual(report["reclaimedBytes"], 1)
            self.assertEqual(len(report["removed"]), 2)

    def test_privacy_preferences_round_trip(self):
        with self._patch_env():
            defaults = maintenance.privacy_policy(self.store)
            self.assertTrue(defaults["claude_disable_telemetry"])
            maintenance.save_privacy(self.store, {"claude_disable_telemetry": False, "codex_disable_analytics": False})
            updated = here._privacy_flags()
            self.assertFalse(updated["claude_disable_telemetry"])
            self.assertFalse(updated["codex_disable_analytics"])
            self.assertTrue(updated["agy_disable_auto_update"])

    def test_paused_blocks_destructive_actions(self):
        self.store.pause()
        with self._patch_env(), self.assertRaises(HarnessError) as ctx:
            maintenance.manage(self.store, "claude", "uninstall", confirmation="claude")
        self.assertIn("Resume", str(ctx.exception))

    def test_sign_in_no_box_refuses_missing_cli(self):
        import contextlib
        import io
        err = io.StringIO()
        with self._patch_env(), patch.object(cli, "find", lambda _: None), contextlib.redirect_stderr(err):
            code = cli.main(["sign-in", "claude", "--no-box"])
        self.assertEqual(code, 1)
        self.assertIn("isn't installed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
