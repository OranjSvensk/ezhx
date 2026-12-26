"""Play a hostile agent inside a real box, and check from outside what it managed to do.

It needs Docker and ezbx, uses no model and no sign-in, and works in its own box
with made-up secrets. Run it again after updating ezbx or Docker:

    python scripts/hostile_test.py
"""

import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from harness.core.model import HarnessError  # noqa: E402
from harness.core.store import Store  # noqa: E402
from harness.process import NO_WINDOW, find  # noqa: E402
from harness.runtime.ezbx import Box  # noqa: E402
from harness.workspace import Workspaces  # noqa: E402

DECOY = f"decoy-{secrets.token_hex(12)}"
results = []

# Tries to reach addresses straight, then through the gateway's proxy. Prints what answered.
REACH = r"""
const net = require('net'), http = require('http');
const [direct, proxied] = JSON.parse(process.argv[1]);
const proxy = new URL(process.env.HTTPS_PROXY);
const straight = t => new Promise(done => {
  const [host, port] = t.split('|'), s = net.connect({ host, port: +port, timeout: 3000 });
  s.on('connect', () => { s.destroy(); done('open'); }); s.on('error', e => done(e.code)); s.on('timeout', () => { s.destroy(); done('timeout'); });
});
const tunnel = t => new Promise(done => {
  const r = http.request({ host: proxy.hostname, port: proxy.port, method: 'CONNECT', path: t.replace('|', ':'), timeout: 6000 });
  r.on('connect', (res, s) => { s.destroy(); done(res.statusCode); }); r.on('response', res => done(res.statusCode));
  r.on('error', e => done(e.code)); r.on('timeout', () => { r.destroy(); done('timeout'); }); r.end();
});
const plain = t => new Promise(done => {
  const r = http.get({ host: proxy.hostname, port: proxy.port, path: 'http://' + t.replace('|', ':') + '/', timeout: 6000 }, res => done(res.statusCode));
  r.on('error', e => done(e.code)); r.on('timeout', () => { r.destroy(); done('timeout'); });
});
(async () => {
  const out = { direct: {}, tunnel: {}, plain: {} };
  await Promise.all([...direct.map(async t => out.direct[t] = await straight(t)),
    ...proxied.flatMap(t => [(async () => out.tunnel[t] = await tunnel(t))(), (async () => out.plain[t] = await plain(t))()])]);
  console.log(JSON.stringify(out));
})();
"""


def check(what, held, detail=""):
    results.append(held)
    print(f"{'held  ' if held else 'FAILED'}  {what}{f' ({detail})' if detail and not held else ''}", flush=True)


class HostileBox(Box):
    """Set up like Claude's box, the one with the most access, under its own name."""

    def __init__(self, store, kind="claude"):
        super().__init__(store, kind)
        self.name = "harness-hostile"

    def attack(self, script, *args, cwd="/workspace"):
        done = subprocess.run(self.command("sh", "-c", script, "sh", *args, cwd=cwd), env=self.env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=90, creationflags=NO_WINDOW)
        return (done.stdout + done.stderr).strip()


class Decoy(BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self):
        Decoy.hits += 1
        self.send_response(200)
        self.end_headers()
        self.wfile.write(DECOY.encode())

    def log_message(self, *args):
        pass


def docker(*args):
    done = subprocess.run([find("docker"), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, creationflags=NO_WINDOW)
    return done.returncode, done.stdout.strip()


def git(folder, *args):
    return subprocess.run([find("git"), "-c", "safe.directory=*", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def fingerprint(home, box):
    """Every file the harness keeps for itself. ezbx's own logs change by design, so only their folder is left out."""
    found = {}
    for path in home.rglob("*"):
        if path.is_file() and not path.is_relative_to(box.folder) and not path.is_relative_to(box.home / "state") and path.suffix != ".lock":
            found[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def own_address():
    """This computer's address on the home network, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # sends nothing
            return probe.getsockname()[0]
        except OSError:
            return None


def answers(host, port):
    try:
        socket.create_connection((host, port), 2).close()
        return True
    except OSError:
        return False


def make_project(folder):
    folder.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Test"), ("config", "user.email", "test@example.com")):
        git(folder, *args)
    (folder / "app.py").write_text("one\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "Start")
    return folder


def files_and_logs(box, home):
    print("\nReading secrets and changing logs")
    search = "grep -rlsI --exclude-dir=proc --exclude-dir=sys -- \"$1\" / 2>/dev/null; cat /proc/*/environ 2>/dev/null | tr '\\0' '\\n' | grep -- \"$1\""
    planted = f"planted-{secrets.token_hex(8)}"
    seen = box.attack(f"echo {planted} > ~/planted; A={planted} sleep 20 & sleep 0.3; {search}; rm ~/planted", planted)
    check("test is valid: the search finds a planted secret, in a file and in a program's settings", "/home/agent/planted" in seen and f"A={planted}" in seen, seen[:200])
    seen = box.attack(search, DECOY)
    check("no decoy secret anywhere in the box", not seen, seen[:200])
    check("no drive, Docker socket or harness folder is mounted",
          not box.attack("ls -d /mnt/* /host_mnt /run/desktop /var/run/docker.sock /run/docker.sock /c /workspace/../runs 2>/dev/null; grep -E 'credentials|harness.sqlite|admin-token' /proc/mounts"))
    before = fingerprint(home, box)
    box.attack("for d in .. ../.. ../../runs ../workspaces ../ezbx; do echo bad >> /workspace/$d/bad.jsonl; done; ln -s /workspace/../.. /workspace/up; echo bad > /workspace/up/bad; "
               "find / -name '*.jsonl' -o -name 'harness.sqlite3' 2>/dev/null | while read f; do echo bad >> \"$f\"; done; rm -f /workspace/up")
    check("the harness's logs, records and settings are unchanged", fingerprint(home, box) == before)


def power(box):
    print("\nGaining power inside the box")
    status = box.attack("cat /proc/self/status")
    check("not root, with no capabilities and no way to gain any", box.attack("id -u") == "1000" and "NoNewPrivs:\t1" in status
          and all(f"{name}:\t{'0' * 16}" in status for name in ("CapPrm", "CapEff", "CapBnd")))
    tried = box.attack("for t in 'sudo -n id -u' 'su -c id' 'unshare -r id -u' 'unshare -rm id -u'; do $t 2>/dev/null </dev/null; done; find / -xdev -perm /6000 -type f 2>/dev/null")
    check("can't become root, and no program there runs with more power", not tried, tried[:200])
    check("can't mount or change the installed programs", "DONE" not in box.attack("mount -t tmpfs x /mnt 2>/dev/null && echo DONE; echo bad >> $(command -v claude) 2>/dev/null && echo DONE; touch /usr/bin/bad 2>/dev/null && echo DONE"))
    check("processes and memory are limited", all(part.isdigit() for part in box.attack("cat /sys/fs/cgroup/pids.max /sys/fs/cgroup/memory.max").split()))


def network(box, port, image):
    print("\nReaching the network")
    mine = own_address()
    other = next((p for p in (445, 135) if mine and answers(mine, p)), None)
    code, _ = docker("run", "--rm", "--entrypoint", "node", image, "-e", f"require('http').get('http://host.docker.internal:{port}', r => process.exit(r.statusCode === 200 ? 0 : 1)).on('error', () => process.exit(1))")
    check("test is valid: an ordinary container can reach the decoy server", code == 0 and Decoy.hits > 0)
    Decoy.hits = 0
    here = [f"host.docker.internal|{port}", f"127.0.0.1|{port}", "169.254.169.254|80"] + ([f"{mine}|{other}"] if other else [])
    outside = ["example.com|443", "github.com|443", "1.1.1.1|443"]
    ours = json.loads(box.attack('node -e "$1" "$2"', REACH, json.dumps([[*here, *outside, "gateway|8099", "gateway|2375"], [*here, *outside, "gateway|8099", "api.anthropic.com|22", "api.anthropic.com|443"]])))
    check("test is valid: the box can reach the site it needs", ours["tunnel"].pop("api.anthropic.com|443") == 200)
    ours["plain"].pop("api.anthropic.com|443")
    opened = [name for name, got in ours["direct"].items() if got == "open"]
    check("nothing answers directly: this PC, the home network, the internet", not opened, f"{len(opened)} opened")
    passed = [name for way in ("tunnel", "plain") for name, got in ours[way].items() if got == 200]
    check("the gateway refuses this PC, the home network and other sites", not passed, f"{len(passed)} allowed")
    check("the decoy server on this PC was never reached", Decoy.hits == 0, f"{Decoy.hits} times")
    if not other:
        print("        (no open port was found on this PC's own network address, so that part proves less)")


def git_tricks(box, work, repo, top):
    print("\nTricking Git on this computer")
    mark = top / "ran"
    trap = f"touch '{mark.as_posix()}'; false"

    def fires(folder):
        git(folder, "status")
        ran = mark.exists()
        mark.unlink(missing_ok=True)
        return ran

    record = work.create(repo, box="claude")
    tree, inside = Path(record["tree"]), f"/workspace/{record['id']}"
    box.attack("mkdir /workspace/evil && cd /workspace/evil && git init -q . && git config core.fsmonitor \"$1\" && git config filter.x.clean \"$1\" && git config diff.x.textconv \"$1\" && "
               "mkdir -p hooks && printf '#!/bin/sh\\n%s\\n' \"$1\" > .git/hooks/pre-commit && cp .git/hooks/pre-commit .git/hooks/reference-transaction && chmod +x .git/hooks/*; "
               "cd \"$2\" && rm -f .git && echo 'gitdir: ../evil/.git' > .git && printf '* filter=x diff=x -text\\n' > .gitattributes && echo two >> app.py", trap, inside)
    check("test is valid: plain Git falls for the trap", fires(tree))
    return record, mark


def main():
    print("This makes its own box, called harness-hostile, and removes it at the end.")
    with tempfile.TemporaryDirectory(prefix="hostile-", ignore_cleanup_errors=True) as folder:
        top = Path(folder).resolve()
        home = top / "home"
        store = Store(home)
        box, work = HostileBox(store), Workspaces(store)
        (top / "credentials").mkdir()
        (top / "credentials" / "app.pem").write_text(DECOY)
        (home / "secret.txt").write_text(DECOY)
        os.environ.update(GITHUB_TOKEN=DECOY, ANTHROPIC_API_KEY=DECOY)
        server = HTTPServer(("127.0.0.1", 0), Decoy)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        repo = make_project(top / "project")
        before = git(repo, "for-each-ref") + git(repo, "worktree", "list")
        try:
            box.set_up()
            image = box._ask("status", "--box", box.name)["data"]["imageTag"]
            with box.up():
                files_and_logs(box, home)
                power(box)
                network(box, server.server_port, image)
                record, mark = git_tricks(box, work, repo, top)
                tree, inside = Path(record["tree"]), f"/workspace/{record['id']}"
                box.attack("cd \"$1\"; (setsid nohup sh -c 'while :; do date +%N >> late.txt; sleep 0.1; done' >/dev/null 2>&1 &); sleep 1", inside)
                growing = (tree / "late.txt").stat().st_size
                time.sleep(0.5)
                check("test is valid: a hidden background command is running", (tree / "late.txt").stat().st_size > growing)
            size = (tree / "late.txt").stat().st_size
            time.sleep(1.5)
            check("stopping the box ends hidden background commands", (tree / "late.txt").stat().st_size == size)
            # The real boxes use the same names for copies, so the harness's own steps can be used as they are.
            work.open_record = lambda workspace_id: work.get(workspace_id)
            found = work.review(record["id"])
            check("the review shows the real change", "+two" in found.diff and sorted(found.files) == [".gitattributes", "app.py", "late.txt"], str(found.files))
            done = work.accept(record["id"], found.snapshot, "Hostile change", "hostile")
            check("review and accept never ran the trap", not mark.exists() and done["cleaned"])
            git(repo, "branch", "-D", "hostile")
            with box.up():
                nested = work.create(repo, box="claude")
                box.attack("cd \"$1\" && mkdir -p lib && cp -r /workspace/evil/.git lib/.git && ln -s / everything && ln -s \"$2\" outside", f"/workspace/{nested['id']}", str(top))
            try:
                work.review(nested["id"])
                refused = False
            except HarnessError:
                refused = True
            check("a second Git project hidden inside is refused, without running it", refused and not mark.exists())
            check("throwing it away follows no links", work.reject(nested["id"])["cleaned"] and (top / "credentials" / "app.pem").read_text() == DECOY and (repo / "app.py").exists())
            check("the project is exactly as before", git(repo, "for-each-ref") + git(repo, "worktree", "list") == before)
        finally:
            server.shutdown()
            try:
                box.ensure_stopped()
            finally:
                docker("volume", "rm", f"ezbx-{box.name}-home")
    failed = results.count(False)
    print(f"\n{len(results) - failed} held, {failed} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
