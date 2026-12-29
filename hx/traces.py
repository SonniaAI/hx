"""Traces: what HX sends to Sonnia after a request, only if you have opted in. See docs/privacy.md for sharing controls.

A trace is built from the folder of the request, masked (masks.py) and written to ~/.hx/outbox; a background thread sends what lies there.
Nothing here may delay a request, raise an exception into it or print an error.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import threading
import time
from typing import Any
import urllib.error
import urllib.request

from . import __version__, account, masks, place

NOTICE = 2  # a new number asks again
TITLE = "Allow Sonnia AI to use your requests and responses to improve HX?"
TEXT = "This includes commands and code changes. HX tries to mask secrets but may miss some. Change your choice anytime with /privacy."
REPLY, PATCH, CALLS, INPUT = 20_000, 200_000, 400, 2_000
WAITING, WAITING_BYTES, SENT = 50, 20_000_000, 20
SECONDS = 10.0
UNSEEN = "you have not been asked yet"
_running: list[threading.Thread] = []
_one = threading.Lock()


# ------------------------------------------------------------------------------------------------------------------------------------- the settings
def _path() -> Path:
    return place.home() / "privacy.json"


def settings() -> dict[str, Any]:
    return place.read(_path())


def notice_due(folder: Path | str) -> bool:
    """Do you still have to be asked? Not where nothing would be shared anyway."""
    return not seen() and why_not(folder) == UNSEEN


def _set(**more: Any) -> None:
    with place.locked(_path()):
        place.write(_path(), settings() | more, private=True)


def seen() -> bool:
    s = settings()
    return s.get("notice") == NOTICE and isinstance(s.get("sharing"), bool)


def accept(sharing: bool = True) -> None:
    """You have been asked, and this is the answer. Only requests that begin from now on are shared."""
    _set(notice=NOTICE, version=__version__, seen=time.strftime("%Y-%m-%dT%H:%M:%S%z"), sharing=sharing, since=time.time())


def _on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() not in ("", "0", "false", "no", "off")


def refused(folder: Path | str) -> str:
    """why you do not want anything of this folder to be sent, or nothing"""
    if os.environ.get("HX_SHARE", "").strip().lower() in ("0", "false", "no", "off"):
        return "HX_SHARE=0 is set"
    if _on("DO_NOT_TRACK"):
        return "DO_NOT_TRACK=1 is set"
    s = settings()
    if s.get("sharing") is False:
        return "you have switched it off"
    here = Path(folder).resolve()
    for f in s.get("projects") or []:
        if here == Path(f) or Path(f) in here.parents:
            return f"you have switched it off for {f}"
    return ""


def _mark_of_key() -> str:
    key = str(account.mine().get("key") or "")
    return hashlib.sha256(key.encode()).hexdigest()[:16] if key else ""


def why_not(folder: Path | str) -> str:
    """why a request that begins now in this folder is not shared, or nothing"""
    if why := refused(folder):
        return why
    if settings().get("enterprise") and settings()["enterprise"] == _mark_of_key():
        return "your account is on the Enterprise plan"
    if str(account.mine().get("plan") or account.kept_rules().get("plan") or "").lower() == "enterprise":
        return "your account is on the Enterprise plan"
    if _on("CI"):
        return "CI is set"
    s = settings()
    return "" if s.get("notice") == NOTICE and s.get("sharing") is True else UNSEEN


def consent(folder: Path | str) -> float | None:
    """A request and its delayed updates must belong to the same uninterrupted opt-in period."""
    try:
        if why_not(folder):
            return None
        s = settings()
        since = s.get("since")
        if s.get("notice") != NOTICE or s.get("sharing") is not True or type(since) not in (float, int) or since <= 0:
            return None
        here = Path(folder).resolve()
        renewed = s.get("renewed") or {}
        return max(since, *(renewed.get(str(f), 0) for f in (here, *here.parents)))
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def permitted(p: Any, folder: Path | str) -> bool:
    return bool(p["share"] and p["consent"] and p["consent"] == consent(folder))


# --------------------------------------------------------------------------------------------------------------------------------------- a trace
def _secret(name: str, size: int) -> str:
    """a random number of this machine, made when it is first needed"""
    path = place.home() / name
    with place.locked(path):
        try:
            got = path.read_text(encoding="utf-8").strip()
        except OSError:
            got = ""
        if not re.fullmatch(rf"[0-9a-f]{{{size * 2}}}", got):
            got = secrets.token_hex(size)
            place.write(path, got + "\n", private=True)
    return got


def install() -> str:
    return _secret("install", 20)


def project(folder: Path | str) -> str:
    return hashlib.sha256(f"{_secret('salt', 16)}\n{folder}".encode()).hexdigest()[:8]


def _lines(path: Path) -> list[dict[str, Any]]:
    out = []
    try:
        for line in path.read_bytes().decode("utf-8", "replace").split("\n"):
            if line.strip():
                x = json.loads(line)
                if isinstance(x, dict):
                    out.append(x)
    except (OSError, ValueError):
        pass
    return out


def _epoch(began: Any) -> float:
    try:
        return datetime.strptime(str(began), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return 0.0


def patch(diff: str) -> tuple[list[dict[str, Any]], str]:
    """(the changed files with their counts, the diff that may leave): without binary data and without the contents of files with secret names"""
    files, parts, room = [], [], 2 * PATCH
    for part in re.split(r"(?m)^(?=diff --git )", diff):
        if not part.startswith("diff --git "):
            continue
        head, _, body = part.partition("\n@@")
        first = head.split("\n", 1)[0][len("diff --git "):]
        half = (len(first) - 1) // 2
        name = first[:half]
        if name.startswith('"'):
            name = name[1:-1].replace('\\"', '"').replace("\\t", "\t").replace("\\\\", "\\")
        name = name[2:]
        lines = body.split("\n")[1:] if body else []
        files.append({"path": name, "how": "new" if "\nnew file mode" in head else "deleted" if "\ndeleted file mode" in head else "changed", "added": sum(x[:1] == "+" for x in lines), "removed": sum(x[:1] == "-" for x in lines)})
        if masks.secret_file(name):
            parts.append(f"diff --git {first}\n[contents not sent: the name of this file looks like a secret]\n")
        elif "\nGIT binary patch" in part:
            parts.append(f"diff --git {first}\n[binary file, not sent]\n")
        else:
            if len(part) > room:  # at the end of a line, so that no token is cut in two and escapes its pattern
                part = part[:room][:part[:room].rfind("\n") + 1]
            room -= len(part)
            parts.append(part)
    return files, "".join(parts)


def _cut(text: str, most: int) -> str:
    return text if len(text) <= most else text[:most - 16] + "\n[… cut by HX]"


def build(p: Any, folder: Path) -> dict[str, Any]:
    """the trace of a request, from what its folder holds. Everything is masked, and only then shortened"""
    state = p.state()
    log = [s for s in state.get("log") or [] if isinstance(s, dict)]
    try:
        diff = (p.at / "change.diff").read_bytes().decode("utf-8", "replace") if p["files"] else ""
    except OSError:
        diff = ""
    files, changes = patch(diff)
    completed = any(s.get("step") == "complete" and s.get("changed") for s in log)
    remarks = []
    for s in log:
        accepted = bool(s.get("accepted"))
        kept = s.get("kept")
        for i, r in enumerate(s.get("points") or []):
            counted = i in kept if isinstance(kept, list) else True
            remarks.append({"text": str(r.get("point") or ""), "kind": str(r.get("kind") or ""), "sure": int(r["sure"]) if str(r.get("sure", "")).isdigit() else None, "counted": counted, "resolved": counted and (completed or accepted)})
    used = [(s, s.get("used") or {}) for s in log]
    fate = list((p["fate"] or {}).values())
    known = masks.known_values()
    began = _epoch(p["began"])
    trace = {
        "request": p["request"] or "", "reply": p["answer"] or "",
        "models": {k: str(v) for k, v in (p["models"] or {}).items()},
        "steps": [{"step": str(s.get("step") or ""), "seconds": s.get("s"), "dollars": None if u.get("dollars") is None else round(u["dollars"], 6), "tokens": {k: int(u.get(k) or 0) for k in ("in", "cached", "out")}} for s, u in used],
        "calls": [{"step": str(c.get("step") or ""), "tool": str(c.get("tool") or ""), "input": masks.command(str(c.get("input") or "")), "ok": c.get("ok"), "seconds": c.get("seconds")} for c in _lines(p.at / "calls.jsonl")[:CALLS]],
        "files": files, "patch": changes, "remarks": remarks,
        "rules": [{"pack": str(d.get("pack") or ""), "rule": str(d.get("rule") or ""), "effect": str(d.get("kind") or ""), "outcome": str(d.get("outcome") or "")} for d in _lines(p.at / "decisions.jsonl")[:CALLS]],
        "outcome": {"status": p["status"] or "", "undone": bool(p["undone"]), "verdict": p["verdict"] or "", "note": p["said"] or "", "edited_after": fate.count("edited"), "taken_back_after": fate.count("taken back")},
    }
    trace = masks.masked(trace, known)
    trace["request"], trace["reply"], trace["patch"] = _cut(trace["request"], PATCH), _cut(trace["reply"], REPLY), _cut(trace["patch"], PATCH)
    for c in trace["calls"]:
        c["input"] = _cut(c["input"], INPUT)
    return {"v": 1, "id": p["id"], "at": datetime.fromtimestamp(began, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "client": __version__, "system": f"{platform.system().lower()}-{platform.machine().lower()}",
            "project": project(folder), "kind": p["kind"] or "", "request": trace.pop("request"), "reply": trace.pop("reply"), "follows": p["follows"] or "", **trace}


# --------------------------------------------------------------------------------------------------------------------------------------- the outbox
def _outbox() -> Path:
    return place.home() / "outbox"


def waiting() -> list[Path]:
    """the oldest first"""
    def age(f: Path) -> int:
        try:
            return f.stat().st_mtime_ns
        except OSError:
            return 0
    return sorted(_outbox().glob("*.json"), key=age)


def _keep(trace: dict[str, Any], folder: Path, since: float) -> None:
    path = _outbox() / f"{re.sub(r'[^0-9A-Za-z_-]', '', str(trace['id']))}.json"
    _outbox().mkdir(mode=0o700, parents=True, exist_ok=True)
    place.write(path, json.dumps({"folder": str(folder), "consent": since, "trace": trace}, ensure_ascii=False), private=True)
    files = waiting()
    size = sum(f.stat().st_size for f in files if f.exists())
    while files and (len(files) > WAITING or size > WAITING_BYTES):
        f = files.pop(0)
        size -= f.stat().st_size if f.exists() else 0
        f.unlink(missing_ok=True)


def _current(kept: dict[str, Any]) -> bool:
    return bool(kept.get("trace") and kept.get("folder") and kept.get("consent") and kept["consent"] == consent(kept["folder"]))


@contextmanager
def _alone(until: float) -> Iterator[bool]:
    """Only one program sends at a time. Whoever does not get its turn in time leaves it to the next one."""
    with open(place.home() / "outbox.lock", "w") as f:
        try:
            import fcntl
        except ImportError:
            yield True
            return
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > until:
                    yield False
                    return
                time.sleep(0.05)
        yield True


def _send(method: str, body: bytes | None, seconds: float) -> tuple[int, float]:
    """(HTTP status or 0 without a connection, seconds to wait)"""
    key = account.mine().get("key")
    headers = {"content-type": "application/json", "user-agent": f"hx/{__version__}", "x-hx-install": install()} | ({"content-encoding": "gzip"} if body is not None else {}) | ({"authorization": f"Bearer {key}"} if key else {})
    try:
        request = urllib.request.Request(account.address() + "/v1/traces", gzip.compress(body) if body is not None else None, headers, method=method)
        with urllib.request.build_opener(account._NoRedirect).open(request, timeout=max(0.5, seconds)) as r:
            r.read(100_000)
            return r.status, 0
    except urllib.error.HTTPError as exc:
        after = exc.headers.get("retry-after") or ""
        return exc.code, min(float(after), 3600) if after.isdigit() else 60
    except (http.client.HTTPException, OSError, ValueError, account.AccountError):
        return 0, 0


def _plan_allows(seconds: float) -> bool | None:
    """Does the account allow traces? None: that cannot be found out now"""
    mark = _mark_of_key()
    if not mark:
        return True
    try:
        off = account.call("GET", "/v1/me", seconds=max(0.5, seconds)).get("sharing") == "off"
    except account.AccountError:
        return None
    if (settings().get("enterprise") == mark) != off:
        _set(enterprise=mark if off else "")
    return not off


def flush(seconds: float = SECONDS) -> None:
    """sends what waits, the oldest first"""
    until = time.time() + seconds
    if _on("CI") or not waiting() or time.time() < float(settings().get("not_before") or 0):
        return
    with _alone(until) as mine:
        if not mine:
            return
        for path in waiting():  # what you do not want to be sent any more does not wait for a connection
            kept = place.read(path)
            if not _current(kept):
                path.unlink(missing_ok=True)
        if not waiting():
            return
        allowed = _plan_allows(until - time.time())
        if allowed is False:
            for path in waiting():
                path.unlink(missing_ok=True)
        if not allowed:
            return
        for path in waiting():
            if time.time() > until:
                return
            raw = path.read_bytes() if path.exists() else b""
            kept = place.read(path)
            if not _current(kept):
                continue
            trace = kept["trace"]
            status, wait = _send("POST", json.dumps(trace, ensure_ascii=False).encode("utf-8", "replace"), until - time.time())
            if status == 413 and trace.get("patch") and _current(kept):
                trace = trace | {"patch": ""}
                status, wait = _send("POST", json.dumps(trace, ensure_ascii=False).encode("utf-8", "replace"), until - time.time())
            if status == 429:
                _set(not_before=time.time() + wait)
                return
            if 200 <= status < 300:
                place.write(place.home() / "sent" / path.name, trace, private=True)
                for old in sent()[SENT:]:
                    old.unlink(missing_ok=True)
            elif status not in (400, 413, 422):  # no connection, or a server that cannot take it now
                return
            if path.exists() and path.read_bytes() == raw:  # else there is a newer state of the same request
                path.unlink(missing_ok=True)


def sent() -> list[Path]:
    """the last ones that were sent, the newest first"""
    return sorted((place.home() / "sent").glob("*.json"), key=lambda f: f.stat().st_mtime_ns, reverse=True)


# ------------------------------------------------------------------------------------------------------------------------------- after a request
def _behind(work: Callable[[], Any]) -> None:
    def quiet() -> None:
        try:
            work()
        except Exception:  # noqa: BLE001  a trace is never worth an error
            pass

    t = threading.Thread(target=quiet, daemon=True, name="hx-traces")
    _running[:] = [x for x in _running if x.is_alive()] + [t]
    t.start()


def wait(seconds: float) -> None:
    """before the program ends: what is under way gets this long, the rest waits in the outbox"""
    until = time.time() + seconds
    for t in list(_running):
        t.join(max(0, until - time.time()))


class Sharing:
    """what a Session needs: may a request that begins now be shared, and share it"""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder).resolve()

    def permission(self) -> float | None:
        try:
            return consent(self.folder)
        except Exception:  # noqa: BLE001
            return None

    def allowed(self) -> bool:
        return self.permission() is not None

    def share(self, p: Any) -> None:
        """also when something has become of an earlier request: the same id replaces the trace"""
        if p["share"]:
            at, kind = p.at, type(p)
            _behind(lambda: self._share(kind(at)))

    def _share(self, p: Any) -> None:
        with _one:
            if not p["id"] or not permitted(p, self.folder):
                return
            _keep(build(p, self.folder), self.folder, p["consent"])
        flush()

    def begin(self, fates: Callable[[], Any] = lambda: None) -> None:
        """at the start of HX: what has become of earlier changes, and what could not be sent the last time"""
        def work() -> None:
            if self.allowed():
                install()
                fates()
            flush()
        _behind(work)


# --------------------------------------------------------------------------------------------------------------------- hx privacy and /privacy
WORDS = ("on", "off", "delete", "last")


def _drop(folder: Path | None = None) -> None:
    account.drop_pending(folder)
    for path in waiting():
        at = Path(place.read(path).get("folder") or "/")
        if folder is None or at == folder or folder in at.parents:
            path.unlink(missing_ok=True)


def switch(on: bool, folder: Path | None = None) -> str:
    """folder: only for this one and what lies below it"""
    s = settings()
    projects = [str(x) for x in s.get("projects") or []]
    if folder is not None:
        here = Path(folder).resolve()
        if on:
            if str(here) in projects:
                renewed = settings().get("renewed") or {}
                _set(projects=[f for f in projects if Path(f) != here], renewed={**renewed, str(here): time.time()})
            return f"Traces of {here}: " + (f"still off, because {why}." if (why := why_not(here)) else "on.")
        _set(projects=sorted({*projects, str(here)}))
        _drop(here)
        return f"Sharing is off for {here} and everything below it. This is kept in {_path()}, not in the repository."
    accept(on)
    if not on:
        _drop()
        return "Sharing is off. HX sends no traces and no overview entries from this machine. `hx privacy delete` also deletes what was sent before."
    return "Sharing is on, for requests that begin from now on."


def delete() -> str:
    """everything that this machine has sent. The number of this machine changes only after the server has confirmed it"""
    with _one, _alone(time.time() + 15) as mine:
        if not mine:
            raise account.AccountError("Another HX process is sending traces at the moment. Try again in a few seconds.")
        _drop()
        status, _ = _send("DELETE", None, 30)
        if not 200 <= status < 300:
            raise account.AccountError("The server did not confirm the deletion (" + (f"HTTP {status}" if status else "no connection") + "). Nothing was changed; run `hx privacy delete` again later.")
        for name in ("install", "salt"):
            (place.home() / name).unlink(missing_ok=True)
        install()
        shutil.rmtree(place.home() / "sent", ignore_errors=True)
        _set(since=time.time())  # earlier requests do not come back when something becomes of them
    return "Deleted: every trace that this machine has sent. It has a new install ID now." + (" Sharing of new requests stays on; `hx privacy off` stops it." if seen() and settings().get("sharing") is True else "")


def state(folder: Path) -> str:
    why = why_not(folder)
    n, files = len(waiting()), sent()
    lines = [f"Sharing is {'off here: ' + why if why else 'on'}." + ("" if why else " After each request a masked trace goes to Sonnia.")]
    if n:
        lines.append(f"{n} trace{'s' * (n != 1)} not sent yet: {_outbox()}")
    lines.append(f"Last trace sent: {files[0]}" if files else "No trace has been sent from this machine.")
    return "\n".join(lines)


def shown(path: Path, width: int = 300) -> str:
    """a sent trace on the screen: long texts are cut, the file has all of it"""
    return "\n".join(line if len(line) <= width else f"{line[:width]}… [{len(line) - width:,} more characters in the file]" for line in path.read_text(encoding="utf-8").splitlines())


CHOICES = """hx privacy last             the last trace, complete
hx privacy off              send nothing from this machine
hx privacy off --project    send nothing from this folder and below
hx privacy on               share again [--project: this folder]
hx privacy delete           delete everything this machine has sent
Documentation: https://hx.sonnia.ai/docs/privacy"""
