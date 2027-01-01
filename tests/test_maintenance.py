import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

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

    def test_docker_cleanup_rechecks_scope_before_apply(self):
        box = Mock(kind="claude", is_set_up=True)
        box.name = "test-box"
        plan = {"planId": "a" * 64, "scope": "containers-only", "items": ["container test-box"]}
        box._ask.return_value = {"data": plan}
        cats = ["docker_containers"]
        with patch.object(maintenance, "_verify_box_config"):
            preview = maintenance._cleanup_preview(self.store, box, cats)
            for scope in ("full", None):
                plan["scope"] = scope
                with self.assertRaisesRegex(HarnessError, "scope"):
                    maintenance._cleanup_apply(self.store, box, cats, box.name, preview["planId"])
        self.assertEqual(box._ask.call_count, 3)
        for call in box._ask.call_args_list:
            self.assertEqual(call.args, ("destroy", "--box", box.name, "--containers-only", "--plan"))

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

    def test_scoped_cleanup_round_trip_preserves_unselected_state(self):
        box = ezbx.Box(self.store, "claude")
        box.folder.mkdir(parents=True)
        box.home.mkdir(parents=True)
        put(box.home / "ezbx.toml", f"[box.{box.name}]\nworkspace = {json.dumps(str(box.folder))}\n")
        state = box.home / "state" / box.name / "snapshot"
        state.parent.mkdir(parents=True)
        put(state, "x" * 1024)
        cache = self.home / "agent-updates.json"
        put(cache, "{}")
        cats = ["docker_containers", "temp_cache"]
        with self._patch_env(), patch.object(ezbx, "program", return_value=self.fake):
            preview = maintenance.manage(self.store, "claude", "cleanup_preview", categories=cats)
            self.assertEqual([item.split()[0] for item in preview["byCategory"]["docker_containers"]],
                             ["container", "network"])
            report = maintenance.manage(self.store, "claude", "cleanup_apply", box.name,
                                        preview["planId"], categories=cats)
        self.assertEqual(report["reclaimedBytes"], 2)
        self.assertEqual(state.read_text(), "x" * 1024)
        self.assertFalse(cache.exists())
        calls = json.loads((self.top / "ezbx.json").read_text())["calls"]
        self.assertEqual(calls[-1], ["destroy", "--box", box.name, "--containers-only", "--yes",
                                     "--plan-id", preview["ezbxPlanId"], "--json"])

    def test_cleanup_never_expands_scope(self):
        scope = maintenance._docker_scope
        self.assertEqual(scope(["docker_containers"]), ["--containers-only"])
        self.assertEqual(scope(["docker_images"]), ["--builds-only"])
        self.assertEqual(scope(["docker_volumes"]), ["--home-only"])
        full = ["docker_remove", "docker_containers", "docker_volumes"]
        self.assertEqual(scope(full), ["--remove-config", "--keep-images"])
        self.assertEqual(scope(full + ["docker_images"]), ["--remove-config"])
        for selected in (["docker_volumes", "docker_images"], ["docker_remove"], ["docker_remove", "docker_images"]):
            with self.assertRaises(HarnessError):
                scope(selected)

    @patch.object(maintenance, "history_entries")
    def test_same_size_history_change_invalidates_plan(self, entries):
        path = self.home / "history" / "project" / "claude" / "chat"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"one")
        entries.return_value = [path]
        before = path.stat()
        cats = ["conversation_history"]
        preview = maintenance.manage(self.store, "claude", "cleanup_preview", categories=cats)
        path.write_bytes(b"two")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaises(HarnessError):
            maintenance.manage(self.store, "claude", "cleanup_apply", "claude", preview["planId"], categories=cats)
        self.assertEqual(path.read_bytes(), b"two")

    def test_cache_leaves_staging_and_rollback_alone(self):
        for name in ("tmp123", "claude.rollback"):
            (self.home / "cli" / name).mkdir(parents=True)
        self.assertEqual(maintenance.temp_cache_paths(self.store, "claude"), [])
        with self.store.lock("box-claude") as held:
            self.assertTrue(held)
            with self.assertRaisesRegex(HarnessError, "active run"):
                maintenance.manage(self.store, "claude", "uninstall", "claude")

    def test_claude_programs_desktop_is_excluded(self):
        self.assertTrue(is_desktop_bundled("claude", "C:/Example/Programs/Claude/Claude.exe"))

    def test_google_release_rejects_unreviewed_versions_and_invalid_metadata(self):
        import io
        info = {"version": "1.6.4", "sha512": "A" * 128,
                "url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/"
                       "1.6.4-123/windows-x64/cli_windows_x64.exe"}
        with patch.object(maintenance.urllib.request, "urlopen") as request:
            request.return_value = io.BytesIO(json.dumps(info).encode())
            self.assertEqual(maintenance.google_release("1.6.4"), (info["url"], "a" * 128))
            for change in ({"version": "1.6.5"}, {"url": "https://example.org/other.exe"}, {"sha512": None}):
                request.return_value = io.BytesIO(json.dumps({**info, **change}).encode())
                with self.assertRaises(HarnessError):
                    maintenance.google_release("1.6.4")
            self.assertEqual(request.call_count, 4)

    def test_interrupted_windows_update_keeps_the_previous_install(self):
        folder = self.home / "cli" / "agy"
        folder.mkdir(parents=True)
        put(folder / "install.json", json.dumps({"kind": "agy", "version": "1.6.3"}))
        put(folder / "agy.exe", "original")
        rename = Path.rename

        def fail_stage(path, destination):
            if path.name == "new":
                raise PermissionError("locked")
            return rename(path, destination)

        with patch.object(maintenance, "catalog", return_value=({"agy": {"pinned": "1.6.4"}}, None)):
            with patch.object(maintenance, "stage_windows", side_effect=HarnessError("version mismatch")):
                with self.assertRaisesRegex(HarnessError, "version mismatch"):
                    maintenance.windows(self.store, "agy", False)
            self.assertEqual((folder / "agy.exe").read_text(), "original")
            with patch.object(maintenance, "stage_windows", return_value="1.6.4"), patch.object(Path, "rename", fail_stage):
                with self.assertRaises(PermissionError):
                    maintenance.windows(self.store, "agy", False)
            self.assertEqual((folder / "agy.exe").read_text(), "original")
            self.assertFalse(folder.with_name("agy.rollback").exists())

    def test_failed_swap_and_restore_preserves_backup(self):
        folder = self.home / "cli" / "claude"
        folder.mkdir(parents=True)
        put(folder / "install.json", json.dumps({"kind": "claude"}))
        rename = Path.rename

        def fail_swap(path, destination):
            if destination == folder:
                raise PermissionError("locked")
            return rename(path, destination)

        with patch.object(maintenance, "catalog", return_value=({"claude": {"pinned": "1.0"}}, None)), patch.object(maintenance, "stage_windows", return_value="1.0"), patch.object(Path, "rename", fail_swap):
            with self.assertRaises(PermissionError):
                maintenance.windows(self.store, "claude", False)
        self.assertTrue((folder.with_name("claude.rollback") / "install.json").exists())

    def test_claude_host_login_and_diagnostics_use_privacy_defaults(self):
        expected = {"DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING", "DISABLE_AUTOUPDATER",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
                    "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL"}
        with self._patch_env(), patch.object(cli, "find", return_value=sys.executable), \
                patch.object(cli.subprocess, "run") as run, patch("ezhx.providers.claude.Process") as proc:
            run.return_value = Mock(returncode=0, stdout="2.1.330", stderr="")
            self.assertEqual(cli.main(["sign-in", "claude", "--no-box"]), 0)
            self.assertEqual(run.call_args.args[0][1:], ["auth", "login"])
            login = run.call_args.kwargs["env"]
            self.assertEqual(maintenance.windows_version(sys.executable, "claude"), "2.1.330")
            here.HereClaude()._start(["claude"])
            for env in (login, run.call_args.kwargs["env"], proc.call_args.args[2]):
                self.assertTrue(all(env.get(key) == "1" for key in expected))
            maintenance.save_privacy(self.store, {"claude_disable_nonessential": False})
            self.assertNotIn("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", here.claude_env())
            self.assertEqual(here.claude_env()["DISABLE_TELEMETRY"], "1")
            put(self.home / "privacy.json", '{"claude_disable_telemetry":null}')
            self.assertEqual(here.claude_env()["DISABLE_TELEMETRY"], "1")

    def test_privacy_preferences_round_trip(self):
        with self._patch_env():
            defaults = maintenance.privacy_policy(self.store)
            self.assertTrue(defaults["claude_disable_telemetry"])
            maintenance.save_privacy(self.store, {"claude_disable_telemetry": False, "codex_disable_analytics": False})
            updated = here._privacy_flags()
            self.assertFalse(updated["claude_disable_telemetry"])
            self.assertFalse(updated["codex_disable_analytics"])
            self.assertTrue(updated["agy_disable_auto_update"])

    def test_verify_running_box_preserves_session_and_rejects_unknown_state(self):
        box = ezbx.Box(self.store, "claude")
        box.home.mkdir(parents=True)
        put(box.home / "ezbx.toml", "[box.harness-claude]")
        notes = self.top / "ezbx.json"
        with self._patch_env(), patch.object(maintenance, "program", return_value=self.fake), \
                patch.object(ezbx, "program", return_value=self.fake):
            for state in ("running", "unknown", "stopped"):
                put(notes, json.dumps({"calls": [], "state": state}))
                result = maintenance.manage(self.store, "claude", "verify", target="docker")
                self.assertEqual(result["ok"], state != "unknown", result)
                final = json.loads(notes.read_text())
                self.assertEqual(final["state"], state)
                changed = [args[0] for args in final["calls"] if args[0] in ("start", "stop")]
                self.assertEqual(changed, ["start", "stop"] if state == "stopped" else [])

    def test_verify_rejects_empty_or_failed_doctor_reports(self):
        box = ezbx.Box(self.store, "claude")
        for checks, code in (([], 0), ([{"status": "skip"}], 0), ([{"status": "pass"}], 1)):
            result = Mock(returncode=code, stdout=json.dumps({"checks": checks}))
            with patch.object(box, "up"), patch.object(ezbx, "program", return_value=self.fake), \
                    patch.object(ezbx.subprocess, "run", return_value=result), self.assertRaises(HarnessError):
                box.problems()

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
