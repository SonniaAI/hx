"""Stands between an agent and the tools of a company, and holds every call to your rules.

    agent  <-- MCP -->  hx gateway serve  <-- MCP -->  the servers with the tools

The agent sees the tools as their servers describe them. A call goes on only after the rules have looked at it; one that a rule forbids never
reaches the server. When in doubt the gateway stays closed: rules that cannot be read, a tool whose description the rules do not know, an argument
of another type, all of that refuses the call and says why.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import queue
import signal
import sys
import threading
import time
from typing import Any

from . import __version__, account, mcp, place
from .arguments import Unfit, compared_with_addresses, facts
from .engine import Fact, Fired, apply
from .guard import ANYWAY, heard, spoken
from .waiting import Waiting, key_of

ANSWER_S = 900  # so long a question waits in the agent's program
START_S = 20  # so long the list of tools waits for servers that are slow to start
QUIET_S = 3  # after this time it says for which ones
SYNC_S = 600  # rules are fetched again after this time
KEEP = ("type", "enum", "const", "required", "$ref")
YES = "allow once"
ABOUT = "Every call goes through HX, which checks it against rules that the user has set. If a call is refused, the answer says why. Do not look for a way round it."


class Closed(Exception):
    """nothing goes through; the message says why"""


# --------------------------------------------------------------------------------------------------------------------- the servers and their tools
def path() -> Path:
    return place.home() / "gateway.json"


def servers() -> dict[str, dict[str, Any]]:
    """name -> how it is reached"""
    if not path().exists():
        return {}
    try:
        got = json.loads(path().read_text(encoding="utf-8"))["servers"]
        if isinstance(got, dict) and all(isinstance(v, dict) for v in got.values()):
            return got
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise Closed(f"{path()} cannot be read")


def reduced(x: Any, deep: int = 0) -> Any:
    """Of the description of a tool only what says which values fit. This is what your account gets to see: names and types, no texts"""
    if deep > 40:
        return {}
    if isinstance(x, list):
        return [reduced(y, deep + 1) for y in x]
    if not isinstance(x, dict):
        return x
    out = {k: x[k] for k in KEEP if k in x} | {k: reduced(x[k], deep + 1) for k in ("items", "anyOf", "oneOf", "allOf") if k in x}
    return out | {k: {str(n): reduced(y, deep + 1) for n, y in x[k].items()} for k in ("properties", "$defs", "definitions") if isinstance(x.get(k), dict)}


def described(t: dict[str, Any]) -> dict[str, Any]:
    """a tool as the account hears of it. mark: another description has another one"""
    notes = t["annotations"] if isinstance(t.get("annotations"), dict) else {}
    out = {"name": t["name"], "inputSchema": reduced(t["inputSchema"]), "annotations": {k: notes[k] for k in ("readOnlyHint", "destructiveHint") if type(notes.get(k)) is bool}}
    return out | {"mark": hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:16]}


def shown(name: str, arguments: Any) -> str:
    """A call as a person reads it. Signs that cannot be seen are written out, so that nothing can hide in it"""
    text = name + (f"({', '.join(f'{k}={json.dumps(v, ensure_ascii=False)}' for k, v in arguments.items())})" if isinstance(arguments, dict) else f"({json.dumps(arguments, ensure_ascii=False)})")
    return "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in text)


# --------------------------------------------------------------------------------------------------------------------------------------- the rules
@dataclass
class Rules:
    """The rules of one pack that are about calls. tools: server/name -> where in a call the facts are. look: rules that somebody has to look at first"""

    name: str
    program: dict[str, Any]
    tools: dict[str, Any]
    look: list[dict[str, Any]]
    used: set[str]
    apart: set[str]  # what the rules compare with e-mail addresses


def rules() -> list[Rules]:
    """The rules that hold for calls. Without an account there are none. With one, a file that cannot be read closes the gateway"""
    files = []
    for name in ("account.json", "rules.json"):
        at = place.home() / name
        if not at.exists():
            files.append(None)
            continue
        try:
            d = json.loads(at.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError("not an object")
        except (OSError, ValueError) as exc:
            raise Closed(f"{at} cannot be read ({str(exc)[:100]})") from None
        files.append(d)
    if files[0] is None and not os.environ.get("HX_KEY"):
        return []
    if files[1] is None or not isinstance(files[1].get("packs"), list):
        raise Closed("the rules of your account have not been downloaded yet. Run: hx rules sync")
    out = []
    for p in files[1]["packs"]:
        try:
            if p.get("required") and time.time() - float(files[1].get("synced") or 0) > account.OLDEST_S:
                raise Closed("the rules of your team have not been updated for more than a week")
            used, about = spoken(p["program"])
            if "call" in about or p.get("look"):
                out.append(Rules(str(p.get("name") or "yours"), p["program"], p.get("tools") or {}, p.get("look") or [], used, compared_with_addresses(p["program"])))
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            raise Closed("a rule pack is corrupt. Run: hx rules sync") from None
    return out


@dataclass
class Tool:
    server: str
    name: str
    raw: dict[str, Any]
    about: dict[str, Any]
    called: str = ""

    @property
    def at(self) -> str:
        return f"{self.server}/{self.name}"

    @property
    def reads(self) -> bool:
        return self.about["annotations"].get("readOnlyHint") is True


@dataclass
class Verdict:
    """why: the call does not happen. asks: rules that want you to be asked. notes: what the agent hears with the answer"""

    why: str = ""
    rule: tuple[str, Fired] | None = None
    asks: list[tuple[str, Fired]] = field(default_factory=list)
    notes: list[tuple[str, Fired]] = field(default_factory=list)


def judge(packs: list[Rules], tool: Tool, arguments: Any, done: set[str], maybe: set[str], minutes: int) -> Verdict:
    """What the rules say about a call. done: tools that were called before and it went well. maybe: calls that are still running, or that ended
    without an answer. Nobody knows about those, so the rules are asked twice, as if they had gone well and as if they had not, and both have to agree"""
    found: dict[tuple[str, str, str], tuple[str, Fired]] = {}
    for p in packs:
        if p.look and not tool.reads:
            rows = "; ".join(f"“{r.get('text') or 'rule'}” ({r.get('why')})" for r in p.look[:3])
            return Verdict(f"HX lets only tools through that read, until the user has looked at {'this rule' if len(p.look) == 1 else 'these rules'}: {rows} He sees more with: hx gateway check")
        entry = p.tools.get(tool.at)
        if not isinstance(entry, dict) or entry.get("mark") != tool.about["mark"]:
            return Verdict(f"The rules have not been read with {'this description' if entry else 'the description'} of `{tool.called}` yet, so HX cannot check the call. The user finds out more with: hx gateway check")
        try:
            sets = facts(entry, arguments, p.used, p.apart)
        except Unfit as exc:
            return Verdict(f"HX cannot check this call, so it does not happen. {exc}")
        for before in [done] if maybe <= done else [done | maybe, done]:
            known: list[Fact] = [("minutes", minutes), *(("called", p.tools[t]["called"]) for t in sorted(before) if t in p.tools)]
            for view in sets:
                for f in apply(p.program, [*view, *known], "call").fired:
                    found.setdefault((p.name, f.rule, f.kind), (p.name, f))
    for name, f in found.values():
        if f.kind == "lock":
            return Verdict(heard("Not allowed", f), (name, f))
    return Verdict(asks=[x for x in found.values() if x[1].kind == "ask"], notes=[x for x in found.values() if x[1].kind == "remind"])


# ------------------------------------------------------------------------------------------------------------------------------------- the gateway
class Behind:
    """a server, its connection and its tools"""

    def __init__(self, name: str, settings: dict[str, Any], gateway: Gateway) -> None:
        self.name, self.settings, self.gateway = name, settings, gateway
        self.lock, self.tools, self.trouble = threading.RLock(), [], ""
        self.news, self.seen, self.turn = 0, 0, threading.Condition()  # how often the server has said that its tools are others, and how much of that is dealt with
        self.link: mcp.Server | None = None

    def open(self) -> mcp.Server:
        """The connection. One that has ended is made again, and then the tools are read again as well: it can be another version"""
        with self.lock:
            if self.link and self.link.open:
                return self.link
            link = mcp.server(self.name, self.settings, lambda method, params: self.gateway.heard(self, method, params))
            upto = self.news
            try:
                link.connect()
                self.link = link
                self.list()
                self.dealt(upto)
            except (mcp.Failed, mcp.Said) as exc:
                link.close()
                self.link, self.trouble = None, str(exc)
                raise exc if isinstance(exc, mcp.Failed) else mcp.Failed(str(exc)) from None
            self.trouble = ""
            return link

    def list(self) -> None:
        assert self.link
        tools: dict[str, Tool] = {}
        for t in self.link.tools():
            if mcp.usable(t) and t["name"] not in tools:
                tools[t["name"]] = Tool(self.name, t["name"], t, described(t))
            else:
                self.gateway.tell(f"{self.name}: skipped a tool with an invalid name or description: {str(t.get('name'))[:60]!r}")
        self.tools = [*tools.values()]

    def dealt(self, upto: int) -> None:
        with self.turn:
            self.seen = max(self.seen, upto)
            self.turn.notify_all()

    def current(self, seconds: float) -> bool:
        """waits until the descriptions are the present ones"""
        with self.turn:
            return self.turn.wait_for(lambda: self.seen >= self.news, seconds)


class Gateway:
    def __init__(self, out: Callable[[dict[str, Any]], None], settings: dict[str, dict[str, Any]] | None = None, tell: Callable[[str], None] | None = None) -> None:
        """out: sends a message to the agent"""
        self.out, self.tell = out, tell or (lambda text: print(f"hx gateway: {text}", file=sys.stderr, flush=True))
        self.behind = {n: Behind(n, s, self) for n, s in (servers() if settings is None else settings).items()}
        self.began, self.lock, self.describing = time.time(), threading.RLock(), threading.Lock()
        self.home = place.home() / "guard" / f"gateway-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
        self.waiting, self.ready, self.started = Waiting(), threading.Event(), threading.Event()
        self.done: set[str] = set()
        self.running: list[str] = []  # calls without an answer: those that run, and those that ended without one
        self.reminded: set[str] = set()
        self.calls: dict[Any, Callable[[str], None]] = {}  # what the agent waits for -> how it is cancelled
        self.questions: dict[str, queue.Queue[dict[str, Any]]] = {}
        self.asks, self.count, self.offered = False, 0, ""

    # starting and ending

    def start(self) -> None:
        threading.Thread(target=self._start, daemon=True).start()

    def _start(self) -> None:
        each = [threading.Thread(target=self._begin, args=(b,), daemon=True) for b in self.behind.values()]
        for t in each:
            t.start()
        began = time.time()
        for until in (began + QUIET_S, began + START_S):
            for t in each:
                t.join(max(0, until - time.time()))
            if waits := [n for n, t in zip(self.behind, each) if t.is_alive()]:
                self.tell(f"No answer yet from {', '.join(waits)}. " + (f"The list of tools waits up to {START_S} s for it." if until == began + QUIET_S else "Its tools are added when it answers."))
        self.started.set()
        self.describe()
        late = [t for t in each if t.is_alive()]
        self.ready.set()
        for t in late:
            t.join()
        if late:
            self.changed()
        while True:
            time.sleep(SYNC_S)
            self.describe()

    def _begin(self, b: Behind) -> None:
        try:
            b.open()
        except mcp.Failed as exc:
            self.tell(f"{b.name}: {exc}")
        except Exception as exc:  # noqa: BLE001  one server that breaks does not take the others with it
            b.trouble = f"{type(exc).__name__}: {str(exc)[:200]}"
            self.tell(f"{b.name}: {b.trouble}")

    def close(self) -> None:
        for b in self.behind.values():
            if b.link:
                b.link.close()

    # the tools

    def tools(self) -> dict[str, Tool]:
        """The tools by the names that the agent uses: a tool keeps its own if no other has it, otherwise it is SERVER__TOOL"""
        out = [t for n in sorted(self.behind) for t in self.behind[n].tools]
        names = [t.name for t in out]
        for _ in range(2):
            names = [f"{t.server}__{t.name}" if names.count(n) > 1 else n for t, n in zip(out, names)]
        for t, n in zip(out, names):
            t.called = n
        return dict(zip(names, out))

    def describe(self) -> None:
        """brings the account's descriptions of the tools up to date, and then the rules"""
        with self.describing:
            try:
                if account.mine().get("key"):
                    describe({b.name: [t.about for t in b.tools] for b in self.behind.values() if b.link})
            except account.AccountError as exc:
                self.tell(f"The rules could not be updated; the previous version stays in force. {exc}")

    def changed(self) -> None:
        """tells the agent if its list of tools is not the present one"""
        self.describe()
        now = json.dumps([t.raw | {"name": n} for n, t in self.tools().items()], sort_keys=True)
        with self.lock:
            other, self.offered = bool(self.offered) and self.offered != now, now if self.offered else ""
        if other:
            self.out({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

    def heard(self, b: Behind, method: str, params: dict[str, Any]) -> None:
        """what a server says without being asked"""
        if method == "notifications/tools/list_changed":
            with b.turn:
                b.news += 1  # calls wait until the new descriptions are here
            threading.Thread(target=self._again, args=(b,), daemon=True).start()
        elif method == "notifications/progress" and b.link:
            token = getattr(b.link, "tokens", {}).get(params.get("progressToken"))
            if token is not None:
                self.out({"jsonrpc": "2.0", "method": method, "params": params | {"progressToken": token}})

    def _again(self, b: Behind) -> None:
        with b.lock:
            upto = b.news
            if b.seen >= upto:  # another thread was faster
                return
            self._read_again(b)
            b.dealt(upto)

    def _read_again(self, b: Behind) -> None:
        try:
            b.list()
        except (mcp.Failed, mcp.Said) as exc:
            self.tell(f"{b.name}: the updated tool list could not be read: {exc}")
            if b.link:
                b.link.close()  # the next call begins from the start
            return
        self.changed()

    # what the agent says

    def handle(self, m: Any) -> None:
        if not isinstance(m, dict):
            self.out({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "one message in a line, please"}})
            return
        method, number, params = m.get("method"), m.get("id"), m["params"] if isinstance(m.get("params"), dict) else {}
        if method is None:
            box = self.questions.get(str(number))
            if box:
                box.put(m)
        elif "id" not in m:
            if method == "notifications/cancelled":
                cancel = self.calls.get(params.get("requestId")) if isinstance(params.get("requestId"), (str, int)) else None
                if cancel:
                    cancel(str(params.get("reason") or ""))
        elif method == "initialize":
            offers = params.get("capabilities") if isinstance(params.get("capabilities"), dict) else {}
            form = offers.get("elicitation")
            self.asks = isinstance(form, dict) and (not form or "form" in form)
            wanted = params.get("protocolVersion")
            self.out({"jsonrpc": "2.0", "id": number, "result": {"protocolVersion": wanted if wanted in mcp.VERSIONS else mcp.VERSIONS[0], "capabilities": {"tools": {"listChanged": True}}, "serverInfo": {"name": "hx-gateway", "version": __version__}, "instructions": ABOUT}})
        elif method == "ping":
            self.out({"jsonrpc": "2.0", "id": number, "result": {}})
        elif not isinstance(number, (str, int)):
            self.out({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "the id has to be a text or a number"}})
        elif method in ("tools/list", "tools/call"):
            stop = threading.Event()
            if method == "tools/call":
                self.calls[number] = lambda _: stop.set()
            threading.Thread(target=self._answer, args=(number, method, params, stop), daemon=True).start()
        else:
            self.out({"jsonrpc": "2.0", "id": number, "error": {"code": mcp.UNKNOWN, "message": f"the HX gateway passes on tools only, not {str(method)[:60]}"}})

    def _answer(self, number: Any, method: str, params: dict[str, Any], stop: threading.Event) -> None:
        try:
            if method == "tools/list":
                self.started.wait()
                tools = self.tools()
                with self.lock:
                    self.offered = json.dumps([t.raw | {"name": n} for n, t in tools.items()], sort_keys=True)
                self.out({"jsonrpc": "2.0", "id": number, "result": {"tools": [t.raw | {"name": n} for n, t in tools.items()]}})
            else:
                self.out({"jsonrpc": "2.0", "id": number, "result": self.call(number, params, stop)})
        except mcp.Said as exc:
            self.out({"jsonrpc": "2.0", "id": number, "error": exc.error})
        except mcp.Cancelled:  # nobody waits for the answer
            pass
        except Exception as exc:  # noqa: BLE001  a gateway that breaks must not open the door
            self.out({"jsonrpc": "2.0", "id": number, "result": refused(f"HX could not check this call against the rules, so it did not go on ({type(exc).__name__}: {str(exc)[:200]}).")})

    # a call

    def record(self, tool: str, arguments: Any, outcome: str, pack: str = "", f: Fired | None = None) -> None:
        """Every decision, on this machine only. If it cannot be written down, the call does not happen"""
        row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "action": "call", "what": shown(tool, arguments)[:2000], "pack": pack, "rule": f.rule if f else "", "kind": f.kind if f else "", "outcome": outcome,
               "because": [list(b) for b in f.because][:20] if f else [], "tool": tool, "arguments": arguments}
        with self.lock:
            self.home.mkdir(parents=True, exist_ok=True)
            with open(self.home / "decisions.jsonl", "a", encoding="utf-8", errors="replace") as out:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")

    def call(self, number: Any, params: dict[str, Any], stop: threading.Event) -> dict[str, Any]:
        name, arguments = str(params.get("name")), params.get("arguments")
        try:
            self.ready.wait()
            for again in (False, True):
                tool = self.tools().get(name)
                if tool is None:
                    raise mcp.Said({"code": -32602, "message": f"Unknown tool: {name[:200]}"})
                b = self.behind[tool.server]
                try:
                    if not (b.link and b.link.open):
                        b.open()
                        self.changed()
                        continue  # it can have other tools now
                    if not b.current(60):
                        return refused(f"The server of `{name}` is changing its tools and does not say to what. Try again later.")
                    return self._through(number, params, arguments, tool, b, stop)
                except mcp.Failed as exc:
                    if exc.again and not exc.sent and not again:
                        continue
                    raise
            tool = self.tools().get(name)
            if tool is None:
                raise mcp.Said({"code": -32602, "message": f"Unknown tool: {name[:200]}"})
            return self._through(number, params, arguments, tool, self.behind[tool.server], stop)
        except mcp.Failed as exc:
            known = self.tools().get(name)
            where = f"the server “{known.server}”" if known else "the server"
            return refused(f"There is no answer from {where}: {exc}. " + ("It is not known whether the call was carried out. Look at what has happened before you repeat it." if exc.sent else "The call was not carried out."))
        finally:
            self.calls.pop(number, None)

    def _through(self, number: Any, params: dict[str, Any], arguments: Any, tool: Tool, b: Behind, stop: threading.Event) -> dict[str, Any]:
        """asks the rules, then you if a rule says so, and passes the call on"""
        name, agreed, taken = tool.called, set(), []
        key = key_of(tool.server, tool.name, tool.about["mark"], arguments)
        while True:
            if stop.is_set():
                raise mcp.Cancelled
            with self.lock:
                try:
                    v = judge(rules(), tool, arguments, self.done, set(self.running), int((time.time() - self.began) / 60))
                except Closed as exc:
                    v = Verdict(f"HX has no rules to check this call with, so nothing goes through: {exc}.")
                if v.why:
                    self.record(name, arguments, "refused", *(v.rule or ()))
                    if taken:
                        self.waiting.give_back(key, shown(name, arguments), taken)
                    return refused(f"{v.why} {ANYWAY}")
                open_ = [(p, f) for p, f in v.asks if (p, f.rule, f.say) not in agreed]
                if not open_:
                    self.record(name, arguments, "passed on")
                    self.running.append(tool.at)
                    break
            named = [[p, f.rule, f.say] for p, f in open_]
            if self.waiting.take(key, named):
                taken += named
                said: bool | None = True
            else:
                said = self._ask(name, arguments, [f for _, f in open_], stop) if self.asks else None
            if stop.is_set() and not said:
                self.record(name, arguments, "withdrawn by the agent")
                raise mcp.Cancelled
            for p, f in open_:
                self.record(name, arguments, {True: "allowed by you", False: "refused by you", None: "waits for you"}[said], p, f)
            why = " ".join(dict.fromkeys(f.say for _, f in open_))
            if said is None:
                w = self.waiting.ask(key, shown(name, arguments), named)
                if w["state"] == "refused":
                    return refused(f"The user has seen this call (number {w['number']}) and said no: {why} {ANYWAY}")
                return refused(f"The user has to allow this call first: {why} It has not happened. It waits under the number {w['number']}. Tell the user what you want to do and why, and that he can allow it once with: hx gateway allow {w['number']}\nAfter that, make the same call with the same arguments again.")
            if not said:
                return refused(f"The user was asked and said no: {why} {ANYWAY}")
            agreed |= {tuple(x) for x in named}
        return self._pass_on(number, params, tool, b, v.notes, stop, lambda: taken and self.waiting.give_back(key, shown(name, arguments), taken))

    def _pass_on(self, number: Any, params: dict[str, Any], tool: Tool, b: Behind, notes: list[tuple[str, Fired]], stop: threading.Event, back: Callable[[], Any]) -> dict[str, Any]:
        link, known, outcome = b.link, False, "no answer"
        arguments = params.get("arguments")
        try:
            if link is None or not link.open:
                known, outcome = True, "not carried out"
                back()
                raise mcp.Failed("the server has ended", again=True)
            begun = link.begin()
            meta = dict(params["_meta"]) if isinstance(params.get("_meta"), dict) else {}
            tokens = link.__dict__.setdefault("tokens", {})
            if meta.get("progressToken") is not None:
                tokens[begun[0]] = meta["progressToken"]
                meta["progressToken"] = begun[0]
            self.calls[number] = lambda reason: link.cancel(begun[0], reason)
            if stop.is_set():
                known, outcome = True, "withdrawn by the agent"
                raise mcp.Cancelled
            try:
                got = link.request("tools/call", {k: x for k, x in params.items() if k != "_meta"} | {"name": tool.name} | ({"_meta": meta} if meta else {}), begun=begun)
            finally:
                tokens.pop(begun[0], None)
            known, outcome = True, "failed" if got.get("isError") else "done"
        except mcp.Said:
            known, outcome = True, "failed"
            raise
        except mcp.Failed as exc:
            if not exc.sent and not known:
                known, outcome = True, "not carried out"
                back()
            raise
        finally:
            with self.lock:
                if known:
                    self.running.remove(tool.at)
                if outcome == "done":
                    self.done.add(tool.at)
            try:
                self.record(tool.called, arguments, outcome)
            except OSError as exc:  # the call has happened, so the agent has to hear its answer
                self.tell(f"The result of a call could not be logged: {exc}")
        told = []
        with self.lock:
            for p, f in notes:
                if f"{p}/{f.rule}" not in self.reminded:
                    self.reminded.add(f"{p}/{f.rule}")
                    told.append({"type": "text", "text": heard("Reminder", f)})
                    self.record(tool.called, arguments, "reminded", p, f)
        return got | {"content": [*(got.get("content") or []), *told]} if told else got

    def _ask(self, name: str, arguments: Any, asks: list[Fired], stop: threading.Event) -> bool | None:
        """Puts the question to you through the agent's program. Nothing if nobody has answered: only a clear yes is one"""
        with self.lock:
            self.count += 1
            number = f"hx-{self.count}"
        box = self.questions[number] = queue.Queue()
        say, what = "\n".join(dict.fromkeys(f.say for f in asks)), shown(name, arguments)
        if len(what) > 4000:
            what = f"{what[:4000]} … ({len(what) - 4000} more characters)"
        self.out({"jsonrpc": "2.0", "id": number, "method": "elicitation/create", "params": {"message": f"HX: a rule asks you.\n{say}\n\n{what}", "requestedSchema": {
            "type": "object", "properties": {"answer": {"type": "string", "title": "This call", "enum": ["refuse", YES]}}, "required": ["answer"]}}})
        until, got = time.time() + ANSWER_S, None
        try:
            while got is None and time.time() < until and not stop.is_set():
                try:
                    got = box.get(timeout=0.2)
                except queue.Empty:
                    continue
        finally:
            self.questions.pop(number, None)
        if got is None:
            self.out({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": number, "reason": "nobody has answered"}})
            return None
        x = got["result"] if isinstance(got.get("result"), dict) else {}
        answer = x["content"].get("answer") if isinstance(x.get("content"), dict) else None
        if x.get("action") == "accept" and answer == YES:
            return True
        return False if x.get("action") == "decline" or answer == "refuse" else None


def refused(why: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": why}], "isError": True}


def describe(now: dict[str, list[dict[str, Any]]], gone: list[str] | None = None, of: str = "you", always: bool = False) -> dict[str, Any]:
    """Sends the descriptions of the tools to the account if it has others, and fetches the rules that were read with them"""
    kept = account.sync()
    own = next((p for p in kept["packs"] if p.get("of") == "you"), {})
    known, at = own.get("tools") or {}, place.home() / "gateway" / "known.json"
    sent = {"email": account.mine().get("email", ""), "servers": {n: sorted(t["mark"] for t in ts) for n, ts in now.items()}}
    same = place.read(at) == sent and (not own or all((known.get(f"{n}/{t['name']}") or {}).get("mark") == t["mark"] for n, ts in now.items() for t in ts))
    if same and not gone and not always and of == "you":
        return {}
    got = account.call("PUT", "/v1/tools", {"of": of, "servers": now, "gone": gone or []})
    if of == "you":
        place.write(at, sent, private=True)
    account.sync()
    return got


def no_number(text: str) -> None:
    """NaN and Infinity are not JSON, and no rule could compare them"""
    raise ValueError(text)


def serve() -> int:
    """what an agent starts: MCP over the input and the output"""
    writing, output = threading.Lock(), sys.stdout.buffer
    sys.stdout = sys.stderr  # nothing else may stand in the output

    def out(m: dict[str, Any]) -> None:
        data = json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogatepass") + b"\n"
        try:
            with writing:
                output.write(data)
                output.flush()
        except (OSError, ValueError):  # the agent has gone
            pass

    def end(*_: Any) -> None:
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, end)
    try:
        g = Gateway(out)
    except Closed as exc:
        print(f"hx gateway: {exc}", file=sys.stderr)
        return 1
    g.start()
    try:
        for line in sys.stdin.buffer:
            if not line.strip():
                continue
            try:
                m = json.loads(line, parse_constant=no_number)
            except (ValueError, RecursionError):  # the second one: a thousand brackets in each other
                out({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "this is not JSON"}})
                continue
            g.handle(m)
    except KeyboardInterrupt:
        pass
    finally:
        g.close()
    return 0
