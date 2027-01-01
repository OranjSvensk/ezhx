"""Run the original gateway cases with a private, disposable registry."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


class WorkforceRegressionTests(unittest.TestCase):
    def test_bundled_gateway(self):
        # The gateway binds its home at import time. Keep the fixture out of
        # the parent test process and out of the user's configured home.
        cases = Path(__file__).resolve().with_name("workforce_cases")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "workforce.json").write_bytes((cases / "registry.json").read_bytes())
            env = dict(os.environ, WORKFORCE_HOME=folder, PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_COUNT="0")
            for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                        "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
                env.pop(key, None)
            if env.get("PYTHONPATH"):
                env["PYTHONPATH"] = os.pathsep.join(
                    str(Path(entry).resolve()) if entry else ""
                    for entry in env["PYTHONPATH"].split(os.pathsep)
                )
            result = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", str(cases), "-p", "case_*.py"],
                env=env, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, errors="replace", timeout=180,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        match = re.search(r"Ran (\d+) tests?", result.stderr)
        self.assertIsNotNone(match, result.stderr)
        self.assertGreaterEqual(int(match.group(1)), 135, result.stderr)
