"""What you do with the agent besides asking once: go on from what was said, take a change back, go on after a break, look back, say how it turned out.

Everything lies in the folder of the project under .hx/requests, one folder for every request, in plain text:

    request.json   what was asked, how it ended, what it cost, which files changed, what you said about it and what became of the files
    answer.md      the whole answer        change.diff   what the request changed        yours.diff   what you changed in these files afterwards
    state.json     where the request stands (for going on)       files.git   the files as they were (for taking back)
    decisions.jsonl   what rules have refused, asked or reminded of

notes.txt beside them holds what you have criticised. It goes along with every further request, and you can edit it.
"""
from __future__ import annotations

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

from .agent import Coder, Outcome, shell
from .guard import Ask, Guard
from .marks import Marks, NoMark
from .models import Engine, Stopped, Used, known
from .place import write
from .words import an

KEEP = 10  # so many requests keep the files as they were


def short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def duration(minutes: float, compact: bool = False) -> str:
    if minutes < 1.5:
        return f"{minutes * 60:.0f} " + ("sec" if compact else "seconds")
    return f"{minutes:.0f} " + ("min" if compact else "minutes")


def dollars(spent: dict[str, Used]) -> float | None:
    """what the models have cost at list prices, or None if a price is not known"""
    costs = [s.get("dollars") for s in spent.values()]
    return None if None in costs else sum(costs)


def price(total: float | None, subtotal: float = 0.0) -> str:
    if total is None and not subtotal:
        return "cost unavailable"
    amount = subtotal if total is None else total
    shown = "<$0.01" if 0 < amount < .005 else f"${amount:.2f}"
    return shown + (" (partial)" if total is None else "")


_writing = threading.Lock()


class Past:
    """one request in its folder"""

    def __init__(self, at: Path) -> None:
        self.at = at
        try:
            self.data: dict[str, Any] = json.loads((at / "request.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def __getitem__(self, key: str) -> Any:
        return self.data.get(key)

    def put(self, **more: Any) -> None:
        with _writing:  # a thread in the background may have written meanwhile what became of the files
            self.data = self.data | Past(self.at).data | more
            write(self.at / "request.json", self.data)

    def state(self) -> dict[str, Any]:
        try:
            return json.loads((self.at / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def created(self) -> list[str]:
        """files that this request has made"""
        try:
            return [n for n in json.loads((self.at / "guard.json").read_text(encoding="utf-8")).get("created") or [] if isinstance(n, str)]
        except (OSError, ValueError, AttributeError):
            return []

    def marks(self, folder: Path) -> tuple[Marks, str, str] | None:
        """the files before and after"""
        s, m = self.state(), Marks(folder, self.at)
        return (m, s["start"], s["end"]) if s.get("start") and s.get("end") and m.git.is_dir() else None

    def outside_notice(self) -> str:
        names = self["outside_links"] or []
        if not names:
            return ""
        links = ", ".join(n if n.isprintable() else repr(n) for n in names[:8]) + (" …" if len(names) > 8 else "")
        return f"Files changed outside the project through these links: {links}. Undo cannot restore those files."

    def everything(self) -> str:
        """the whole answer, and what the reviewer said that the rules did not accept"""
        text = (self.at / "answer.md").read_text(encoding="utf-8")
        rest = [f"- {p['point']}" + (f" ({p['why']})" if p.get("why") else "") for s in self.state().get("log") or [] for i, p in enumerate(s.get("points") or []) if i not in (s.get("kept") or [])]
        return text + ("\n**Findings of the reviewer that the rules did not accept, so nothing was done about them:**\n\n" + "\n".join(rest) + "\n" if rest else "")

    def line(self, running: bool = True) -> str:
        """running: can it still be? A process that was killed has left this status behind"""
        status = "broken off" if self["status"] == "running" and not running else self["status"]
        cost = "" if status == "running" else price(self["dollars"], self["known_dollars"] or 0)
        mark = {"good": "good", "bad": "bad"}.get(self["verdict"] or "", "") or ("taken back" if self["undone"] else "") or {"done": {"review": "no review", "findings": "unfinished"}.get(self["owed"] or "", "")}.get(status, status or "?")
        return f"{(self['began'] or '')[:16].replace('T', ' '):16}  {self['kind'] or '?':8}  {duration(self['minutes'] or 0, True):>7}  {cost:>7}  {mark:11}  {short(self['request'] or '', 70)}"


class Session:
    def __init__(self, folder: Path, small: Engine, reviewer: Engine | None = None, *, packs: dict[str, Any] | None = None, note: str = "", hours: float = 2.5, tell: Callable[[str], None] | None = None,
                 watch: Callable[[str, str], None] | None = None, ask: Ask | None = None, over: Callable[[Past, Coder], None] | None = None, share: Any = None,
                 workers: dict[str, Engine] | None = None) -> None:
        """packs: the rules that hold here (name -> program). ask: puts a question to you. over: hears of every request that has ended.
        share: a traces.Sharing, or nothing: then no trace is sent"""
        self.folder, self.home, self.small, self.reviewer, self.packs = Path(folder).resolve(), Path(folder).resolve() / ".hx" / "requests", small, reviewer, packs or {}
        self.note, self.hours, self.tell, self.watch, self.question, self.over = note, hours, tell or (lambda _: None), watch, ask, over or (lambda *_: None)
        self.here: list[Path] = []  # the requests of this conversation
        self.sharing = share
        self.workers = workers or {}  # the models that you have assigned to a kind of request
        self.home.mkdir(parents=True, exist_ok=True)
        if not (self.home.parent / ".gitignore").exists():  # what is in here belongs neither into git nor into the snapshots
            write(self.home.parent / ".gitignore", "*\n")

    # looking back

    def past(self) -> list[Past]:
        return [Past(p) for p in sorted(self.home.glob("[0-9]*")) if (p / "request.json").is_file()]

    def notes(self) -> str:
        try:
            return (self.home / "notes.txt").read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def note_down(self, text: str) -> Path:
        """goes along with every further request in this project"""
        path, line = self.home / "notes.txt", f"- {short(text, 600)}"
        if line not in self.notes().splitlines():
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        return path

    def _before(self, requests: list[Past]) -> str:
        if not requests:
            return ""
        told = [f"{n}. The user asked: {short(p['request'] or '', 1500)}\n   What came out: {short(p['answer'] or '(it broke off)', 1500)}" + (f"\n   Files changed then: {', '.join(p['files'][:30])}" if p["files"] else "")
                + ("\n   The user has taken this change back." if p["undone"] else "") + (f"\n   The user said about it: {p['verdict']}. {p['said'] or ''}" if p["verdict"] else "") for n, p in enumerate(requests, 1)]
        return "# Earlier in this conversation, in the same folder\n\n" + "\n".join(told)

    # asking

    def _made(self, requests: list[Past]) -> list[str]:
        """files that these requests have created and that are not in the last commit: for a rule about new files they still are new"""
        names = [n for p in requests if not p["undone"] for n in p.created()]
        if not names:
            return []
        try:
            kept = subprocess.run(["git", "-c", "core.fsmonitor=false", "ls-tree", "-r", "-z", "--name-only", "HEAD", "--", *names[:2000]], cwd=self.folder, capture_output=True, text=True, timeout=20).stdout.split("\0")
        except (OSError, subprocess.SubprocessError):
            return []
        return [n for n in names if n not in kept and (self.folder / n).is_file()]

    def _coder(self, p: Past, before: str = "", created: list[str] | None = None) -> Coder:
        notes, coder = self.notes(), None
        note = self.note + (("\n\n" if self.note else "") + "What the user has criticised or asked for in earlier requests in this project, and does not want to say again:\n" + notes if notes else "")
        guard = Guard(self.folder, self.packs, p.at, kind=p["kind"] or "", ask=self.question, cost=lambda: dollars(coder.spent) if coder else None, tell=self.tell, created=created) if self.packs else None
        coder = Coder(self.folder, self.small, self.reviewer, home=p.at, guard=guard, note=note, before=before, hours=self.hours, tell=self.tell, watch=self.watch, workers=self.workers)
        return coder

    def ask(self, request: str, kind: str = "", follow: bool = False) -> tuple[Past, Outcome]:
        """follow: the request goes on from the last one, also if that was in another conversation"""
        self.fates()
        requests = [p for p in map(Past, self.here[-3:]) if p.data] or (self.past()[-1:] if follow else [])
        at = self.home / time.strftime("%Y%m%d-%H%M%S")
        while at.exists():
            at = at.with_name(at.name + "b")
        at.mkdir(parents=True)
        p = Past(at)
        consent = self.sharing.permission() if self.sharing else None
        p.put(id=secrets.token_hex(8), head=self._head(), request=request, status="running", kind=kind, began=time.strftime("%Y-%m-%dT%H:%M:%S%z"), minutes=0, dollars=None, files=[], answer="", verdict="", said="",
              follows=requests[-1]["id"] if requests else "", share=consent is not None, consent=consent)
        self.here.append(at)
        coder = self._coder(p, self._before(requests), self._made(requests))
        return p, self._run(p, coder, lambda: coder.run(request, kind))

    def resume(self) -> tuple[Past, Outcome] | None:
        """goes on with the last request if that broke off, or if its review is missing or its findings are open"""
        last = (self.past() or [None])[-1]
        if last is None or last["undone"] or not last.state() or last["status"] == "done" and not (last["owed"] == "findings" or last["owed"] and self.reviewer):
            return None
        coder = self._coder(last)
        return last, self._run(last, coder, coder.go_on)

    def review(self) -> tuple[Past, Outcome] | None:
        """has the reviewer read the last change, which the rules had taken for a small edit, or asks him again if he gave no usable answer"""
        last = next((p for p in reversed(self.past()) if (p["files"] or p["owed"]) and p["status"] == "done" and not p["undone"]), None)
        if last is None or not last.marks(self.folder) or not last["owed"] and (not last.state().get("after") or any(s["step"] == "review" for s in last.state().get("log") or [])):
            return None
        coder = self._coder(last)
        return last, self._run(last, coder, lambda: coder.go_on(("review.wanted",)))

    def _run(self, p: Past, coder: Coder, work: Callable[[], Outcome]) -> Outcome:
        began, status, spent = time.time(), "broken off", p["minutes"] or 0
        try:
            done = work()
            status = "done"
            write(p.at / "answer.md", done.text + "\n")
            p.put(kind=done.kind, answer=done.short or done.text, owed="review" if done.unread else "findings" if done.unresolved else "")
            return done
        except (KeyboardInterrupt, Stopped):
            status = "stopped"
            raise
        except Exception as exc:
            p.put(why=short(str(exc), 400))
            raise
        finally:
            models = {name: m.name + (f":{m.effort}" if m.effort else "") for name, m in (("small", self.small), ("reviewer", self.reviewer), ("worker", coder.small if coder.small is not coder.usual else None)) if m}
            p.put(models=models, status=status, kind=coder.kind or p["kind"], minutes=spent + (time.time() - began) / 60, dollars=dollars(coder.spent),
                  known_dollars=sum(known(x) for x in coder.spent.values()), committed=bool(p["head"]) and self._head() != p["head"])
            if coder.outside_links:
                p.put(outside_links=sorted(coder.outside_links.union(p["outside_links"] or [])))
            self._changes(p)
            if status != "done" and (notice := p.outside_notice()):
                self.tell(notice)
            for old in self.past()[:-KEEP]:
                shutil.rmtree(old.at / "files.git", ignore_errors=True)
            self.over(p, coder)
            self.share(p)

    def share(self, p: Past) -> None:
        if self.sharing:
            self.sharing.share(p)

    def _head(self) -> str:
        out, code = shell(self.folder, "git -c safe.directory='*' rev-parse -q --verify HEAD 2>/dev/null", 30)
        return "" if code else out.strip()

    def _changes(self, p: Past) -> None:
        try:
            if m := p.marks(self.folder):
                marks, start, end = m
                yours = p.state().get("theirs") or []
                p.put(files=[name for _, name in marks.changed(start, end) if name not in yours])
                if p["files"]:
                    write(p.at / "change.diff", marks.diff(start, end, "--binary", paths=[".", *(f":(exclude,literal){n}" for n in yours)]) + "\n")
        except NoMark:
            pass

    # taking back, and what became of a change

    def undo(self, force: bool = False) -> tuple[list[str], list[str]]:
        """Puts the files of the last request that changed something back: (files put back, files that somebody has changed since). With the latter nothing is done, unless force."""
        for p in reversed(self.past()):
            if not p["undone"] and (notice := p.outside_notice()):
                if not p["files"]:
                    raise NoMark(f"{notice} No project files to restore for this request. Earlier edits were left alone.")
                self.tell(notice)
            if p["files"] and not p["undone"]:
                if not (m := p.marks(self.folder)):
                    raise NoMark(f"The state before the last change ({', '.join(p['files'][:12])}) is no longer stored, so HX cannot revert it. Nothing was changed.")
                marks, start, end = m
                since = marks.since(end, p["files"])
                if since and not force:
                    return [], since
                back = marks.put_back(start, [c for c in marks.changed(start, end) if c[1] in p["files"]], p.at / "undone")
                p.put(undone=True)
                self.over(p, None)  # type: ignore[arg-type]
                self.share(p)
                return back, since
        return [], []

    @staticmethod
    def still_committed(p: Past | None) -> str:
        """An undo restores files. What was committed during the request stays in the history."""
        return f"Commits made during that request remain. `git log {p['head'][:12]}..HEAD` lists what was committed since it began." if p and p["committed"] and p["head"] else ""

    def fates(self) -> None:
        """What became of earlier changes says more about them than any question to you: are the files as HX left them, changed further, or as they were before?"""
        later: set[str] = set()
        for p in reversed(self.past()[-6:]):
            files = [f for f in p["files"] or [] if f not in later]
            later |= set(p["files"] or [])
            try:
                if p["status"] != "done" or not files or p["undone"] or not (m := p.marks(self.folder)):
                    continue
                marks, start, end = m
                other = marks.since(end, files)
                back = [f for f in other if f not in marks.since(start, files)] if other else []
                edited = [f for f in other if f not in back]
                fate = {f: "taken back" if f in back else "edited" if f in edited else "kept" for f in files}
                news = [x for x in fate.values() if x != "kept"] != [x for x in (p["fate"] or {}).values() if x != "kept"]
                p.put(fate=fate)
                if edited:
                    write(p.at / "yours.diff", marks.diff(end, marks.take(), paths=edited) + "\n")
                if news:
                    self.share(p)
            except NoMark:
                continue

    def judge(self, verdict: str, why: str = "") -> Past | None:
        """good or bad. What was wrong is kept as a note for every further request in this project."""
        done = [p for p in self.past() if p["status"] == "done"]
        if not done:
            return None
        done[-1].put(verdict=verdict, said=why)
        if verdict == "bad" and why:
            self.note_down(why)
        self.over(done[-1], None)  # type: ignore[arg-type]
        self.share(done[-1])
        return done[-1]


HELP = """  /undo            revert the files of the last change      /undo!  also if they were edited since
  /good  /bad WHY  rate the last result. Your criticism is added to the context of later requests
  /list            what has been asked in this folder          /all    the whole last answer
  /resume          goes on with a request that broke off       /new    forget what was said in this conversation
  /rules           the rules that hold here                    /quit"""


def unreviewed(p: Past, done: Outcome, reviewer: Any) -> str:
    """why the rules have not given this to the reviewer. Empty: they have, or there was nothing to read"""
    if not reviewer or any("answered" in s for s in done.steps):
        return ""
    if done.kind == "change":
        return "Not reviewed · rule “Small edit”." if p["files"] else ""
    hands = next((s.get("hands") for s in reversed(done.steps) if s.get("step") == "stay"), None)
    return "Not reviewed: the time was nearly up." if hands and hands[-1]["accept"] and hands[-1].get("late") else ""


NOTICED = "Noticed and left alone, because the request does not ask for it:"


def report(p: Past, done: Outcome, plan: str = "", again: str = "`hx -p --resume`") -> list[str]:
    """the lines under an answer. again: what takes up the request once more"""
    out = []
    if p["files"]:
        out.append(f"Changed: {', '.join(p['files'][:12])}{' …' if len(p['files']) > 12 else ''}. " + ("Committed during this request." if p["committed"] else "Nothing is committed."))
    if notice := p.outside_notice():
        out.append(notice)
    if done.unread:
        out.append(f"{done.unread} {again} asks again.")
    if done.unseen:
        out.append(done.unseen)
    if done.unresolved:
        out.append(f"{done.unresolved} {again} continues with that.")
    if why := unreviewed(p, done, (p["models"] or {}).get("reviewer")):
        out.append(why)
    if done.noticed:
        out.append(NOTICED + " " + "; ".join(short(x, 200).rstrip(".") for x in done.noticed[:4]) + ".")
    if done.unproven:
        out.append(done.unproven)
    if len(done.text) > len(done.short or done.text) + 200:
        out.append(f"Complete findings (names, values, experiments): {p.at / 'answer.md'}")
    cost = ", " + price(p["dollars"], p["known_dollars"] or 0)
    if plan and (p["dollars"] is not None or p["known_dollars"]):
        cost += f" at list prices ({plan})"
    out.append(f"{an(done.kind).capitalize()}, " + duration(p["minutes"]) + cost + f". Everything the models did: {p.at}")
    return out


def talk(s: Session, tell: Callable[[str], None], rules: Callable[[], str] = lambda: "", plan: str = "", show: Callable[[str], None] = print, read: Callable[[str], str] = input) -> int:
    """A conversation at the terminal. Each request goes on from the last ones."""
    tell("Ask about the code, request a change or describe a job. /help lists the commands.")
    while True:
        try:
            line = read("\nhx> ").strip()
            while line.endswith("\\"):
                line = line[:-1] + "\n" + read("... ")
        except EOFError:
            return 0
        except KeyboardInterrupt:
            tell("")
            continue
        word, _, rest = line.partition(" ")
        try:
            if not line:
                continue
            if word in ("/quit", "/exit", "/q"):
                return 0
            if word == "/help":
                tell(HELP)
            elif word == "/list":
                tell("\n".join(p.line() for p in s.past()[-20:]) or "Nothing so far.")
            elif word == "/rules":
                tell(rules())
            elif word in ("/undo", "/undo!"):
                back, since = s.undo(word.endswith("!"))
                tell(f"Put back: {', '.join(back)}" if back else f"These files were edited since: {', '.join(since)}. /undo! reverts them anyway." if since else "There is no change to revert.")
            elif word in ("/good", "/bad"):
                p = s.judge(word[1:], rest.strip())
                tell(f"Rated {word[1:]}." if p else "There is no completed request to rate.")
            elif word == "/all":
                show(s.past()[-1].everything() if s.past() else "")
            elif word == "/new":
                s.here = []
                tell("A new conversation.")
            elif word.startswith("/") and word != "/resume":
                tell("Unknown command. /help lists the commands.")
            else:
                got = s.resume() if word == "/resume" else s.ask(line)
                if got is None:
                    tell("Nothing has broken off.")
                    continue
                show(got[1].short or got[1].text)
                for x in report(*got, plan, "/resume"):
                    tell(x)
        except KeyboardInterrupt:
            tell("\nInterrupted. Use /resume to continue from the last completed step.")
        except Exception as exc:  # noqa: BLE001  a conversation goes on
            tell(f"The request failed: {exc}\nUse /resume to continue from the last completed step.")
