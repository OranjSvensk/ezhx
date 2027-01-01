# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0
"""Build and smoke-test a Windows release in a fresh output directory."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import venv

ROOT = Path(__file__).resolve().parents[1]


def version(tag=None):
    app = ROOT / "app"
    cargo = tomllib.loads((app / "Cargo.toml").read_text(encoding="utf-8"))["package"]
    lock = tomllib.loads((app / "Cargo.lock").read_text(encoding="utf-8"))
    desktop = json.loads((app / "tauri.conf.json").read_text(encoding="utf-8"))
    locked = next(pkg for pkg in lock["package"] if pkg["name"] == cargo["name"])
    engine = (ROOT / "src/ezhx/__init__.py").read_text(encoding="utf-8")
    expected = re.search(r'^__version__ = "(\d+\.\d+\.\d+)"$', engine, re.M)
    if not expected or any(p["version"] != expected[1] for p in (cargo, locked, desktop)):
        raise SystemExit("Engine, Cargo, lockfile and desktop versions must match.")
    if tag is not None and tag != "v" + expected[1]:
        raise SystemExit("Tag must be v" + expected[1])
    return expected[1]


def build(out, tag):
    number = version(tag)
    out.mkdir(parents=True, exist_ok=False)
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(out), "."],
                   cwd=ROOT, check=True)
    wheel, = out.glob("*.whl")
    if wheel.name != f"ezhx-{number}-py3-none-any.whl":
        raise SystemExit("Unexpected wheel name")
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        env = Path(temp) / "app"
        venv.create(env, with_pip=True)
        scripts = env / "Scripts"
        subprocess.run([scripts / "python.exe", "-m", "pip", "install", "--no-index", wheel],
                       cwd=temp, check=True)
        installed = subprocess.run([scripts / "ezhx.exe", "--version"], cwd=temp, text=True, stdout=subprocess.PIPE)
        if installed.returncode:
            raise SystemExit(f"Installed launcher failed: {installed.stdout}")
        if installed.stdout.strip() != number:
            raise SystemExit("Installed engine version mismatch")
        subprocess.run([scripts / "ezhx.exe", "installations", "--help"], cwd=temp, check=True)
    subprocess.run(["cargo", "build", "--locked", "--release"], cwd=ROOT / "app", check=True)
    exe = out / "ezhx-app.exe"
    shutil.copyfile(ROOT / "app/target/release/ezhx-app.exe", exe)
    with (out / "SHA256SUMS.txt").open("x", encoding="ascii", newline="\n") as sums:
        for path in (wheel, exe):
            with path.open("rb") as data:
                print(hashlib.file_digest(data, "sha256").hexdigest(), " " + path.name, file=sums)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag")
    parser.add_argument("--out", type=Path, default=Path("dist"))
    args = parser.parse_args()
    build(args.out.resolve(), args.tag)
