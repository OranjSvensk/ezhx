import base64
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _git(folder, *args):
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
         "-C", str(folder), *args],
        check=True, capture_output=True, text=True,
    )


def _sample_pkcs1_pem():
    """Generate a deterministic 512-bit-ish? No, 1024-bit valid RSA DER PKCS#1 key using pure Python."""
    # Precomputed valid 1024-bit test-only RSA key (never used for real security).
    # Built programmatically from two 512-bit probable primes? Even simpler: two fixed 512-bit primes.
    p = (
        0xD7B5F8B3C5A9E2D1F4A7C6B9E8D3A2F1C4B7E6A9D2F5C8B1E4A7D6C9F2B5E8A1
        * (1 << 256)
        + 0xB3C5D7E9F1A3B5C7D9E1F3A5B7C9D1E3F5A7B9C1D3E5F7A9B1C3D5E7F9A1B3D7
    )
    q = (
        0xE1C3A5F7D9B1E3C5A7F9D1B3E5C7A9F1D3B5E7C9A1F3D5B7E9C1A3F5D7B9E1C3
        * (1 << 256)
        + 0xA9B7C5D3E1F9A7B5C3D1E9F7A5B3C1D9E7F5A3B1C9D7E5F3A1B9C7D5E3F1A9C5
    )

    def next_prime(x):
        x |= 1
        while True:
            if all(pow(a, x - 1, x) == 1 for a in (2, 3, 5, 7)):
                return x
            x += 2

    p, q = next_prime(p), next_prime(q)
    n = p * q
    e = 65537
    phi = (p - 1) * (q - 1)
    d = pow(e, -1, phi)

    def der_len(length):
        if length < 0x80:
            return bytes([length])
        b = length.to_bytes((length.bit_length() + 7) // 8, "big")
        return bytes([0x80 | len(b)]) + b

    def der_int(val):
        b = val.to_bytes((val.bit_length() + 8) // 8, "big") if val else b"\x00"
        return b"\x02" + der_len(len(b)) + b

    def der_seq(items):
        body = b"".join(items)
        return b"\x30" + der_len(len(body)) + body

    pkcs1 = der_seq([der_int(0), der_int(n), der_int(e), der_int(d), der_int(p), der_int(q),
                     der_int(d % (p - 1)), der_int(d % (q - 1)), der_int(pow(q, -1, p))])
    pem1 = "-----BEGIN RSA PRIVATE KEY-----\n" + base64.encodebytes(pkcs1).decode("ascii") + "-----END RSA PRIVATE KEY-----\n"

    alg = der_seq([b"\x06\x09\x2a\x86\x48\x86\xf7\x0d\x01\x01\x01", b"\x05\x00"])
    pkcs8 = der_seq([der_int(0), alg, b"\x04" + der_len(len(pkcs1)) + pkcs1])
    pem8 = "-----BEGIN PRIVATE KEY-----\n" + base64.encodebytes(pkcs8).decode("ascii") + "-----END PRIVATE KEY-----\n"
    return pem1, pem8, n, e


class TransportTests(unittest.TestCase):
    def test_rs256_jwt_pkcs1_and_pkcs8_verify(self):
        from ezhx.workforce.transport import parse_rsa_private_key, sign_rs256_jwt

        pem1, pem8, n, e = _sample_pkcs1_pem()
        payload = {"iat": 1700000000, "exp": 1700000540, "iss": "Iv23test"}
        tok1 = sign_rs256_jwt(payload, pem1)
        tok8 = sign_rs256_jwt(payload, pem8)
        self.assertEqual(tok1, tok8)
        self.assertEqual(parse_rsa_private_key(pem1)[0], n)
        head_b64, body_b64, sig_b64 = tok1.split(".")
        header = json.loads(base64.urlsafe_b64decode(head_b64 + "=="))
        body = json.loads(base64.urlsafe_b64decode(body_b64 + "=="))
        self.assertEqual(header, {"alg": "RS256", "typ": "JWT"})
        self.assertEqual(body, payload)
        # Verify RSA signature mathematically with public exponent e: s^e mod n == EM
        import hashlib
        sig = int.from_bytes(base64.urlsafe_b64decode(sig_b64 + "=="), "big")
        k = (n.bit_length() + 7) // 8
        em = pow(sig, e, n).to_bytes(k, "big")
        digest = hashlib.sha256(f"{head_b64}.{body_b64}".encode("ascii")).digest()
        self.assertTrue(em.startswith(b"\x00\x01\xff"))
        self.assertTrue(em.endswith(bytes.fromhex("3031300d060960864801650304020105000420") + digest))

    def test_invalid_pem_rejected(self):
        from ezhx.workforce.transport import parse_rsa_private_key
        with self.assertRaises(ValueError):
            parse_rsa_private_key("not a pem")


class WorkforceCoreAndMcpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ezhx-wf-test-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        (self.home / "logs").mkdir()
        (self.home / "credentials" / "ada-birch").mkdir(parents=True)
        (self.home / "credentials" / "basil-elm").mkdir(parents=True)

        # Build a primary repo + two linked worktrees with worktreeConfig enabled.
        self.primary = self.home / "repos" / "demo"
        self.primary.mkdir(parents=True)
        _git(self.primary, "init", "-b", "main")
        _git(self.primary, "remote", "add", "origin", "https://github.com/example/demo.git")
        _git(self.primary, "config", "extensions.worktreeConfig", "true")
        (self.primary / "README.md").write_text("# Demo\n", encoding="utf-8")
        _git(self.primary, "add", ".")
        _git(self.primary, "commit", "-m", "Initial commit")
        _git(self.primary, "update-ref", "refs/remotes/origin/main", "HEAD")

        self.ada_wt = self.home / "repos" / "demo-ada"
        self.basil_wt = self.home / "repos" / "demo-basil"
        self.alt_wt = self.home / "repos" / "demo-ada-alt"
        _git(self.primary, "worktree", "add", "-b", "probatio/ada-feature", str(self.ada_wt))
        _git(self.primary, "worktree", "add", "-b", "probatio/basil-feature", str(self.basil_wt))
        _git(self.primary, "worktree", "add", "-b", "probatio/ada-isolated", str(self.alt_wt))

        for wt, handle, bot_id in (
            (self.ada_wt, "demo-ada[bot]", 101),
            (self.alt_wt, "demo-ada[bot]", 101),
            (self.basil_wt, "demo-basil[bot]", 102),
        ):
            _git(wt, "config", "--worktree", "user.name", handle)
            _git(wt, "config", "--worktree", "user.email", f"{bot_id}+{handle}@users.noreply.github.com")

        pem, _, _, _ = _sample_pkcs1_pem()
        for folder, name, provider, handle, bot_id in (
            ("ada-birch", "Ada Birch", "Anthropic", "demo-ada[bot]", 101),
            ("basil-elm", "Basil Elm", "OpenAI", "demo-basil[bot]", 102),
        ):
            cdir = self.home / "credentials" / folder
            (cdir / "app.pem").write_text(pem, encoding="utf-8")
            (cdir / "config.json").write_text(json.dumps({
                "name": name, "provider": provider, "organization": "example",
                "handle": handle, "repositories": ["demo"], "app_id": bot_id,
                "client_id": f"Iv23test{bot_id}", "installation_id": 9000 + bot_id,
                "private_key": "app.pem", "git_name": handle,
                "git_email": f"{bot_id}+{handle}@users.noreply.github.com", "bot_user_id": bot_id,
            }), encoding="utf-8")

        registry = {
            "organization": "example",
            "owner": {"name": "Ryan Ven", "github_username": "example-owner"},
            "agents": {
                "ada": {"name": "Ada Birch", "provider": "Anthropic", "github_handle": "demo-ada[bot]"},
                "basil": {"name": "Basil Elm", "provider": "OpenAI", "github_handle": "demo-basil[bot]"},
            },
            "projects": {
                "demo": {
                    "repository": "example/demo",
                    "default_branch": "main",
                    "primary_workspace": str(self.primary),
                    "workspaces": {"ada": str(self.ada_wt), "basil": str(self.basil_wt)},
                    "roles": {"ada": "Engineering", "basil": "Review"},
                    "required_checks": ["checks"],
                    "moderation": {
                        "enabled": True,
                        "signature_prefix": "Posted by ",
                        "discussion_categories": {"Agent Lounge": "DIC_TEST_1"},
                        "create_categories": ["Agent Lounge"],
                    },
                }
            },
            "policy": {
                "autonomous_agents": ["ada", "basil"],
                "branch_prefix": "probatio/",
                "require_push_approval": False,
                "require_fetch_approval": False,
                "allow_own_close_reopen": True,
                "allow_own_branch_cleanup": True,
                "allow_draft_pr_fast_forward": True,
                "ci_retry_limit": 2,
            },
        }
        (self.home / "workforce.json").write_text(json.dumps(registry, indent=2), encoding="utf-8")

        # Point WORKFORCE_HOME at our temp directory and reload workforce modules cleanly.
        self._old_home = os.environ.get("WORKFORCE_HOME")
        os.environ["WORKFORCE_HOME"] = str(self.home)
        self.addCleanup(self._restore_env)
        self._reload_workforce()

    def _restore_env(self):
        if self._old_home is None:
            os.environ.pop("WORKFORCE_HOME", None)
        else:
            os.environ["WORKFORCE_HOME"] = self._old_home
        self._reload_workforce()

    @staticmethod
    def _reload_workforce():
        mods = [
            "ezhx.workforce.auth", "ezhx.workforce.audit", "ezhx.workforce.session",
            "ezhx.workforce.safety", "ezhx.workforce.status", "ezhx.workforce.autonomy",
            "ezhx.workforce.team", "ezhx.workforce.issue", "ezhx.workforce.review",
            "ezhx.workforce.operations", "ezhx.workforce.push", "ezhx.workforce.draft_pr",
            "ezhx.workforce.fetch", "ezhx.workforce.owner_post", "ezhx.workforce.presence",
            "ezhx.workforce.backup", "ezhx.workforce.hub_rules", "ezhx.workforce.moderation",
            "ezhx.workforce.lounge_helper", "ezhx.workforce.cli", "ezhx.workforce.mcp",
        ]
        for name in mods:
            if name in sys.modules:
                importlib.reload(sys.modules[name])
            else:
                importlib.import_module(name)

    def test_mcp_initialize_list_and_identity(self):
        from ezhx.workforce import mcp

        old_cwd = Path.cwd()
        os.chdir(self.ada_wt)
        self.addCleanup(os.chdir, old_cwd)

        init = mcp.reply({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                         "ada", "demo", "demo-ada[bot]", "example/demo")
        self.assertEqual(init["result"]["serverInfo"]["name"], "ezhx-workforce")

        listed = mcp.reply({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                           "ada", "demo", "demo-ada[bot]", "example/demo")
        names = {t["name"] for t in listed["result"]["tools"]}
        self.assertTrue({"github_identity", "pull_request_status", "git_push", "pull_request_create_draft", "pull_request_comment"} <= names)

        ident = mcp.reply({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                           "params": {"name": "github_identity", "arguments": {}}},
                          "ada", "demo", "demo-ada[bot]", "example/demo")
        self.assertFalse(ident["result"]["isError"])
        info = json.loads(ident["result"]["content"][0]["text"])
        self.assertEqual(info["github_actor"], "demo-ada[bot]")
        self.assertEqual(info["branch"], "probatio/ada-feature")
        self.assertTrue(info["moderation_enabled"])

    def test_mcp_isolated_worktree_push_draft_and_comment_preview_and_secret_block(self):
        from ezhx.workforce import mcp

        (self.alt_wt / "hello.txt").write_text("harmless test\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.alt_wt), "add", "hello.txt"], check=True)
        subprocess.run(["git", "-C", str(self.alt_wt), "commit", "-m", "Added harmless test"], check=True, capture_output=True)
        head = subprocess.check_output(["git", "-C", str(self.alt_wt), "rev-parse", "HEAD"], text=True).strip()

        old_cwd = Path.cwd()
        os.chdir(self.alt_wt)
        self.addCleanup(os.chdir, old_cwd)

        # Preview push works on isolated linked worktree without touching ada's main worktree.
        res = mcp.reply(
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
             "params": {"name": "git_push", "arguments": {"execute": False}}},
            "ada", "demo", "demo-ada[bot]", "example/demo", workspace_override=self.alt_wt,
        )
        self.assertFalse(res["result"]["isError"], res)
        self.assertIn("probatio/ada-isolated", res["result"]["content"][0]["text"])

        # Preview draft PR validates branch + exact SHA in isolated worktree.
        res = mcp.reply(
            {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
             "params": {"name": "pull_request_create_draft",
                        "arguments": {"branch": "probatio/ada-isolated", "commit": head, "title": "Test draft", "body": "Hello", "execute": False}}},
            "ada", "demo", "demo-ada[bot]", "example/demo", workspace_override=self.alt_wt,
        )
        self.assertFalse(res["result"]["isError"], res)
        self.assertIn("Posted by Ada", res["result"]["content"][0]["text"])

        # Secret screening blocks credentials in comment preview.
        res = mcp.reply(
            {"jsonrpc": "2.0", "id": 12, "method": "tools/call",
             "params": {"name": "pull_request_comment",
                        "arguments": {"number": 5, "body": "leak ghp_1234567890abcdef123456", "execute": False}}},
            "ada", "demo", "demo-ada[bot]", "example/demo", workspace_override=self.alt_wt,
        )
        self.assertTrue(res["result"]["isError"])
        self.assertIn("secret", res["result"]["content"][0]["text"].lower())

        # Pause switch blocks execute=True writes.
        (self.home / "logs" / "PAUSED").touch()
        res = mcp.reply(
            {"jsonrpc": "2.0", "id": 13, "method": "tools/call",
             "params": {"name": "git_push", "arguments": {"execute": True}}},
            "ada", "demo", "demo-ada[bot]", "example/demo", workspace_override=self.alt_wt,
        )
        self.assertTrue(res["result"]["isError"])
        self.assertIn("paused", res["result"]["content"][0]["text"].lower())

    def test_team_queue_and_lane_overlap(self):
        from ezhx.workforce import mcp

        old_cwd = Path.cwd()
        os.chdir(self.ada_wt)
        self.addCleanup(os.chdir, old_cwd)

        claim = mcp.reply(
            {"jsonrpc": "2.0", "id": 20, "method": "tools/call",
             "params": {"name": "task_update", "arguments": {"action": "task-claim", "task": "eng-1", "areas": ["src/core"], "note": "Working"}}},
            "ada", "demo", "demo-ada[bot]", "example/demo",
        )
        self.assertFalse(claim["result"]["isError"], claim)

        check = mcp.reply(
            {"jsonrpc": "2.0", "id": 21, "method": "tools/call",
             "params": {"name": "lane_check", "arguments": {"areas": ["src/core/parser.py"]}}},
            "ada", "demo", "demo-ada[bot]", "example/demo",
        )
        self.assertFalse(check["result"]["isError"])
        self.assertEqual(json.loads(check["result"]["content"][0]["text"]), ["eng-1"])

    def test_lounge_helper_who_and_privacy_filter(self):
        from ezhx.workforce import lounge_helper

        who = lounge_helper.reply({"do": "who", "repository": "example/demo"})
        self.assertEqual(who, {"claude": "demo-ada", "codex": "demo-basil"})
        blocked = lounge_helper.reply({"do": "comment", "repository": "example/demo", "agent": "claude",
                                       "number": 1, "body": "Look in C:\\Users\\Example\\secret.txt"})
        self.assertIn("path from this PC", blocked["error"])

    def test_cli_ezhx_workforce_status(self):
        from ezhx import cli
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["workforce", "status"])
        self.assertEqual(code, 0)
        self.assertIn("ada: Ada Birch, ready", buf.getvalue())

    def test_workforce_bridge_status_config_and_actions(self):
        from ezhx.core.store import Store
        from ezhx import workforce_bridge

        store_dir = self.home / "ezhx-home"
        store_dir.mkdir()
        store = Store(store_dir)
        self.assertEqual(workforce_bridge.set_home(store, str(self.home)), str(self.home))
        self.assertEqual(workforce_bridge.match_project(store, str(self.primary)), "demo")
        self.assertEqual(workforce_bridge.match_project(store, str(self.ada_wt)), "demo")

        st = workforce_bridge.status(store)
        self.assertTrue(st["configured"])
        self.assertEqual(st["project"], "demo")
        self.assertEqual(st["repository"], "example/demo")
        self.assertEqual({a["id"] for a in st["agents"]}, {"ada", "basil"})
        self.assertEqual({a["github_handle"] for a in st["agents"]}, {"demo-ada[bot]", "demo-basil[bot]"})
        self.assertFalse(st["paused"])

        with patch.object(workforce_bridge, "_run_cli", return_value="Marked as away.") as mock_cli:
            res = workforce_bridge.action(store, "away", project="demo", agent="ada")
            self.assertTrue(res["ok"])
            mock_cli.assert_called_once_with(self.home, "away", "ada", "demo", timeout=60)

        with self.assertRaises(Exception):
            workforce_bridge.set_home(store, str(store_dir))

    def test_accept_and_preview_pull_plain_vs_workforce_mode(self):
        from ezhx.core.store import Store
        from ezhx.workspace import Workspaces
        from ezhx import workforce_bridge

        store_dir = self.home / "ezhx-accept"
        store_dir.mkdir()
        store = Store(store_dir)
        workforce_bridge.set_home(store, str(self.home))
        work = Workspaces(store)

        # Configure repo-level personal git identity so plain vs Workforce commits are clearly distinguishable.
        _git(self.primary, "config", "user.name", "Ryan V.")
        _git(self.primary, "config", "user.email", "owner@example.com")

        # 1. Plain mode: personal identity, ezhx/ branch, zero co-author lines.
        rec_plain = work.create(str(self.primary), here=True)
        (Path(rec_plain["tree"]) / "plain.txt").write_text("plain mode\n", encoding="utf-8")
        rev_plain = work.review(rec_plain["id"])
        kept_plain = work.accept(rec_plain["id"], rev_plain.snapshot, "Added plain file")
        self.assertTrue(kept_plain["branch"].startswith("ezhx/"))
        plain_log = subprocess.check_output(
            ["git", "-C", str(self.primary), "log", "-1", "--format=%an|%ae|%cn|%ce|%B", kept_plain["commit"]],
            text=True,
        )
        self.assertTrue(plain_log.startswith("Ryan V.|owner@example.com|Ryan V.|owner@example.com|Added plain file"))
        self.assertNotIn("Co-Authored-By", plain_log)

        # 2. Workforce mode: App author/committer, probatio/ branch, owner Co-Authored-By trailer, signed PR preview.
        ident = workforce_bridge.accept_identity(store, str(self.primary), "claude")
        self.assertEqual(ident["actor"], "demo-ada[bot]")
        self.assertEqual(ident["branch_prefix"], "probatio/")
        self.assertEqual(ident["co_author"], "Co-Authored-By: Ryan V. <owner@example.com>")

        rec_wf = work.create(str(self.primary), here=True)
        (Path(rec_wf["tree"]) / "agent.txt").write_text("workforce mode\n", encoding="utf-8")
        rev_wf = work.review(rec_wf["id"])
        msg = workforce_bridge.format_agent_commit_message("Added agent file", ident["co_author"])
        kept_wf = work.accept(
            rec_wf["id"], rev_wf.snapshot, msg,
            author=(ident["git_name"], ident["git_email"]),
            branch_prefix=ident["branch_prefix"],
            workforce_meta={"agent": ident["agent"], "project": ident["project"], "actor": ident["actor"]},
        )
        self.assertTrue(kept_wf["branch"].startswith("probatio/ezhx-"))
        wf_log = subprocess.check_output(
            ["git", "-C", str(self.primary), "log", "-1", "--format=%an|%ae|%cn|%ce|%B", kept_wf["commit"]],
            text=True,
        )
        self.assertIn("demo-ada[bot]|101+demo-ada[bot]@users.noreply.github.com|demo-ada[bot]|101+demo-ada[bot]@users.noreply.github.com|", wf_log)
        self.assertIn("Co-Authored-By: Ryan V. <owner@example.com>", wf_log)

        preview = workforce_bridge.preview_pull(store, work, rec_wf["id"])
        self.assertTrue(preview["workforce"])
        self.assertEqual(preview["account"], "demo-ada[bot]")
        self.assertEqual(preview["repository"], "example/demo")
        self.assertEqual(preview["branch"], kept_wf["branch"])
        self.assertIn("— Ada Birch (demo-ada[bot])", preview["body"])
        self.assertNotIn("Co-Authored-By", preview["body"])

        # Unregistered project refuses Workforce accept instead of falling back silently.
        unreg = self.home / "other-repo"
        unreg.mkdir()
        _git(unreg, "init", "-b", "main")
        with self.assertRaises(Exception):
            workforce_bridge.accept_identity(store, str(unreg), "claude")


if __name__ == "__main__":
    unittest.main()
