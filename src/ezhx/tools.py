"""Connected tools: programs or web addresses that give an agent more to work with, such as GitHub.

They speak the Model Context Protocol (MCP). An agent in a box never reaches one directly. It
calls the gate here, which asks you first and then passes the call on. The keys stay out of the box.
A program you add runs on this computer, outside any box, so only add ones you trust. A project
can't add its own: whoever wrote that project would be choosing what runs here.
"""

import base64
import ctypes
import hmac
import json
import os
import queue
import re
import secrets
import shlex
import tempfile
import threading
import tomllib
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__
from .core.model import ABILITIES, Decision, Event, HarnessError
from .core.store import put, read
from .process import Process, child_env, find

NAME, VARIABLE = re.compile(r"[a-z0-9][a-z0-9-]{0,19}"), re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
CALLED = re.compile(r"[A-Za-z0-9_-]{1,64}")  # what every agent accepts as a tool's name
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
START_SECONDS, CALL_SECONDS, ALIVE_SECONDS = 60, 600, 15
SENT, REPLY, KEPT, MOST = 1_000_000, 3_000_000, 2000, 200


# Keys ----------------------------------------------------------------------------------
class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_char))]


def _windows(call, data):
    """Encrypt or decrypt with your Windows account. Another account, or a copy of the file elsewhere, can't read it."""
    if os.name != "nt":
        raise HarnessError("Saving a key needs Windows for now.")
    held, out = ctypes.create_string_buffer(data, len(data)), _Blob()
    given = _Blob(len(data), ctypes.cast(held, ctypes.POINTER(ctypes.c_char)))
    if not getattr(ctypes.windll.crypt32, call)(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(out)):
        raise HarnessError("Windows couldn't lock or unlock that key.")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


def lock(text):
    return base64.b64encode(_windows("CryptProtectData", text.encode())).decode()


def unlock(text):
    return _windows("CryptUnprotectData", base64.b64decode(text)).decode()


# What is set up --------------------------------------------------------------------------
def _load(store):
    try:
        found = json.loads(read(store.home / "tools.json"))
        return {"servers": dict(found["servers"]), "projects": dict(found["projects"]), "presets": dict(found.get("presets", {}))}
    except FileNotFoundError:
        return {"servers": {}, "projects": {}, "presets": {}}
    except (OSError, ValueError, KeyError, TypeError):
        raise HarnessError("The list of connected tools couldn't be read.") from None


def _save(store, found):
    put(store.home / "tools.json", json.dumps(found))
    return listed(store)


def listed(store):
    """What to show. A key itself is never in it."""
    found = _load(store)
    return {"servers": [{"name": name, "where": each["where"], "web": each["web"], "variable": each.get("variable"), "key": bool(each.get("key"))}
                        for name, each in sorted(found["servers"].items())], "projects": found["projects"],
            **({"presets": found["presets"]} if found["presets"] else {})}


def _simple_command(server):
    """Only preview launchers we can represent without dropping settings or showing credentials."""
    if not isinstance(server, dict) or set(server) - {"command", "args", "type", "enabled", "disabled"}:
        return None
    if server.get("type", "stdio") != "stdio" or server.get("enabled", True) is not True or server.get("disabled", False) is not False:
        return None
    command, args = server.get("command"), server.get("args", [])
    if not isinstance(command, str) or not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return None
    if command.lower() in ("cmd", "cmd.exe"):
        # An installed batch launcher. Keep its working folder and suppress cmd AutoRun.
        if len(args) == 2 and args[0].lower() == "/c" and re.fullmatch(
                r"cd /d %LOCALAPPDATA%\\[\w-]+(?:\\[\w-]+)* && \.\\[\w-]+\.(?:bat|cmd)", args[1], re.I | re.ASCII):
            return "cmd.exe /d /c " + args[1]
        return None
    if command in ("npx", "uvx") and args:
        if args[:1] == ["-y"] and command == "npx":
            args = args[1:]
        if len(args) == 1 and re.fullmatch(r"(?:@[\w-]+/)?[\w-]+(?:@[\d.]+)?", args[0], re.ASCII):
            return " ".join([command, *server["args"]])
        return None
    if re.fullmatch(r"(?:[A-Za-z]:\\(?:[\w .()-]+\\)*)?[\w.-]+\.exe", command) and args in ([], ["--stdio"]):
        return " ".join([f'"{command}"', *args])
    return None


def personal_tools():
    """Read user-level MCP lists only on request. Never start a server or return raw config."""
    home = Path.home()
    choices, skipped = [], 0
    for agent, path in (("Claude", home / ".claude.json"), ("Codex", home / ".codex/config.toml"),
                        ("Antigravity", home / ".gemini/config/mcp_config.json")):
        try:
            text = path.read_text(encoding="utf-8-sig")
            config = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
            servers = config.get("mcp_servers" if agent == "Codex" else "mcpServers", {})
            if not isinstance(servers, dict):
                raise ValueError
        except FileNotFoundError:
            continue
        except (OSError, ValueError, AttributeError):
            skipped += 1
            continue
        for name, server in servers.items():
            where = _simple_command(server)
            if where:
                short = re.sub("[^a-z0-9-]+", "-", name.lower()).strip("-")[:20]
                choices.append({"agent": agent, "name": short, "where": where})
            else:
                skipped += 1
    return {"choices": choices, "skipped": skipped}


def parts(command):
    """A typed command as a program that exists and its arguments."""
    try:
        found = [part[1:-1] if len(part) > 1 and part[0] == part[-1] == '"' else part for part in shlex.split(command, posix=False)]
    except ValueError:
        found = []
    program = found and (found[0] if os.path.isabs(found[0]) and os.path.isfile(found[0]) else find(found[0]))
    if not program:
        raise HarnessError("That program wasn't found on this computer.")
    return [program, *found[1:]]


def add(store, name, where, variable=None, key=None):
    """Add or replace one. Adding a program doesn't start it."""
    name, where, variable, key = str(name).strip(), str(where).strip(), str(variable or "").strip(), str(key or "").strip()
    if not NAME.fullmatch(name):
        raise HarnessError("Use a short name with small letters, numbers and dashes, such as github.")
    web = where.lower().startswith(("http://", "https://"))
    if web:
        address = urlsplit(where)
        if address.username or address.password or not address.hostname or (address.scheme != "https" and address.hostname not in ("127.0.0.1", "localhost")):
            raise HarnessError("Use an https:// address without a password in it. Only this computer can use http://.")
    else:
        parts(where)
        if key and not VARIABLE.fullmatch(variable):
            raise HarnessError("Say which setting the program reads its key from, such as GITHUB_TOKEN.")
    if any(ord(letter) < 32 for letter in where + key):
        raise HarnessError("That has a character in it that can't be used.")
    found = _load(store)
    found["servers"][name] = {"where": where, "web": web, **({"variable": variable} if variable and not web else {}), **({"key": lock(key)} if key else {})}
    return _save(store, found)


def remove(store, name):
    found = _load(store)
    found["servers"].pop(name, None)
    for preset in found["presets"].values():
        if name in preset["servers"]:
            preset["servers"].remove(name)
    found["projects"] = {path: kept for path, names in found["projects"].items() if (kept := [each for each in names if each != name])}
    return _save(store, found)


def choose(store, project, name, on):
    """Let one project's agents ask for it, or stop that."""
    found = _load(store)
    if name not in found["servers"]:
        raise HarnessError("Add that first.")
    names = [each for each in found["projects"].get(project, []) if each != name] + ([name] if on is True else [])
    found["projects"].pop(project, None)
    if names:
        found["projects"][project] = names
    return _save(store, found)


STARTERS = {
    "native": {"abilities": ["native", "skills", "memory", "search"], "servers": None},
    "none": {"abilities": [], "servers": []},
    "development": {"abilities": ["skills", "memory"], "servers": []},
    "research": {"abilities": ["search", "skills"], "servers": []},
}


def save_preset(store, name, abilities, servers):
    """Save references only. Permissions stay with each project."""
    if not isinstance(name, str) or not NAME.fullmatch(name) or name in STARTERS or name in ("custom", "standard"):
        raise HarnessError("Use a unique short name like dev or research (up to 20 lowercase letters, digits or dashes).")
    found = _load(store)
    if name in found["presets"]:
        raise HarnessError("That preset already exists. Choose another name.")
    for values, choices in ((abilities, set(ABILITIES) - {"tools"}), (servers, found["servers"])):
        if not isinstance(values, list) or any(not isinstance(v, str) or v not in choices for v in values):
            raise HarnessError("Unknown tool or ability in this preset.")
    found["presets"][name] = {"abilities": sorted(set(abilities)), "servers": sorted(set(servers))}
    return _save(store, found)


def remove_preset(store, name):
    found = _load(store)
    found["presets"].pop(name, None)
    return _save(store, found)


def preset(store, name):
    if name in STARTERS:
        return STARTERS[name]
    try:
        return _load(store)["presets"][name]
    except KeyError:
        raise HarnessError("Unknown tool preset. Save one in the desktop app first.") from None


def chosen(store, project, servers=None):
    found = _load(store)
    return {name: found["servers"][name] for name in found["projects"].get(str(project), []) if name in found["servers"] and (servers is None or name in servers)}


# Talking to one --------------------------------------------------------------------------
class Program:
    """A tool server that runs here and talks over its input and output."""

    def __init__(self, each):
        env = child_env()
        if each.get("key"):
            env[each["variable"]] = unlock(each["key"])
        self._process, self._last, self._waiting, self._lock = Process(parts(each["where"]), tempfile.gettempdir(), env), 0, {}, threading.Lock()
        self._over = False
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self._process.lines():
                try:
                    found = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(found, dict):
                    continue
                if "method" in found:
                    if "id" in found:  # it may not ask for anything back, such as a prompt for a model
                        self._send(id=found["id"], error={"code": -32601, "message": "Not available here."})
                elif "id" in found:
                    with self._lock:
                        place = self._waiting.pop(found.get("id"), None)
                    if place:
                        place.put(found)
        finally:
            with self._lock:
                self._over = True
                for place in self._waiting.values():
                    place.put(None)

    def _send(self, **message):
        self._process.send(json.dumps({"jsonrpc": "2.0", **message}))

    def ask(self, method, params, seconds):
        with self._lock:
            if self._over:
                raise HarnessError("It has stopped running.")
            self._last += 1
            number, place = self._last, queue.Queue()
            self._waiting[number] = place
            self._send(id=number, method=method, params=params)
        try:
            return _answer(place.get(timeout=seconds))
        except queue.Empty:
            raise HarnessError("It took too long to answer.") from None
        finally:
            with self._lock:
                self._waiting.pop(number, None)

    def tell(self, method):
        self._send(method=method)

    def close(self):
        self._process.stop()


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # following one could hand the key to another site


class Web:
    """A tool server at a web address."""

    def __init__(self, each):
        self._url, self._last, self._session, self._version = each["where"], 0, None, None
        self._key, self._lock = unlock(each["key"]) if each.get("key") else None, threading.Lock()
        self._open = urllib.request.build_opener(_Stay).open

    def _post(self, message, seconds):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": f"ezhx/{__version__}",
                   **({"Authorization": f"Bearer {self._key}"} if self._key else {}), **({"Mcp-Session-Id": self._session} if self._session else {}),
                   **({"MCP-Protocol-Version": self._version} if self._version else {})}
        try:
            return self._open(urllib.request.Request(self._url, json.dumps({"jsonrpc": "2.0", **message}).encode(), headers), timeout=seconds)
        except urllib.error.HTTPError as error:
            error.close()
            raise HarnessError("It didn't accept the key." if error.code in (401, 403) else f"It answered with an error ({error.code}).") from None
        except OSError:
            raise HarnessError("It couldn't be reached.") from None

    def ask(self, method, params, seconds):
        with self._lock:
            self._last += 1
            number = self._last
        with self._post({"id": number, "method": method, "params": params}, seconds) as reply:
            self._session = reply.headers.get("Mcp-Session-Id") or self._session
            try:
                if reply.headers.get_content_type() == "text/event-stream":
                    found = self._from_stream(reply, number)
                else:
                    found = json.loads(self._within(reply.read(REPLY + 1)))
            except (OSError, ValueError):
                raise HarnessError("Its answer couldn't be read.") from None
        result = _answer(found)
        if method == "initialize":
            self._version = str(result.get("protocolVersion") or VERSIONS[1])
        return result

    @staticmethod
    def _within(data):
        if len(data) > REPLY:
            raise HarnessError("Its answer was too large.")
        return data

    def _from_stream(self, reply, number):
        size, held = 0, []
        for line in reply:
            size += len(line)
            if size > REPLY:
                raise HarnessError("Its answer was too large.")
            line = line.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("data:"):
                held.append(line[5:].lstrip())
            elif not line and held:
                found, held = json.loads("\n".join(held)), []
                if isinstance(found, dict) and found.get("id") == number and "method" not in found:
                    return found
        return None

    def tell(self, method):
        self._post({"method": method}, START_SECONDS).close()

    def close(self):
        pass


def _answer(found):
    if not isinstance(found, dict):
        raise HarnessError("It closed before it answered.")
    if found.get("error"):
        error = found["error"]
        raise HarnessError(f"It said: {str(error.get('message') if isinstance(error, dict) else error)[:300]}")
    return found.get("result") if isinstance(found.get("result"), dict) else {}


def connect(each):
    """Start one and read what it offers. Returns it and its tools."""
    server = (Web if each["web"] else Program)(each)
    try:
        server.ask("initialize", {"protocolVersion": VERSIONS[1], "capabilities": {}, "clientInfo": {"name": "ezhx", "version": __version__}}, START_SECONDS)
        server.tell("notifications/initialized")
        found, cursor = [], None
        while len(found) < MOST:
            page = server.ask("tools/list", {"cursor": cursor} if cursor else {}, START_SECONDS)
            found += [tool for tool in page.get("tools") or [] if isinstance(tool, dict) and isinstance(tool.get("name"), str)]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return server, found[:MOST]
    except BaseException:
        server.close()
        raise


def _exceeds_size(value, limit):
    """Estimate JSON byte length and bail out as soon as it exceeds limit."""
    total, stack = 0, [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            total += len(item) + 2
        elif isinstance(item, dict):
            total += 2 + len(item) * 2
            for key, val in item.items():
                total += len(str(key)) + 2
                stack.append(val)
        elif isinstance(item, (list, tuple)):
            total += 2 + len(item)
            stack.extend(item)
        else:
            total += 8
        if total > limit:
            return True
    return False


# The gate ------------------------------------------------------------------------------------
class Gate:
    """One address for an agent's tool calls. Nothing is passed on until you say yes."""

    def __init__(self, wanted, notice=lambda text: None):
        self.key, self.news, self._waiting, self._closed, self._lock = secrets.token_urlsafe(32), queue.Queue(), {}, False, threading.Lock()
        self._servers, self.offered, self._count = {}, {}, 0
        for name, each in wanted.items():
            try:
                self._servers[name], found = connect(each)
            except HarnessError as error:
                notice(f"{name} isn't connected for this run. {error}")
                continue
            for tool in found:
                called = f"{name}__{tool['name']}"
                if CALLED.fullmatch(called):
                    # Only these three are passed on. The rest are the server's own claims, such as "this one is safe".
                    self.offered[called] = (name, tool["name"], {"name": called, "description": str(tool.get("description") or "")[:4000],
                                                                 "inputSchema": tool["inputSchema"] if isinstance(tool.get("inputSchema"), dict) else {"type": "object"}})
        gate = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 60

            def log_message(self, *args):
                pass

            def do_POST(self):
                gate._handle(self)

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._http.server_port}/mcp"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *problem):
        self.close()

    def close(self):
        self.release()
        self._http.shutdown()
        self._http.server_close()
        for each in self._servers.values():
            try:
                each.close()
            except HarnessError:
                pass

    def release(self):
        """Answer everything that is still waiting with a no."""
        with self._lock:
            self._closed = True
            waiting = list(self._waiting.values())
        for place in waiting:
            place.put(Decision(False, "The run was stopped."))

    # What comes in -------------------------------------------------------------------------
    def _handle(self, web):
        def reply(status, body=None):
            data = json.dumps(body).encode() if body is not None else b""
            web.send_response(status)
            if data:
                web.send_header("Content-Type", "application/json")
            web.send_header("Content-Length", str(len(data)))
            web.end_headers()
            web.wfile.write(data)

        given, host = web.headers.get("Authorization") or "", (web.headers.get("Host") or "").rsplit(":", 1)[0]
        size = web.headers.get("Content-Length") or ""
        if web.path != "/mcp" or host not in ("127.0.0.1", "localhost") or "Origin" in web.headers or not hmac.compare_digest(given.encode(), f"Bearer {self.key}".encode()):
            web.close_connection = True
            return reply(403)
        if not size.isdigit() or int(size) > SENT:
            web.close_connection = True
            return reply(413)
        try:
            asked = json.loads(web.rfile.read(int(size)))
            method, params, number = asked["method"], asked.get("params") or {}, asked.get("id")
            if not isinstance(params, dict):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            return reply(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "That request wasn't understood."}})
        if "id" not in asked:
            return reply(202)
        if method == "tools/call":
            return self._stream(web, number, params)
        if method == "initialize":
            wanted = params.get("protocolVersion")
            result = {"protocolVersion": wanted if wanted in VERSIONS else VERSIONS[1], "capabilities": {"tools": {}}, "serverInfo": {"name": "tools", "version": __version__}}
        elif method == "tools/list":
            result = {"tools": [shown for _, _, shown in self.offered.values()]}
        elif method == "ping":
            result = {}
        else:
            return reply(200, {"jsonrpc": "2.0", "id": number, "error": {"code": -32601, "message": "Not available here."}})
        reply(200, {"jsonrpc": "2.0", "id": number, "result": result})

    def _stream(self, web, number, params):
        """A call can wait a long time for your answer, so something is sent now and then to keep the line open."""
        web.close_connection = True
        web.send_response(200)
        web.send_header("Content-Type", "text/event-stream")
        web.send_header("Connection", "close")
        web.end_headers()
        done = queue.Queue()
        threading.Thread(target=lambda: done.put(self._call(params)), daemon=True).start()
        try:
            while True:
                try:
                    result = done.get(timeout=ALIVE_SECONDS)
                    break
                except queue.Empty:
                    web.wfile.write(b": waiting\n\n")
                    web.wfile.flush()
            web.wfile.write(f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': number, 'result': result})}\n\n".encode())
            web.wfile.flush()
        except OSError:
            pass  # the agent has gone

    def _call(self, params):
        def said(text, bad=True):
            return {"content": [{"type": "text", "text": text}], "isError": bad}

        found, arguments = self.offered.get(str(params.get("name"))), params.get("arguments") or {}
        if not found or not isinstance(arguments, dict):
            return said("There is no such tool.")
        server, tool, _ = found
        with self._lock:
            if self._closed:
                return said("The run has ended.")
            self._count += 1
            number, place = f"tool-{self._count}-{secrets.token_hex(4)}", queue.Queue()
            self._waiting[number] = place
        shown = {"id": number, "tool": "Connected", "input": {"server": server, "name": tool, "arguments": arguments}, "path": ""}
        self.news.put(Event("tool_started", shown))
        # "each": a yes to everything else in a run doesn't cover this. "reads": the project's files aren't changed.
        self.news.put(Event("approval_needed", {**shown, "reads": True, "each": f"{server}/{tool}"}))
        decision = place.get()
        with self._lock:
            self._waiting.pop(number, None)
        if not decision.allow:
            result = said(f"The answer was no. {decision.note}".strip())
        else:
            try:
                result = self._servers[server].ask("tools/call", {"name": tool, "arguments": arguments}, CALL_SECONDS)
                if _exceeds_size(result, REPLY):
                    result = said("Its answer was too large.")
            except HarnessError as error:
                result = said(str(error))
        words = "\n".join(str(part.get("text") or f"({part.get('type')})") for part in result.get("content") or [] if isinstance(part, dict))
        self.news.put(Event("tool_finished", {"id": number, "worked": not result.get("isError"), "result": words[:KEPT]}))
        return result

    def owns(self, number):
        with self._lock:
            return number in self._waiting

    def answer(self, number, decision):
        with self._lock:
            place = self._waiting.get(number)
        if place:
            place.put(decision)


class Gated:
    """An agent's session, with the gate's questions mixed in as they come."""

    def __init__(self, session, gate):
        self._session, self._gate = session, gate

    def events(self):
        def follow():
            try:
                for event in self._session.events():
                    self._gate.news.put(event)
                self._gate.news.put(None)
            except BaseException as error:
                self._gate.news.put(error)

        threading.Thread(target=follow, daemon=True).start()
        while True:
            try:
                found = self._gate.news.get(timeout=0.2)  # short waits, so Ctrl+C works on Windows
            except queue.Empty:
                continue
            if found is None:
                return
            if isinstance(found, BaseException):
                raise found
            yield found

    def answer(self, request_id, decision):
        (self._gate if self._gate.owns(request_id) else self._session).answer(request_id, decision)

    def stop(self):
        self._gate.release()
        self._session.stop()
