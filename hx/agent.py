"""One agent for a question about a codebase, a change to a project or a job in a terminal.

The rules in the coding pack say what has been asked for and which step comes next; this file only carries the steps out. The models run in
the programs of models.py.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import queue
import re
import selectors
import signal
import subprocess
import threading
import time
from typing import Any, Callable

from . import join, linked, remarks, stay, twins
from .engine import Fact
from .guard import ANYWAY, Guard
from .marks import Marks, NoMark
from .models import NOTHING, Engine, Job, Stopped, Trouble, Used, add
from .rules import decide
from .setup import effort_for_knowledge
from .words import text

SETTLE_SECONDS = 2.0  # a cancelled command may still be reporting its last writes
LONGEST_DIFF = 70_000
WRITTEN = ["*.lock", "*.sum", "*package-lock.json", "*npm-shrinkwrap.json", "*pnpm-lock.yaml"]  # by tools. A reviewer hears that they have changed and does not read them
READ = [".", *(f":!{w}" for w in WRITTEN)]
STEPS = {"classify": "reading the request", "answer": "looking it up", "know": "one reply of the strong model", "explain": "explaining", "names": "collecting names and values", "trials": "trying it out", "join": "joining the parts",
         "work": "working", "review": "second pair of eyes", "complete": "completing", "stay": "working"}

CERTAINTY = {"certain": "", "likely": "\n\n*From memory, and it could be wrong.*", "guess": "\n\n**This is a guess.** Check it before you rely on it.", "unknown": "\n\n**The model does not know this.** Take the reply as a hint at most."}


@dataclass
class Outcome:
    kind: str
    text: str  # everything that was found
    seconds: float
    steps: list[dict[str, Any]] = field(default_factory=list)
    spent: dict[str, Used] = field(default_factory=dict)  # model -> tokens, dollars and runs
    short: str = ""  # what to read first

    @property
    def noticed(self) -> list[str]:
        """what the reviewer has seen beyond the request, and nobody has changed"""
        return [str(s["points"][i]["point"]) for s in self.steps if s.get("step") == "review" for i in s.get("noticed") or []]

    @property
    def unproven(self) -> str:
        """what a job that has ended still lacks. Empty: every requirement is proven, or it was no job"""
        last = next((s for s in reversed(self.steps) if s.get("step") == "stay"), None)
        if not last:
            return ""
        if not last.get("hands"):
            return "The job ended with no proof of its result."
        hand = last["hands"][-1]
        n, of, barred = sum(isinstance(i, int) for i, _ in hand["open"]), len(hand["form"]), sum(why == "refused" for _, why in hand["open"])
        if n:
            why = "" if not barred else ", refused by a rule or by you" if barred == n else f", {barred} of them refused by a rule or by you"
            return f"The job is not finished: {n} of {of} requirement{'' if of == 1 else 's'} {'is' if n == 1 else 'are'} not proven{why}."
        if found := sum(i == "remark" for i, _ in hand["open"]) or len(hand.get("told") or []):
            return f"The job is not finished: nothing shows how {found} finding{' of the reviewer stands' if found == 1 else 's of the reviewer stand'}."
        if hand["open"]:
            return "The job is not finished: see what was left open."
        if last.get("accepted") is False:
            return "The job is not finished: the last check was not accepted."
        return ""

    @property
    def _reviewed(self) -> dict[str, Any]:
        """the last step in which the reviewer was asked"""
        return next((s for s in reversed(self.steps) if "answered" in s), {})

    @property
    def unread(self) -> str:
        """The rules called for a review and got none. A review that a rule has skipped, or for which nobody is set up, is not missing."""
        last = self._reviewed
        if not last or last["answered"]:
            return ""
        why = f" ({last['why']})" if last.get("why") else ""
        return f"The reviewer gave no usable answer{why}, so " + ("this change has not been reviewed." if last["step"] == "review" else "nobody has checked this job for missing requirements.")

    @property
    def unseen(self) -> str:
        """what of a long change the reviewer has not read"""
        last = self._reviewed
        names = last.get("unseen") if last.get("answered") else None
        return f"This is too long for one review. The reviewer has not read all of it: {', '.join(names[:8])}{' …' if len(names) > 8 else ''}." if names else ""

    @property
    def unresolved(self) -> str:
        """findings that count and that nobody has resolved, because the time was up"""
        last = self._reviewed
        kept = last.get("kept") if last.get("step") == "review" else None
        if not kept or any(s.get("step") == "complete" for s in self.steps):
            return ""
        return f"The time was up, so {len(kept)} accepted finding{' is' if len(kept) == 1 else 's are'} still open: " + "; ".join(" ".join(last["points"][i]["point"].split()).rstrip(".")[:200] for i in kept) + "."


def together(jobs: list[Callable[[], Any]], *, workers: list[threading.Thread] | None = None) -> list[Any]:
    """Runs them at the same time and returns what each returned, or the exception that it raised. An interrupt by the user is not held up by them."""
    done: queue.Queue[tuple[int, Any]] = queue.Queue()

    def work(i: int) -> None:
        try:
            done.put((i, jobs[i]()))
        except BaseException as exc:  # noqa: BLE001  it is handed on
            done.put((i, exc))

    for i in range(len(jobs)):
        thread = threading.Thread(target=work, args=(i,), daemon=True)
        if workers is not None:
            workers.append(thread)
        thread.start()
    out: list[Any] = [None] * len(jobs)
    for _ in jobs:
        while True:
            try:
                i, got = done.get(timeout=0.5)  # with a time limit an interrupt gets through
                break
            except queue.Empty:
                pass
        out[i] = got
    return out


def _listed(items: list[str], most: int = 20) -> str:
    return "\n".join(f"- {x}" for x in items[:most]) + (f"\n- and {len(items) - most} more" if len(items) > most else "")


def as_json(reply: str) -> dict[str, Any]:
    found = re.search(r"\{.*\}", reply or "", re.S)
    if not found:
        raise ValueError("no JSON in the reply")
    return json.loads(found[0])


def shell(folder: Path, command: str, seconds: int, stopped: threading.Event | None = None) -> tuple[str, int]:
    """a command of HX itself: (what it printed, its exit code). stopped: the user wants an end"""
    p = subprocess.Popen(["bash", "-c", command], cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    end = time.monotonic() + seconds

    def kill() -> None:
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()

    # Drain the pipe while the command runs. communicate() would keep a full
    # copy of a large build log and another copy when joining the chunks.
    out = bytearray()
    keep = stay.OUTPUT_LIMIT + 16  # extra bytes only for a complete UTF-8 boundary
    assert p.stdout is not None
    try:
        with p.stdout, selectors.DefaultSelector() as selector:
            selector.register(p.stdout, selectors.EVENT_READ)
            while True:
                if stopped and stopped.is_set():
                    raise Stopped("stopped by you")
                left = end - time.monotonic()
                if left <= 0:
                    kill()
                    return stay.retained(out), 124
                if not selector.get_map():  # EOF, but the command can still be running
                    try:
                        code = p.wait(timeout=min(left, 0.2))
                        return stay.retained(out), code
                    except subprocess.TimeoutExpired:
                        continue
                if not selector.select(min(left, 0.2)):
                    continue
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    selector.unregister(p.stdout)
                    continue
                out.extend(chunk)
                if len(out) > keep + 65536:
                    del out[:-keep]
    except BaseException:  # also Ctrl-C: the command has a session of its own and would go on
        kill()
        raise


class Coder:
    """small does the work, reviewer (if there is one) is asked where the rules say so. home: the folder of this request. note: what the agent should know about this place.
    before: what was asked and answered here before. watch(step, command) hears of every command."""

    def __init__(self, folder: Path, small: Engine, reviewer: Engine | None = None, *, home: Path, guard: Guard | None = None, note: str = "", before: str = "", hours: float = 2.5,
                 tell: Callable[[str], None] | None = None, watch: Callable[[str, str], None] | None = None, workers: dict[str, Engine] | None = None) -> None:
        """workers: the models that you have assigned to a kind of request. Any other goes to the small model, which also says what kind it is"""
        self.folder, self.small, self.reviewer, self.home, self.guard, self.note, self.before, self.hours = Path(folder), small, reviewer, Path(home), guard, note, before, hours
        self.usual, self.workers = small, workers or {}
        self.tell, self.watch, self.stopped = tell or (lambda _: None), watch or (lambda *_: None), threading.Event()
        self.marks, self.spent, self.lock = Marks(self.folder, self.home), {}, threading.Lock()
        self.calls: list[tuple[float, float, str]] = []  # began, ended and input of every tool call
        self.outside_links: set[str] = set()  # local link names, not part of a diff
        self.timed = True  # is it known of every call when it ran?
        self.review_base = ""  # the original draft's baseline, independent of subsequent edits
        self.seen = ""  # the files after the last command of an engine that waits for us; empty: not known
        self.exact = False  # are your changes told apart that way?
        self.untold: list[str] = []  # files that you have changed and the model has not heard of
        self.kind = ""
        self.active = 0  # commands currently writing in a question, across all its parts
        self.boundary = guard.lock if guard else threading.RLock()  # the guard and the coder use the same Git index
        self.local = threading.local()  # what the step of this thread has used

    # what comes next

    def decide(self) -> tuple[list[tuple[str, ...]], str]:
        a = decide("steps", sorted(self.facts, key=str) + [("time_short",)] * (self.left() < 900))
        self.why = a.why
        return [("part", p) for p, in a.all("part.next")] + [(s,) for s, in a.all("next")], a.one("request.kind", "")

    def rule_of(self, step: tuple[str, ...]) -> tuple[str, list[Fact]]:
        """the rule that has decided for this step, and the facts behind it"""
        return self.why.get(("part.next", step[1]) if len(step) > 1 else ("next", step[0]), ("", []))

    def _assign(self, kind: str) -> bool:
        """The model that you have named for this kind of request takes over. If it is the reviewer himself, he does not review his own work"""
        worker = self.workers.get(kind)
        if worker is None or worker is self.small:
            return False
        self.small = worker
        self.tell(f"{worker.name} works on this {kind}, as you have set")
        same = self.reviewer is not None and (worker.spec.engine, worker.spec.model) == (self.reviewer.spec.engine, self.reviewer.spec.model)
        self.facts |= {("reviewer.works",)} if same else set()
        return True

    def announce(self, steps: list[tuple[str, ...]], kind: str) -> None:
        self.tell(f"{kind + ': ' if kind else ''}{', '.join(STEPS[s[-1]] for s in steps)}")

    def left(self) -> float:
        return self.hours * 3600 - (time.time() - self.began)

    KEPT = ("request", "answer", "start", "after", "end", "report", "parts", "kept", "log", "theirs", "beside", "first", "twins", "lines", "review_base")

    def run(self, request: str, kind: str = "") -> Outcome:
        """kind: question, change, operation or job, if you have said it"""
        self.request, self.answer, self.start, self.after, self.end, self.report, self.again = request, "", "", "", "", "", False
        self.parts: dict[str, str] = {}
        self.kept: list[dict[str, Any]] = []
        self.log: list[dict[str, Any]] = []
        self.theirs: list[str] = []
        self.beside: list[str] = []
        self.twins: list[dict[str, Any]] | None = []
        self.lines = 0
        self.home.mkdir(parents=True, exist_ok=True)
        self.facts: set[Fact] = {f for f, there in ((("reviewer",), self.reviewer is not None), (("request.given", kind), kind), (("folder.versioned",), self._versioned())) if there}
        self.first = self.start = self.seen = self.marks.take()
        return self._steps()

    def go_on(self, *more: Fact) -> Outcome:
        """goes on with a request that broke off, from the last step that was finished, or with what you want in addition"""
        state = json.loads((self.home / "state.json").read_text(encoding="utf-8"))
        for name in self.KEPT:
            setattr(self, name, state.get(name, 0 if name == "lines" else []))
        self.review_base = state.get("review_base") or self.start
        self.spent = state["spent"]
        self.facts = {tuple(f) for f in state["facts"]} - {("reviewer",)} | ({("reviewer",)} if self.reviewer else set()) | set(more)
        asked = next((s for s in reversed(self.log) if "answered" in s), None)
        if asked and not asked["answered"]:  # a review without an answer is still due
            self.facts.discard(("did", asked["step"]))
        self.again, self.timed = True, False  # when the calls before the break ran is not kept
        if decide("steps", sorted(self.facts, key=str)).one("request.kind", "") == "question":
            # A previous question may have left edits whose author is unknown.
            # Never attribute them to a fresh experiment after resuming.
            self.start = self.seen = self.marks.take()
        elif self.end and self.start and self.marks.git.is_dir():
            # No tool could have written these during the break. Do not send them as a diff,
            # ask why they appeared, or undo them with the agent's changes.
            self.seen = self.marks.take()
            if self.seen != self.end:
                self._saved(self.end, self.seen, prefer_new=True)
        return self._steps()

    def _state(self) -> None:
        state = {name: getattr(self, name) for name in self.KEPT} | {"spent": self.spent, "facts": sorted(self.facts, key=str)}
        (self.home / "state.json").write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")

    def _steps(self) -> Outcome:
        self.began = time.time()
        workers: list[threading.Thread] = []
        finished = False
        self._state()
        try:
            while True:
                steps, self.kind = self.decide()
                kind = self.kind
                if self._assign(kind):  # what follows depends on who works
                    steps, self.kind = self.decide()
                if self.guard:
                    self.guard.kind = kind
                if not steps:
                    finished = True
                    return Outcome(kind, self.answer, round(time.time() - self.began, 1), self.log, self.spent, self.parts.get("explain", "") or self.answer)
                self.announce(steps, kind)
                got = together([lambda s=s: self._timed(s) for s in steps], workers=workers)
                workers.clear()  # every worker has reported, even on a model error
                for step, told in zip(steps, got):
                    if not isinstance(told, BaseException):
                        self.facts.add(("part.done", step[1]) if len(step) > 1 else ("did", step[0]))
                        rule, because = self.rule_of(step)
                        self.log.append({"step": " ".join(step), "rule": rule, "because": [list(f) for f in because], **told})
                self._state()
                for told in got:
                    if isinstance(told, BaseException):
                        raise told
        except (KeyboardInterrupt, Stopped):
            self.stopped.set()
            for m in (self.small, self.reviewer):
                if m:
                    m.stop()
            raise
        finally:
            if self.kind == "question":
                self._finish_question(workers, finished)
            else:
                try:
                    if self.exact:
                        self._pause(True)
                    self.end = self.marks.take()
                    self._own(self.end)
                    self._state()
                except NoMark:
                    pass

    def _timed(self, step: tuple[str, ...]) -> dict[str, Any]:
        began, self.local.used = time.time(), {}
        told = getattr(self, f"_{step[0]}")(*step[1:]) or {}
        return told | {"s": round(time.time() - began, 1), "used": self.local.used}

    def _ran(self, step: str, tool: str, given: str, ok: bool | None, seconds: float | None) -> None:
        """a tool call, for the trace of this request and to tell its changes from yours"""
        with self.lock:
            self.calls.append((time.time() - (seconds or 0), time.time(), given))
            self.timed &= seconds is not None
        try:
            with self.lock, open(self.home / "calls.jsonl", "a", encoding="utf-8", errors="replace") as out:
                out.write(json.dumps({"step": step, "tool": tool, "input": given[:100_000], "ok": ok, "seconds": seconds}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _watch(self, step: str, command: str) -> None:
        self.local.command = command
        self.watch(step, command)

    def _record_links(self, seen: linked.Observation) -> None:
        if seen and (names := linked.changed(seen)):
            with self.lock:
                self.outside_links.update(names)

    def _around(self, begins: bool) -> str:
        """The same for a command of a model, which hears with its result what you have changed. Otherwise it takes your lines for a mistake of its own and removes them."""
        if not begins:
            self._record_links(getattr(self.local, "targets", {}))
            self.local.targets = {}
        with self.boundary:
            if self.kind == "question":
                # Overlapping experiments share one interval. A second command must
                # not claim the first one's unfinished writes as a user save.
                self.active += 1 if begins else -1
                if self.active == (1 if begins else 0):
                    self._pause(begins)
            else:
                self._pause(begins)
            if begins:
                self.local.targets = linked.before(self.folder, self.marks.links, getattr(self.local, "command", ""))
            if not begins or not self.untold:
                return ""
            names, self.untold = self.untold, []
        return f"The user has edited these files while you work: {', '.join(names[:20])}{' …' if len(names) > 20 else ''}. Lines there that you did not write are the user's: keep them."

    def _saved(self, before: str, now: str, *, prefer_new: bool = False) -> None:
        names = [n for _, n in self.marks.changed(before, now)]
        self.start = self.marks.moved(self.start, before, now, prefer_new=prefer_new)
        self.beside = sorted({*self.beside, *names})
        self.untold = sorted({*self.untold, *names})

    def _pause(self, begins: bool) -> None:
        """What has changed between two commands is yours. It becomes a part of the start, so it does not count as a change of the models, even in a file that they change too."""
        if not self.seen:
            return
        began = time.time()
        try:
            now = self.marks.take()
            if begins and now != self.seen:
                self._saved(self.seen, now, prefer_new=self.kind == "question")
            self.seen, self.exact = now, True
        except NoMark:
            self.seen, self.exact = "", False
        if time.time() - began > 2:  # a very large folder: this would hold up every command
            self.seen, self.exact = "", False

    def _known(self) -> bool:
        """Is it known when the models have worked on the files? Not every program reports its tool calls, or their times."""
        return self.timed and bool(self.calls)

    def _outside(self, name: str) -> bool:
        """Did this file change last while no command of the models was running? Then it was you, or another program. For a deleted file the folder tells it."""
        path = self.folder / name
        while not os.path.lexists(path):
            path = path.parent
        at = path.lstat().st_ctime
        return not any(began - 0.2 <= at <= ended + 0.2 for began, ended, _ in self.calls)

    def _own(self, state: str) -> list[tuple[str, str]]:
        """What the models have changed since the start. Files that only you have changed meanwhile stand in self.theirs; one that a command names may have been changed by both and counts as changed by the models."""
        changes = self.marks.changed(self.start, state)
        self.theirs = [] if self.exact else sorted(n for _, n in changes if self.parts and n in self.theirs or self._known() and self._outside(n) and not any(Path(n).name in given for *_, given in self.calls))
        return [c for c in changes if c[1] not in self.theirs]

    def _versioned(self) -> bool:
        """Is the folder under version control? Code that somebody maintains is."""
        return shell(self.folder, "git -c safe.directory='*' rev-parse --is-inside-work-tree 2>/dev/null", 60)[0].strip() == "true"

    # the models

    def _count(self, engine: Engine, used: Used, first: bool = True) -> None:
        with self.lock:
            for s in (self.spent.setdefault(engine.name, {}), getattr(self.local, "used", {})):
                s.update(add(s or NOTHING, used))
                s["runs"] = s.get("runs", 0) + int(first)

    def _ask(self, engine: Engine, system: str, question: str, effort: str | None = None, seconds: int = 1500, read: Callable[[dict[str, Any]], Any] = lambda reply: reply,
             waits: tuple[int, ...] = (5, 60, 300, 0)) -> Any:
        """One question without tools, answered with a JSON object. read: what it says, or nothing if it does not answer the question. waits: seconds before each further try"""
        crashed, unread, self.silence = False, 0, ""
        for wait in waits:
            try:
                reply, used = engine.ask(system, question, effort, seconds)
            except Stopped as exc:
                if exc.used is not None:
                    self._count(engine, exc.used)
                raise
            self._count(engine, used)
            if reply is not None:
                try:
                    got = read(as_json(reply))
                except ValueError:
                    got = None
                if got is not None:
                    return got
                unread += 1
                if unread == 2 and engine is not self.small:  # each further try would cost a whole review
                    self.silence = "it answered twice, and neither reply could be read"
                    self.tell(f"{engine.name} gave no usable answer: {self.silence}")
                    return None
                continue
            why = " ".join((engine.trouble or "no reason given").split())
            self.silence = why.removeprefix("fatal: ")[:200]
            if why.startswith("fatal: "):  # somebody is waiting, and trying again does not bring a missing sign-in
                if engine is self.small:
                    raise Trouble(why.removeprefix("fatal: "), final=True)
                self.tell(f"{engine.name} does not answer: {why.removeprefix('fatal: ')}")
                return None
            again = crashed and engine is not self.small  # a program that ends without a word twice in a row does not recover by waiting
            crashed = "returned no answer" in why
            wait = wait if self.left() > wait + 900 and not (again and crashed) else 0
            self.tell(f"{engine.name} does not answer: {why[:300]}" + (f" Trying again in {wait} s." if wait else ""))
            if again and crashed:
                return None
            if self.stopped.wait(wait):
                raise Stopped("stopped by you")
        return None

    def _work_on(self, step: str, system: str, question: str, on_reply: Callable[[str], str | None] | None = None) -> str:
        """the small model works with the shell until it is done"""
        first = True

        def charge(used: Used) -> None:
            # A single run may need several replies. Its verifier can be interrupted
            # or call another model. Never attribute the reviewer's usage to this run.
            nonlocal first
            self._count(self.small, used, first)
            first = False

        job = Job(step, system, question, self.home / step, on_reply, self.guard, self._watch, self.left,
                  ran=lambda *x: self._ran(step, *x), pause=self._around, charge=charge)
        try:
            reply, used = self.small.work(job)
        except (Trouble, Stopped) as exc:
            if first and exc.used is not None:  # stopped before the engine supplied a reply
                charge(exc.used)
            raise
        if first:  # an engine that reports only the aggregate
            charge(used)
        return reply

    def _asked(self) -> str:
        """the request as the small model gets it, with what went before"""
        return (f"{self.before}\n\n# The request now\n\n" if self.before else "") + self.request + (
            "\n\n(An earlier attempt at this request broke off. What it had done so far still lies in the folder: look at it first.)" if self.again and not self.parts and self.kind != "question" else "")

    def _with_note(self, words: str) -> str:
        return words.replace("{note}", f" {self.note}" if self.note else "")

    # the steps

    def _classify(self) -> dict[str, Any]:
        form = self._ask(self.small, text("kind"), self.request[:20_000], effort="low", seconds=300) or {}
        for key, values, fact in (("wants", ("answer", "change", "result"), "request.wants"), ("may_change_files", ("yes", "no"), "request.may_change"), ("names_a_result", ("yes", "no"), "request.names_result"), ("at_once", ("yes", "no"), "request.at_once"), ("one_action", ("yes", "no"), "request.one_action"), ("one_look", ("yes", "no"), "request.one_look"), ("spelled_out", ("yes", "no"), "request.spelled_out")):
            if form.get(key) in values:
                self.facts.add((fact, form[key]))
        if type(form.get("asks")) is int:
            self.facts.add(("request.asks", form["asks"]))
        return {"form": form}

    def _part(self, name: str) -> dict[str, Any]:
        self.parts[name] = self._work_on(name, f"{text('question')}\n\n{text(name)}", self._asked())
        return {"characters": len(self.parts[name])}

    def _answer(self) -> dict[str, Any]:
        checks = [text("once_more")]
        self.answer = self._work_on("answer", f"{text('question')}\n\n{text('look')}", self._asked(), lambda reply: checks.pop() if checks else None)
        return {"characters": len(self.answer)}

    def _know(self) -> dict[str, Any]:
        """A question that needs nothing from the folder: one short reply of the strong model. If he does not answer, or finds that it does need the project, it goes the usual way"""
        assert self.reviewer is not None
        asked = (f"{self.before}\n\n# The question now\n\n" if self.before else "") + self.request
        got = self._ask(self.reviewer, text("knowledge"), asked, effort=effort_for_knowledge(self.reviewer.spec), seconds=600, read=lambda reply: reply if isinstance(reply.get("answer"), str) and reply.get("certainty") in CERTAINTY else None, waits=(5, 0))  # somebody waits, and there is another way
        if got is None or got.get("needs_the_project") == "yes" or not got["answer"].strip():
            self.facts = {f for f in self.facts if f[0] != "request.at_once"} | {("request.at_once", "no")}
            self.tell("This needs a look into the project" if got else "No answer from the strong model, so the working model takes the question")
            return {"knew": False}
        self.answer = got["answer"].strip() + CERTAINTY[got["certainty"]]
        return {"knew": True, "certainty": got["certainty"], "characters": len(self.answer)}

    def _join(self) -> dict[str, Any]:
        self.answer = join.join([self.parts[p] for p in ("explain", "names", "trials")])
        return {"characters": len(self.answer)}

    def _finish_question(self, workers: list[threading.Thread], finished: bool) -> None:
        """Restore experiments after the last command, not just after a successful answer.
        Unknown edits belong neither to this request's diff nor to its undo."""
        self.end = ""
        try:
            # Ctrl-C can interrupt the queue before the cancelled workers have
            # reported their last writes and charges. Never race a live writer.
            until = time.monotonic() + SETTLE_SECONDS
            for thread in workers:
                if thread.is_alive():
                    thread.join(max(0, until - time.monotonic()))
            if any(thread.is_alive() for thread in workers) or self.active:
                raise NoMark("Not every command has reported its end. Check your project files.")
            # Ctrl-C in the controller can arrive after replies were saved by
            # the workers but before the controller marked those parts done.
            self.facts.update(("part.done", name) for name in self.parts)
            now = self.marks.take()
            back: list[str] = []
            if self.exact:
                if now != self.seen:
                    self._saved(self.seen, now, prefer_new=True)
                changes = self.marks.changed(self.start, now)
                if changes:
                    back = self.marks.put_back(self.start, changes, self.home / "put-back")
                    self.tell(f"Reverted, because a question must not change files: {', '.join(back[:8])}{' …' if len(back) > 8 else ''}. Copies are in {self.home / 'put-back'}")
                    now = self.marks.take()
            self.end = now
            self.theirs = [name for _, name in self.marks.changed(self.start, now)]
            if self.theirs:
                self.tell(f"Changed during this question, by you or by the model, and left as they are: {', '.join(self.theirs[:8])}{' …' if len(self.theirs) > 8 else ''}")
            if finished and self.log:
                self.log[-1]["put_back"] = back
        except (NoMark, OSError) as exc:
            self.end = ""
            self.tell(f"HX could not restore the files after this question: {exc}")
            if finished:
                raise NoMark(str(exc)) from exc
        finally:
            try:
                self._state()
            except OSError as exc:
                if finished:
                    raise
                self.tell(f"HX could not save the interrupted question: {exc}")

    def _work(self) -> dict[str, Any]:
        self.answer = self.report = self._work_on("work", self._with_note(text("operation") if self.kind == "operation" else text("change")), self._asked(), None if self.kind == "operation" else self._loose_ends())
        if self.exact:
            self._pause(True)
        self.review_base = self.start
        self.after = self.marks.take()
        own = self._own(self.after)
        if not own:
            return {"changed": False}
        self.facts.add(("files.changed",))
        diff = self._diff(self.after)
        self.lines = sum(len(removed) + len(added) for removed, added in twins.hunks(diff))
        self.twins = twins.search(self.marks, self.after, diff)
        self.facts.add(("lines.changed", self.lines))
        return {"changed": True, "lines": self.lines, "remains": [f"{t['text'][:80]}: {f}:{n}" for t in self.twins or [] for f, n, _ in t["places"][:3]][:12]}

    def _loose_ends(self) -> Callable[[str], str | None]:
        """Asks once about what the last message leaves open: new files that it does not name, because test runs and tools leave some behind, and places in which something still stands that the change has replaced."""
        asked: list[str] = []

        def heard(reply: str) -> str | None:
            if asked:
                return None
            try:
                if self.exact:
                    self._pause(True)
                now, said = self.marks.take(), reply.lower()
                new = [n for sort, n in self._own(now) if sort == "A"]
                facts: list[Fact] = [f for n in new for f in [("file", n), ("file.new", n), *[("file.named", n)] * (Path(n).name.lower() in said)]]
                old = twins.search(self.marks, now, self._diff(now)) if ("request.spelled_out", "yes") in self.facts else None
            except NoMark:
                return None
            holds = {f"{f}:{n}": (f, t["text"]) for t in old or [] for f, n, _ in t["places"]}
            facts += [x for p, (f, _) in holds.items() for x in [("place", p), ("place.holds", p), *[("place.named", p)] * (Path(f).name.lower() in said)]]
            a = decide("steps", [*facts, *(f for f in self.facts if f[0] == "request.spelled_out")])
            files, places = sorted(n for n, in a.all("file.stray")), sorted(p for p, in a.all("place.open"))
            asked.extend(files + places)
            told = [text("stray").replace("{files}", _listed(files))] * bool(files) + [text("places").replace("{places}", _listed([f"{p}  `{' '.join(holds[p][1].split())[:80]}`" for p in places]))] * bool(places)
            return "\n\n".join(told) or None

        return heard

    def _diff(self, state: str) -> str:
        """what the models have changed, without the lines around it and without files that tools write"""
        return self.marks.diff(self.start, state, "-U0", paths=READ + [f":(exclude,literal){n}" for n in self.theirs])

    def _shown(self, before: str, after: str, *around: str) -> tuple[str, list[str]]:
        """A change as the reviewer reads it, and the files that are too long for him. He hears of everything that he does not see: otherwise he takes it for missing. around: how much stands around the lines, the most first"""
        text, unseen, notes = "", [], []
        for lines in around:
            text = self.marks.diff(before, after, lines, paths=READ + [f":(exclude,literal){n}" for n in self.theirs])
            if len(text) <= LONGEST_DIFF:
                break
        else:
            parts = [p for p in re.split(r"^(?=diff --git )", text, flags=re.M) if p]
            fits, size = set(), 0
            for i in sorted(range(len(parts)), key=lambda i: len(parts[i])):
                size += len(parts[i])
                if size <= LONGEST_DIFF:
                    fits.add(i)
            unseen = [p.partition("\n")[0].rpartition(" b/")[2].rstrip('"') for i, p in enumerate(parts) if i not in fits]
            text = "".join(parts[i] for i in sorted(fits)) or parts[0][:LONGEST_DIFF]
            notes.append(f"{'Too long to show here' if fits else 'Too long to show here completely'}, but changed as well: {', '.join(unseen[:40])}{' …' if len(unseen) > 40 else ''}")
        if tools := [n for _, n in self.marks.changed(before, after) if n not in self.theirs and any(fnmatchcase(n, w) for w in WRITTEN)]:
            notes.append(f"Also changed, and not shown because tools write these files: {', '.join(tools[:40])}{' …' if len(tools) > 40 else ''}")
        return f"```diff\n{text}\n```" + "".join(f"\n\n{n}" for n in notes), unseen

    def _review(self) -> dict[str, Any]:
        assert self.reviewer is not None
        yours = [f":(exclude,literal){n}" for n in self.theirs]
        diff = self.marks.diff(self.review_base, self.after, paths=[".", *yours])
        shown, unseen = self._shown(self.review_base, self.after, "-W", "-U12", "-U3")
        got = self._ask(self.reviewer, text("reader"), f"# The request\n{self.request}\n\n# The change, with the functions around it\n{shown}", read=lambda reply: remarks.read(reply, 14))
        points, lost = got or ([], 0)
        self.kept = remarks.sort(points, diff, found=self.twins, lines=self.lines)
        self.facts.add(("remarks_that_count", len(self.kept)))
        noticed = remarks.noticed(points, self.kept)
        if got:
            self._found(points, self.kept, lost)
        return {"answered": bool(got), "points": points, "kept": [points.index(p) for p in self.kept], "noticed": [points.index(p) for p in noticed]} | ({"lost": lost} if lost else {}) | ({"unseen": unseen} if unseen else {}) | ({} if got else {"why": self.silence})

    def _found(self, points: list[dict[str, Any]], kept: list[dict[str, Any]], lost: int) -> None:
        self.tell("No findings" if not points else f"{len(points)} finding{'s' * (len(points) != 1)}, {len(kept) or 'none'} accepted" + (f", {lost} more could not be read" if lost else "") + (" · /all shows the rest" if len(kept) < len(points) else ""))

    def _complete(self) -> dict[str, Any]:
        told = "\n".join(f"- {p['point']}" + (f" (why: {p['why']})" if p.get("why") else "") for p in self.kept)
        system = self._with_note(text("change").split("You are given a request")[0]) + text("maintainer").replace("{diff}", "")
        question = f"# The request\n\n{self.request}\n\n# What the colleague says about the change in the tree\n\n{self.report[:3000]}\n\n{text('told')}\n{told}"
        self.answer = self._work_on("complete", system, question, self._loose_ends())
        return {"changed": self.marks.take() != self.after}

    def _review_job(self, form: str) -> list[str]:
        """what still has to be done or shown. A reviewer who gives no usable answer adds nothing to it, and self.answered keeps that"""
        assert self.reviewer is not None
        self.tell("job: second pair of eyes")
        files, self.unseen = self._shown(self.start, self.marks.take(), "-U3")
        got = self._ask(self.reviewer, text("job_reader"), f"# The task\n{self.request}\n\n# The files as they are\n{files}\n\n# The form\n{form}", read=lambda reply: remarks.read(reply, 8))
        self.answered = bool(got)
        self.points, lost = got or ([], 0)
        self.counted = remarks.sort(self.points, job=True)
        if got:
            self._found(self.points, self.counted, lost)
        if self.counted:
            self.tell("job: completing")
        return [f"{p['point']}\n   Do: {p.get('do', '')}" for p in self.counted]

    def _check(self, command: str, seconds: int) -> tuple[str, int]:
        """A command with which the model verifies a requirement. HX runs it, so the rules hold for it as for any other. It may write files too"""
        why = self.guard.before(command)[0] if self.guard else ""
        if why:
            return why, 126
        if self.exact:
            self._pause(True)
        targets = linked.before(self.folder, self.marks.links, command)
        began, code = time.time(), 1
        try:
            output, code = shell(self.folder, command, seconds, self.stopped)
        finally:
            ended = time.time()
            self._record_links(targets)
            try:
                told, intact = self.guard.checked(command, code) if self.guard else ("", True)
            finally:
                if self.exact:
                    self._pause(False)
                with self.lock:
                    self.calls.append((began, ended, command))
        if not intact:
            return f"This result cannot be used. {told}", 126
        if told:
            self.tell(told)  # a reminder is not part of the command's output
        return output, code

    def _refused(self) -> list[str]:
        """the commands that a rule or you have refused"""
        return [*dict.fromkeys(" ".join(d["what"].split())[:200] for d in (self.guard.decisions() if self.guard else []) if d["action"] == "command" and d["outcome"].startswith("refused"))]

    def _hand_in(self, reply: str) -> str | None:
        """What the agent hears after a reply. What a rule has refused is no obstacle that it should find another way round"""
        got = self.keeper.reply(reply)
        if not got or not (refused := self._refused()):
            return got
        return got + "\n\nRefused by a rule:\n" + "\n".join(f"- `{c}`" for c in refused[-5:]) + f"\n{ANYWAY} A requirement that needs it has the state \"refused\"."

    def _stay(self) -> dict[str, Any]:
        self.points: list[dict[str, Any]] = []
        self.counted: list[dict[str, Any]] = []
        self.answered: bool | None = None  # has the reviewer said something? Nothing: he was not asked
        self.unseen: list[str] = []
        keeper = self.keeper = stay.Keeper(self._check, self.left, self._review_job if self.reviewer else None, self.small.harder, self._refused)
        self._work_on("stay", self._with_note(text("job")) + (f"\n\n{self.note}" if self.note else ""), self._asked(), self._hand_in)
        proof = keeper.proof()
        self.answer = keeper.said + (f"\n\nChecked by HX:\n{proof}" if proof else "")
        if self.exact:
            self._pause(True)
        if self._own(self.marks.take()):
            self.facts.add(("files.changed",))
        return {"accepted": keeper.accepted, "hands": keeper.log, "points": self.points, "kept": [i for i, p in enumerate(self.points) if any(p is c for c in self.counted)]} | ({} if self.answered is None else {"answered": self.answered}) | ({"why": self.silence} if self.answered is False else {}) | ({"unseen": self.unseen} if self.unseen else {})
