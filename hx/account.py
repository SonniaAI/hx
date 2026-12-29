"""Your account at hx.sonnia.ai. HX works without one. With one you get rules of your own and of your team, rules learned from what became
of earlier changes, and an overview over all machines.

What an account adds to what HX sends (traces of requests are separate and need no account, see traces.py):

    a request that has ended      when, what sort, how long, what it cost, which models, how many files and remarks, which rules spoke, your verdict
    learning                      for every changed file what became of it, with numbers in the place of folders and names (d1, e2)
    rules                         the text of your own rules, because you keep them there
    tools behind hx gateway       names and types of their arguments, no values

https://hx.sonnia.ai/docs/privacy/ has an example of each.
"""
from __future__ import annotations

from collections.abc import Callable
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from . import __version__, place
from .rules import coding, safety_question
from .words import an

LOCAL = ("127.0.0.1", "localhost", "::1")
FRESH_S, OLDEST_S = 6 * 3600, 7 * 86400  # rules are fetched again after six hours; required ones hold for a week without a connection


class AccountError(RuntimeError):
    def __init__(self, text: str, status: int = 0, more: dict[str, Any] | None = None) -> None:
        super().__init__(text)
        self.status, self.more = status, more or {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:
        """A redirect would carry the key to another address."""
        return None


def address() -> str:
    url = (os.environ.get("HX_URL") or "https://hx.sonnia.ai").rstrip("/")
    at = urllib.parse.urlsplit(url)
    if at.scheme != "https" and not (at.scheme == "http" and at.hostname in LOCAL):
        raise AccountError("The URL of the HX server must begin with https://")
    return url


def mine() -> dict[str, Any]:
    """the account that this machine is connected to"""
    d = place.read(place.home() / "account.json")
    return d | {"key": os.environ["HX_KEY"]} if os.environ.get("HX_KEY") else d


def call(method: str, path: str, body: dict[str, Any] | None = None, seconds: float = 30, key: str | None = None) -> dict[str, Any]:
    key = mine().get("key", "") if key is None else key
    headers = {"Content-Type": "application/json", "User-Agent": f"hx/{__version__}"} | ({"Authorization": f"Bearer {key}"} if key else {})
    data = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
    try:
        with urllib.request.build_opener(_NoRedirect).open(urllib.request.Request(address() + path, data, headers, method=method), timeout=seconds) as r:
            x = json.loads(r.read(8_000_000) or b"{}")
            return x if isinstance(x, dict) else {}
    except urllib.error.HTTPError as exc:
        try:
            x = json.loads(exc.read(200_000))
        except ValueError:
            x = {}
        text = str(x.get("error") or f"the server returned HTTP {exc.code}")
        raise AccountError("This machine is no longer connected to an account. Reconnect it: hx login" if exc.code == 401 and key else text, exc.code, x) from None
    except (http.client.HTTPException, OSError, ValueError) as exc:
        raise AccountError(f"{address()} cannot be reached ({str(getattr(exc, 'reason', exc))[:120] or type(exc).__name__})") from None


# ------------------------------------------------------------------------------------------------------------------------------------- connecting
def connect(tell: Callable[[str], None], browser: Callable[[str], Any], share_names: bool = False) -> dict[str, Any]:
    """Opens the page where you allow this machine, and waits for it."""
    name = f"{platform.node().split('.')[0][:40] or 'machine'} ({platform.system()})"
    asked = call("POST", "/v1/connect", {"name": name}, key="")
    tell(f"Allow this machine in your browser: {asked['url']}\nCheck that the page shows this code: {asked['code']}")
    browser(asked["url"])
    until = time.time() + min(int(asked.get("until", 900)), 1800)
    while time.time() < until:
        time.sleep(max(1, min(int(asked.get("wait", 3)), 30)))
        try:
            got = call("POST", "/v1/connect/key", {"token": asked["token"]}, key="")
        except AccountError as exc:
            if exc.status == 0:  # the network, not the server
                continue
            raise
        if got.get("key"):
            place.write(place.home() / "account.json", {"key": got["key"], "email": got.get("email", ""), "plan": got.get("plan", "free"), "share_names": share_names}, private=True)
            sync()
            return got
    raise AccountError("The connection was not approved in time. Try again: hx login")


def disconnect() -> None:
    try:
        if mine().get("key"):
            call("DELETE", "/v1/keys/this")
    finally:
        for name in ("account.json", "rules.json", "waiting.jsonl"):
            (place.home() / name).unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------------------------------------------------------ rules
def sync() -> dict[str, Any]:
    """Fetches your rules and those of your team. One program after the other, or a slow one would write older rules over the newer ones of another"""
    at = place.home() / "rules.json"
    with place.locked(at):
        got = call("GET", "/v1/rules")
        kept = {"packs": got.get("packs") or [], "synced": time.time(), "plan": got.get("plan", "")}
        place.write(at, kept, private=True)
    return kept


def kept_rules() -> dict[str, Any]:
    return place.read(place.home() / "rules.json")


def fresh(tell: Callable[[str], None]) -> None:
    """Brings the rules up to date if they are older than six hours. Without a connection the last ones hold; a team's required ones for a week."""
    if not mine().get("key"):
        return
    kept = kept_rules()
    age = time.time() - float(kept.get("synced") or 0)
    if age < FRESH_S:
        return
    try:
        sync()
    except AccountError as exc:
        required = any(p.get("required") for p in kept.get("packs") or [])
        if (required or not kept) and age > OLDEST_S:
            raise AccountError(f"The rules of your team have not been updated for more than a week, so HX is blocked here until it can download them. {exc}") from None
        tell(f"Your rules could not be updated; the previous version stays in force. {exc}")


def packs(allow: list[str] | None = None, safety: bool = True) -> dict[str, Any]:
    """The programs that hold for every command: the safety pack, yours and your team's. allow: questions of the safety pack that you have answered for good."""
    if allow is None:
        from .setup import Setup, SetupError
        try:
            s = Setup.read()
            allow, safety = (s.allow, s.safety) if s else ([], True)
        except SetupError:
            allow = []
    program = coding()["packs"]["safety"]["program"]
    answered = {safety_question(q) for q in allow}
    out = {"coding.safety": program | {"locks": [k for k in program["locks"] if not (k["kind"] == "ask" and k["rule"] in answered)]}} if safety else {}
    for p in kept_rules().get("packs") or []:
        if isinstance(p, dict) and isinstance(p.get("program"), dict):
            out[str(p.get("name") or "yours")] = p["program"]
    return out


# ------------------------------------------------------------------------------------------------------------------------------- what has happened
def _cents(x: Any) -> int | None:
    return None if x is None else round(float(x) * 100)


def row(p: Any, spent: dict[str, Any], small: str, reviewer: str, folder: Path, share_names: bool) -> dict[str, Any]:
    """what the server hears of a request that has ended"""
    import hashlib

    review = next((s for s in reversed(p.state().get("log") or []) if s.get("step") == "review"), {})
    fate = list((p["fate"] or {}).values())
    try:
        decided = [json.loads(line) for line in (p.at / "decisions.jsonl").read_text(encoding="utf-8").splitlines()][:200]
    except OSError:
        decided = []
    return {
        "id": p["id"], "began": p["began"], "kind": p["kind"] or "", "status": p["status"], "minutes": round(p["minutes"] or 0, 2), "cents": None if p["dollars"] is None else round(p["dollars"] * 100, 2),
        "small": small, "reviewer": reviewer, "small_cents": _cents((spent.get(small) or {}).get("dollars")), "reviewer_cents": _cents((spent.get(reviewer) or {}).get("dollars")),
        "files": len(p["files"] or []), "remarks": len(review.get("points") or []), "counted": len(review.get("kept") or []),
        "kept": fate.count("kept"), "edited": fate.count("edited"), "taken_back": len(p["files"] or []) if p["undone"] else fate.count("taken back"), "verdict": p["verdict"] or "",
        "project": folder.name[:60] if share_names else hashlib.sha256(str(folder).encode()).hexdigest()[:8],
        "decisions": [{k: str(d.get(k) or "")[:120] for k in ("time", "action", "pack", "rule", "kind", "outcome")} for d in decided],
    }


def _pending(path: Path) -> list[dict[str, Any]]:
    """Only the local queue contains the folder and opt-in time, never the overview payload."""
    try:
        old = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    except (OSError, ValueError):
        return []
    return [x for x in old if isinstance(x, dict) and isinstance(x.get("folder"), str) and x["folder"] and x.get("consent") and isinstance(x.get("row"), dict) and x["row"].get("id")]


def _queue(path: Path, entries: list[dict[str, Any]]) -> None:
    if entries:
        place.write(path, "".join(json.dumps(x) + "\n" for x in entries), private=True)
    else:
        path.unlink(missing_ok=True)


def drop_pending(folder: Path | None = None) -> None:
    path = place.home() / "waiting.jsonl"
    with place.locked(path):
        _queue(path, [x for x in _pending(path) if folder is not None and not Path(x["folder"]).is_relative_to(folder)])


def report(row: dict[str, Any], folder: Path, since: float) -> None:
    """Retry only records covered by the current consent, including that of their original project."""
    from . import traces

    path = place.home() / "waiting.jsonl"
    with place.locked(path):
        if not since or since != traces.consent(folder):
            return
        old = _pending(path)
        old.append({"row": row, "folder": str(folder.resolve()), "consent": since})
        pending = list({x["row"]["id"]: x for x in old if x["consent"] == traces.consent(x["folder"])}.values())[-500:]
        if not pending:
            return
        try:
            call("POST", "/v1/requests", {"rows": [x["row"] for x in pending]}, seconds=8)
        except AccountError:
            _queue(path, pending)
        else:
            path.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------------------------------------------------------- learning
class Names:
    """numbers in the place of folders, endings and file names"""

    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {"d": [], "e": [], "n": []}

    def number(self, letter: str, text: str) -> str:
        if text not in self.lists[letter]:
            self.lists[letter].append(text)
        return f"{letter}{self.lists[letter].index(text) + 1}"

    def text(self, name: str) -> str:
        return self.lists[name[0]][int(name[1:]) - 1]


def cases(past: list[Any], names: Names) -> list[dict[str, Any]]:
    """for every file that a request has changed: what became of it"""
    out = []
    for p in past:
        if p["status"] != "done" or not p["files"]:
            continue
        diff = (p.at / "change.diff").read_text(encoding="utf-8", errors="replace") if (p.at / "change.diff").is_file() else ""
        new = set(re.findall(r"^diff --git a/.* b/(.*)\nnew file mode", diff, re.M))
        gone = set(re.findall(r"^diff --git a/.* b/(.*)\ndeleted file mode", diff, re.M))
        for f in p["files"][:200]:
            fate = "taken back" if p["undone"] else (p["fate"] or {}).get(f, "kept")
            path = PurePosixPath(f)
            folders = [str(x) for x in reversed(path.parents) if str(x) != "."]
            out.append({"request": p["id"], "kind": p["kind"] or "", "bad": fate == "taken back" or p["verdict"] == "bad", "edited": fate == "edited", "new": f in new, "deleted": f in gone, "many": len(p["files"]),
                        "in": [names.number("d", x) for x in folders], "ending": names.number("e", path.suffix) if path.suffix else "", "name": names.number("n", path.name)})
    return out[-2000:]


def in_words(proposal: dict[str, Any], names: Names) -> str:
    """a learned rule as a sentence, with the real names put back in"""
    def path(before: str, name: str, after: str = "") -> str:
        """in backticks, or in quotation marks if the name has one itself. A star in a name becomes ?, which stands for one character"""
        text = before + name.replace("*", "?") + after
        return f"`{text}`" if "`" not in text and "\\" not in text else '"' + re.sub(r'(["\\\\])', r"\\\1", text) + '"'

    patterns = {"in": lambda v: [path("", names.text(v), "/*")], "ending": lambda v: [path("*", names.text(v))], "name": lambda v: [path("", names.text(v)), path("*/", names.text(v))]}
    others = {"new": lambda v: "it is new" if v else "it is not new", "deleted": lambda v: "it has been deleted" if v else "it has not been deleted", "kind": lambda v: f"the request is {an(v)}", "many": lambda v: f"at least {int(v)} files have changed"}
    places = [" or ".join(patterns[c["what"]](c["is"])) for c in proposal["when"] if c["what"] in patterns]
    when = [*(f"its path is {p}" for p in places[1:]), *(others[c["what"]](c["is"]) for c in proposal["when"] if c["what"] in others)]
    words = [names.text(c["is"]) for c in proposal["when"] if c["what"] in patterns]
    title = re.sub(r"\s+", " ", " and ".join(words)).strip("# ")[:70] or "Changes"
    what = f"changing {places[0] if places else 'a file'}" + (f" if {' and '.join(when)}" if when else "")
    return f"## {title}\nAsk before {what}, because {proposal['bad']} of {proposal['bad'] + proposal['good']} changes like this were taken back so far.\n"
