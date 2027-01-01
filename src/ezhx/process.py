"""Start other programs without passing on keys, and end them completely."""

import os
import platform
import queue
import shutil
import signal
import subprocess
import threading
from collections import deque

from .core.model import HarnessError

# Everything else stays behind, so an API key can't switch a plan to paid use and no other token leaks.
PASSED_ON = {
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "HOME", "USER", "USERNAME", "LOGNAME",
    "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "CLAUDE_CONFIG_DIR",
}


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def child_env():
    return {name: value for name, value in os.environ.items() if name.upper() in PASSED_ON}


def is_desktop_bundled(kind, path):
    """Return True when path belongs to a desktop app bundle rather than a standalone CLI."""
    if not path:
        return False
    norm = str(path).lower().replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    if kind == "codex":
        return "windowsapps" in parts or "openai.codex" in norm
    if kind == "claude":
        return "/programs/claude/" in norm or "anthropicclaude" in parts or "claude-desktop" in parts or "windowsapps" in parts
    if kind == "agy":
        return ("programs" in parts and "antigravity" in parts) or norm.endswith("/antigravity.exe")
    return False


def detect_desktop_app(kind):
    """Detect a separate desktop app installation (protected; never modified or uninstalled)."""
    if os.name != "nt":
        return {"detected": False, "path": None, "protected": True}
    local = os.environ.get("LOCALAPPDATA") or ""
    if kind == "agy":
        candidate = os.path.join(local, "Programs", "antigravity", "Antigravity.exe")
        if local and os.path.isfile(candidate):
            return {"detected": True, "path": candidate, "protected": True}
    elif kind == "claude":
        for rel in (("AnthropicClaude", "claude.exe"), ("Programs", "claude-desktop", "Claude.exe"),
                    ("Programs", "Claude", "Claude.exe")):
            candidate = os.path.join(local, *rel)
            if local and os.path.isfile(candidate):
                return {"detected": True, "path": candidate, "protected": True}
        apps = os.path.join(local, "Microsoft", "WindowsApps")
        if local and os.path.isdir(apps):
            try:
                for entry in os.listdir(apps):
                    if "claude" in entry.lower():
                        return {"detected": True, "path": os.path.join(apps, entry), "protected": True}
            except OSError:
                pass
    elif kind == "codex":
        apps = os.path.join(local, "Microsoft", "WindowsApps")
        if local and os.path.isdir(apps):
            try:
                for entry in sorted(os.listdir(apps)):
                    low = entry.lower()
                    if low.startswith("openai.codex_") or low in ("codex-core-command-runner.exe", "codex-chrome-native-host.exe"):
                        return {"detected": True, "path": os.path.join(apps, entry), "protected": True}
            except OSError:
                pass
    return {"detected": False, "path": None, "protected": True}


def find(name):
    """The full path of an installed program, or None. Never one that is only in the current folder."""
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"  # Windows would look there first
    if os.name == "nt" and name in ("codex", "claude", "agy"):
        import json
        from .core.store import default_home
        folder = default_home() / "cli" / name
        try:
            record = json.loads((folder / "install.json").read_text(encoding="utf-8"))
            binary = (folder / record["exe"]).resolve()
            if (record["kind"] == name and binary.name.lower() == name + ".exe"
                    and folder.resolve() == default_home().resolve() / "cli" / name
                    and not is_desktop_bundled(name, binary) and binary.is_relative_to(folder.resolve()) and binary.is_file()):
                return str(binary)
        except (OSError, KeyError, ValueError, TypeError):
            pass
    path = shutil.which(name)
    if path and is_desktop_bundled(name, path):
        path = None  # Desktop-bundled executables are separate protected apps.
    if path and os.path.isabs(path):
        return path
    found = _windows_program(name) if os.name == "nt" else None
    if found and is_desktop_bundled(name, found):
        return None
    return found


def _windows_program(name):
    """Desktop launchers can omit npm and machine installers from PATH."""
    if name == "codex":
        arch = {"AMD64": "x86_64", "ARM64": "aarch64"}.get(platform.machine().upper())
        if not arch:
            return None
        package = "x64" if arch == "x86_64" else "arm64"
        root = os.environ.get("APPDATA")
        tail = ("npm", "node_modules", "@openai", "codex", "node_modules", "@openai", f"codex-win32-{package}",
                "vendor", f"{arch}-pc-windows-msvc", "bin", "codex.exe")
    elif name in ("claude", "agy"):
        root = os.environ.get("LOCALAPPDATA")
        arch = "arm64" if platform.machine().upper() == "ARM64" else "x64"
        tail = (("agy", "bin", "agy.exe") if name == "agy" else
                ("ezhx", "claude", "node_modules", "@anthropic-ai", f"claude-code-win32-{arch}", "claude.exe"))
    elif name in ("git", "node"):
        root = os.environ.get("ProgramFiles")
        tail = ("Git", "cmd", "git.exe") if name == "git" else ("nodejs", "node.exe")
    else:
        return None
    if root and os.path.isabs(root):
        candidate = os.path.join(root, *tail)
        if os.path.isfile(candidate):
            return candidate
    return None


def track_tree(process):
    """Keep descendants together even when taskkill cannot enumerate them."""
    if os.name != "nt":
        return
    import weakref
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.CreateJobObjectW(None, None))
    if handle and kernel.AssignProcessToJobObject(handle, wintypes.HANDLE(int(process._handle))):
        process._ezhx_job = kernel, handle
        weakref.finalize(process, kernel.CloseHandle, handle)
        return
    if handle:
        kernel.CloseHandle(handle)
    return None


def stop_tree(process):
    """End a program and everything it started. Elsewhere than Windows, it needs a session of its own."""
    if os.name == "nt":
        job = getattr(process, "_ezhx_job", None)
        if job and job[0].TerminateJobObject(job[1], 1):
            return
        subprocess.run([find("taskkill") or "taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        if process.poll() is None:
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class Process:
    """A program that talks in lines of text."""

    def __init__(self, command, folder, env=None):
        own_group = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        try:
            self._process = subprocess.Popen(command, cwd=folder, env=env or child_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **own_group)
        except OSError as error:
            raise HarnessError(f"{os.path.basename(command[0])} couldn't start.") from error
        track_tree(self._process)
        self._lines, self._errors, self._stopping = queue.Queue(), deque(maxlen=20), threading.Lock()
        self._readers = [threading.Thread(target=self._read, daemon=True), threading.Thread(target=self._read_errors, daemon=True)]
        for reader in self._readers:
            reader.start()

    def _read(self):
        for line in self._process.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _read_errors(self):
        self._errors.extend(self._process.stderr)

    def lines(self, seconds=None):
        """Each line as it arrives. With a limit, gives up when that many seconds pass without one."""
        waited = 0
        while True:
            try:
                line = self._lines.get(timeout=0.2)  # short waits, because Windows can't deliver Ctrl+C during a long one
            except queue.Empty:
                waited += 0.2
                if seconds and waited >= seconds:
                    raise HarnessError("The program stopped answering.") from None
                continue
            if line is None:
                self._lines.put(None)
                return
            waited = 0
            yield line

    def send(self, line):
        try:
            self._process.stdin.write(line + "\n")
            self._process.stdin.flush()
        except (OSError, ValueError) as error:
            raise HarnessError("The program closed before it was finished.") from error

    def close_input(self):
        self._process.stdin.close()

    def last_error(self):
        self._readers[1].join(1)
        return " ".join("".join(self._errors).split())[-300:]

    def stop(self):
        """End the program and everything it started."""
        with self._stopping:
            if self._process.poll() is None:
                stop_tree(self._process)
                try:
                    self._process.wait(10)
                except subprocess.TimeoutExpired as error:
                    raise HarnessError("The program didn't stop.") from error
            for reader in self._readers:
                reader.join(5)
            for pipe in (self._process.stdin, self._process.stdout, self._process.stderr):
                try:
                    pipe.close()
                except OSError:
                    pass
