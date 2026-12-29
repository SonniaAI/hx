"""Speaks to the servers behind the gateway, over MCP (Model Context Protocol): a program on this machine, or an address on the web.

A server gets the few variables that every program needs and those that you have named for it, not everything that lies in your environment.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
import http.client
import itertools
import json
import os
import re
import socket
import subprocess
import threading
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from . import __version__

VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LOCAL = ("127.0.0.1", "localhost", "::1")
PLAIN = ("HOME", "LOGNAME", "PATH", "SHELL", "TERM", "USER", "LANG", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
IDLE_S = 900  # so long a server on the web may say nothing during a call
UNKNOWN = -32601


class Failed(Exception):
    """The server did not answer. sent: the call may have reached it, so nobody knows whether it was carried out. again: a new connection may help"""
    def __init__(self, text: str, sent: bool = False, again: bool = False) -> None:
        super().__init__(text)
        self.sent, self.again = sent, again


class Said(Exception):
    """the server answers with an error of the protocol, which is passed on as it is"""
    def __init__(self, error: dict[str, Any]) -> None:
        super().__init__(str(error.get("message") or "error"))
        self.error = error


class Cancelled(Exception):
    """the agent does not want the answer any more"""


class Pending:
    """a question to a server that has no answer yet"""
    def __init__(self) -> None:
        self.done, self.answer, self.failed = threading.Event(), {}, None

    def end(self, answer: dict[str, Any] | None = None, failed: Exception | None = None) -> None:
        if not self.done.is_set():
            self.answer, self.failed = answer or {}, failed
            self.done.set()


def variables(names: list[str]) -> dict[str, str]:
    """the values of the variables that a server needs; they are only ever read here"""
    missing = [n for n in names if n not in os.environ]
    if missing:
        raise Failed(f"it needs {', '.join(missing)}, which is not set in the environment of the gateway")
    return {n: os.environ[n] for n in names}


class Server:
    """What both kinds have in common. heard(method, params): what the server says without being asked"""

    def __init__(self, name: str, settings: dict[str, Any], heard: Callable[[str, dict[str, Any]], None] = lambda *_: None) -> None:
        self.name, self.settings, self.heard = name, settings, heard
        self.numbers, self.pending, self.open = itertools.count(1), {}, False
        self.version = VERSIONS[0]

    def _connect(self) -> None:
        raise NotImplementedError

    def _send(self, message: dict[str, Any]) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def connect(self, seconds: float = 60) -> None:
        self._connect()
        self.open = True
        try:
            got = self.request("initialize", {"protocolVersion": VERSIONS[0], "capabilities": {}, "clientInfo": {"name": "hx-gateway", "version": __version__}}, seconds=seconds)
            if got.get("protocolVersion") not in VERSIONS:
                raise Failed(f"it uses the protocol version {str(got.get('protocolVersion'))[:40]!r} of MCP, which HX does not support")
            self.version = got["protocolVersion"]
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except BaseException:
            self.close()
            raise

    def begin(self) -> tuple[int, Pending]:
        number = next(self.numbers)
        self.pending[number] = Pending()
        return number, self.pending[number]

    def request(self, method: str, params: dict[str, Any], seconds: float | None = None, begun: tuple[int, Pending] | None = None) -> dict[str, Any]:
        number, waits = begun or self.begin()
        try:
            self._send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
            if not waits.done.wait(seconds):
                raise Failed(f"it has not answered for {seconds:.0f} seconds", sent=True)
        finally:
            self.pending.pop(number, None)
        if waits.failed:
            raise waits.failed
        if isinstance(waits.answer.get("error"), dict):
            raise Said(waits.answer["error"])
        result = waits.answer.get("result")
        if not isinstance(result, dict):
            raise Failed("its response is not valid MCP", sent=True)
        return result

    def cancel(self, number: int, reason: str) -> None:
        waits = self.pending.get(number)
        if waits:
            waits.end(failed=Cancelled())
            try:
                self._send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": number, "reason": reason}})
            except Failed:
                pass

    def lost(self, text: str) -> None:
        """the connection is gone, and with it every answer that was still to come"""
        self.open = False
        for waits in list(self.pending.values()):
            waits.end(failed=Failed(text, sent=True, again=True))

    def _got(self, x: Any) -> None:
        for m in x if isinstance(x, list) else [x]:
            if not isinstance(m, dict):
                continue
            if "method" not in m:
                waits = self.pending.get(m.get("id")) if isinstance(m.get("id"), int) else None
                if waits:
                    waits.end(m)
            elif "id" in m:  # the server asks for something. The gateway has offered nothing, so only a sign of life is answered
                self._send({"jsonrpc": "2.0", "id": m["id"], **({"result": {}} if m["method"] == "ping" else {"error": {"code": UNKNOWN, "message": "the HX gateway passes on tools only"}})})
            else:
                self.heard(str(m["method"]), m["params"] if isinstance(m.get("params"), dict) else {})

    def tools(self, seconds: float = 60) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        cursor: Any = None
        for _ in range(100):
            got = self.request("tools/list", {"cursor": cursor} if cursor else {}, seconds=seconds)
            out += [t for t in got.get("tools") or [] if isinstance(t, dict)]
            cursor = got.get("nextCursor")
            if not cursor:
                return out
        raise Failed("the pagination of its tool list does not terminate")


class Program(Server):
    """a server that runs here and speaks over its input and output, one message in a line"""

    def _connect(self) -> None:
        env = {k: v for k, v in os.environ.items() if k in PLAIN or k.startswith("LC_")} | variables(self.settings.get("env") or [])
        try:
            self.process = subprocess.Popen(self.settings["command"], cwd=self.settings.get("folder") or None, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except (OSError, ValueError) as exc:
            raise Failed(f"it cannot be started ({exc})") from None
        self.writing = threading.Lock()
        threading.Thread(target=self._read, args=(self.process,), daemon=True).start()

    def _read(self, process: subprocess.Popen[bytes]) -> None:
        try:
            for line in process.stdout or ():
                try:
                    x = json.loads(line)
                except (ValueError, RecursionError):  # some programs print a greeting
                    continue
                try:
                    self._got(x)
                except Failed:
                    break
        except (OSError, ValueError):
            pass
        if process is self.process:
            self.lost("the server has ended")

    def _send(self, message: dict[str, Any]) -> None:
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8", "surrogatepass") + b"\n"
        try:
            with self.writing:
                assert self.process.stdin
                self.process.stdin.write(data)
                self.process.stdin.flush()
        except (OSError, ValueError):
            self.open = False
            raise Failed("the server has ended", sent=True, again=True) from None

    def close(self) -> None:
        self.open = False
        process = getattr(self, "process", None)
        if process is None:
            return
        try:
            process.stdin.close()
        except OSError:
            pass
        for end in (lambda: None, process.terminate, process.kill):
            end()
            try:
                process.wait(2)
                return
            except subprocess.TimeoutExpired:
                continue


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:
        """a redirect would carry the token to another address"""
        return None


def fine_address(url: str) -> str:
    """why this address is not taken, or nothing"""
    try:
        at = urllib.parse.urlsplit(url)
        host = at.hostname
    except ValueError:
        return "This is not a valid URL."
    if at.scheme != "https" and not (at.scheme == "http" and host in LOCAL):
        return "A server URL must begin with https:// (http:// is accepted only for localhost)."
    if at.username or at.password:
        return "The URL must not contain credentials. Name the environment variable that holds the token: --bearer NAME"
    return "" if host else "This is not a valid URL."


class Web(Server):
    """a server at an address (streamable HTTP): every message is a POST, and the answer is one message or a stream of them"""

    session = ""

    def _connect(self) -> None:
        why = fine_address(self.settings["url"])
        if why:
            raise Failed(why)
        self.session, self.version = "", VERSIONS[0]
        named = dict(self.settings.get("headers") or {})
        values = variables([*named.values(), *[self.settings["bearer"]] * bool(self.settings.get("bearer"))])
        self.headers = {k: values[v] for k, v in named.items()} | ({"Authorization": f"Bearer {values[self.settings['bearer']]}"} if self.settings.get("bearer") else {})

    def _open(self, method: str, data: bytes | None = None, seconds: float = IDLE_S) -> Any:
        headers = self.headers | {"Accept": "text/event-stream" if method == "GET" else "application/json, text/event-stream", "User-Agent": f"hx/{__version__}", "MCP-Protocol-Version": self.version}
        headers |= ({"Content-Type": "application/json"} if data is not None else {}) | ({"Mcp-Session-Id": self.session} if self.session else {})
        return urllib.request.build_opener(_NoRedirect).open(urllib.request.Request(self.settings["url"], data, headers, method=method), timeout=seconds)

    def _send(self, message: dict[str, Any]) -> None:
        number = message.get("id") if "method" in message else None
        if number is None:
            self._post(message, None)
        else:
            threading.Thread(target=self._ask, args=(message, self.pending.get(number)), daemon=True).start()

    def _ask(self, message: dict[str, Any], waits: Pending | None) -> None:
        try:
            self._post(message, waits)
            if waits:
                waits.end(failed=Failed("it closed the connection without a response", sent=True))
        except (Failed, Said) as exc:
            if waits:
                waits.end(failed=exc)

    def _post(self, message: dict[str, Any], waits: Pending | None) -> None:
        try:
            with self._open("POST", json.dumps(message, separators=(",", ":"), allow_nan=False).encode()) as r:
                if message.get("method") == "initialize":
                    self.session = r.headers.get("Mcp-Session-Id") or ""
                if r.headers.get_content_type() == "text/event-stream":
                    for x in events(r):
                        self._got(x)
                        if waits and waits.done.is_set():
                            break
                elif body := r.read():
                    self._got(json.loads(body))
            if message.get("method") == "notifications/initialized":
                threading.Thread(target=self._listen, daemon=True).start()
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and self.session:
                self.open = False
                raise Failed("it no longer knows this session", again=True) from None
            try:
                error = json.loads(exc.read(200_000)).get("error")
            except (OSError, ValueError, AttributeError):
                error = None
            if isinstance(error, dict) and isinstance(error.get("code"), int):
                raise Said(error) from None
            why = "it rejected the credentials (to pass a token from an environment variable: --bearer NAME)" if exc.code in (401, 403) else f"it returned HTTP {exc.code}"
            raise Failed(why, sent=exc.code >= 500) from None
        except (http.client.HTTPException, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            raise Failed(f"it cannot be reached ({str(reason)[:120] or type(reason).__name__})", sent=not isinstance(reason, (ConnectionRefusedError, socket.gaierror))) from None

    def _listen(self) -> None:
        """hears what the server says without being asked, if it offers that"""
        session, wait = self.session, threading.Event()
        for _ in range(1000):
            if not self.open or self.session != session:
                return
            try:
                with self._open("GET", seconds=3600) as r:
                    if r.headers.get_content_type() != "text/event-stream":
                        return
                    for x in events(r):
                        self._got(x)
            except urllib.error.HTTPError:
                return
            except (Failed, http.client.HTTPException, OSError, ValueError):
                pass
            wait.wait(5)

    def close(self) -> None:
        was, self.open = self.open, False
        if was and self.session:
            try:
                self._open("DELETE", seconds=3).close()
            except (http.client.HTTPException, OSError, ValueError):
                pass


def events(stream: Any) -> Iterator[Any]:
    """the messages in a stream of server-sent events"""
    data: list[str] = []
    for raw in stream:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            text, data = "\n".join(data), []
            if text.strip():
                yield json.loads(text)


def server(name: str, settings: dict[str, Any], heard: Callable[[str, dict[str, Any]], None] = lambda *_: None) -> Server:
    return (Web if settings.get("url") else Program)(name, settings, heard)


def usable(t: dict[str, Any]) -> bool:
    """has this tool a name and a description that rules can work with?"""
    return isinstance(t.get("name"), str) and re.fullmatch(r"[^\x00-\x20`*?\x7f]{1,128}", t["name"]) is not None and isinstance(t.get("inputSchema"), dict)
