"""One agent for a question about a codebase, a change to a project or a job in a terminal.

The rules in the coding pack say what has been asked for and which step comes next; this file only carries the steps out. The models run in
the programs of models.py.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import threading
import time
from typing import Any, Callable

from . import join, remarks, stay
from .engine import Fact
from .guard import Guard
from .marks import Marks, NoMark
from .models import Engine, Job, Stopped, Trouble, Used
from .rules import decide
from .words import text

LONGEST_DIFF = 70_000
WRITTEN = [".", ":!*.lock", ":!*.sum", ":!package-lock.json"]  # what a reviewer reads: not the files that tools write
STEPS = {"classify": "reading the request", "explain": "explaining", "names": "collecting names and values", "trials": "trying it out", "join": "joining the parts",
         "work": "working", "review": "second pair of eyes", "complete": "completing", "stay": "working"}


@dataclass
class Outcome:
    kind: str
    text: str  # everything that was found
    seconds: float
    steps: list[dict[str, Any]] = field(default_factory=list)
    spent: dict[str, Used] = field(default_factory=dict)  # model -> tokens, dollars and runs
    short: str = ""  # what to read first

    @property
    def unproven(self) -> str:
        """what a job that has ended still lacks. Empty: every requirement is proven, or it was no job"""
        last = next((s for s in reversed(self.steps) if s.get("step") == "stay"), None)
        if not last:
            return ""
        if not last.get("hands"):
            return "The job ended with no proof of its result."
        hand = last["hands"][-1]
        n, of = sum(isinstance(i, int) for i, _ in hand["open"]), len(hand["form"])
        if n:
            return f"The job is not finished: {n} of {of} requirement{'' if of == 1 else 's'} {'is' if n == 1 else 'are'} not proven."
        return "The job is not finished: see what was left open." if hand["open"] else ""


def together(jobs: list[Callable[[], Any]]) -> list[Any]:
    """Runs them at the same time and returns what each returned, or the exception that it raised. An interrupt by the user is not held up by them."""
    done: queue.Queue[tuple[int, Any]] = queue.Queue()

    def work(i: int) -> None:
        try:
            done.put((i, jobs[i]()))
        except BaseException as exc:  # noqa: BLE001  it is handed on
            done.put((i, exc))

    for i in range(len(jobs)):
        threading.Thread(target=work, args=(i,), daemon=True).start()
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


def as_json(reply: str) -> dict[str, Any]:
    found = re.search(r"\{.*\}", reply or "", re.S)
    if not found:
        raise ValueError("no JSON in the reply")
    return json.loads(found[0])


def shell(folder: Path, command: str, seconds: int, stopped: threading.Event | None = None) -> tuple[str, int]:
    """a command of HX itself: (what it printed, its exit code). stopped: the user wants an end"""
    p = subprocess.Popen(["bash", "-c", command], cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    end = time.monotonic() + seconds

    def kill() -> bytes:
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        return p.communicate()[0]
    try:
        while True:
            try:
                out, code = p.communicate(timeout=max(0.0, min(0.2, end - time.monotonic())))[0], p.returncode
                break
            except subprocess.TimeoutExpired:
                if stopped and stopped.is_set():
                    raise Stopped("stopped by you") from None
                if time.monotonic() >= end:
                    out, code = kill(), 124
                    break
    except BaseException:  # also Ctrl-C: the command has a session of its own and would go on
        kill()
        raise
    return out[-400_000:].decode(errors="replace"), code


class Coder:
    """small does the work, reviewer (if there is one) is asked where the rules say so. home: the folder of this request. note: what the agent should know about this place.
    before: what was asked and answered here before. watch(step, command) hears of every command."""

    def __init__(self, folder: Path, small: Engine, reviewer: Engine | None = None, *, home: Path, guard: Guard | None = None, note: str = "", before: str = "", hours: float = 2.5,
                 tell: Callable[[str], None] | None = None, watch: Callable[[str, str], None] | None = None) -> None:
        self.folder, self.small, self.reviewer, self.home, self.guard, self.note, self.before, self.hours = Path(folder), small, reviewer, Path(home), guard, note, before, hours
        self.tell, self.watch, self.stopped = tell or (lambda _: None), watch or (lambda *_: None), threading.Event()
        self.marks, self.spent, self.lock = Marks(self.folder, self.home), {}, threading.Lock()
        self.local = threading.local()  # what the step of this thread has used
        self.ran_at: list[tuple[float, float]] = []  # when the commands of the models ran

    # what comes next

    def decide(self) -> tuple[list[tuple[str, ...]], str]:
        a = decide("steps", sorted(self.facts, key=str) + [("time_short",)] * (self.left() < 900))
        self.why = a.why
        return [("part", p) for p, in a.all("part.next")] + [(s,) for s, in a.all("next")], a.one("request.kind", "")

    def rule_of(self, step: tuple[str, ...]) -> tuple[str, list[Fact]]:
        """the rule that has decided for this step, and the facts behind it"""
        return self.why.get(("part.next", step[1]) if len(step) > 1 else ("next", step[0]), ("", []))

    def announce(self, steps: list[tuple[str, ...]], kind: str) -> None:
        self.tell(f"{kind + ': ' if kind else ''}{', '.join(STEPS[s[-1]] for s in steps)}")

    def left(self) -> float:
        return self.hours * 3600 - (time.time() - self.began)

    KEPT = ("request", "answer", "start", "after", "end", "report", "parts", "kept", "log")

    def run(self, request: str, kind: str = "") -> Outcome:
        """kind: question, change or job, if you have said it"""
        self.request, self.answer, self.start, self.after, self.end, self.report, self.again = request, "", "", "", "", "", False
        self.parts: dict[str, str] = {}
        self.kept: list[dict[str, Any]] = []
        self.log: list[dict[str, Any]] = []
        self.home.mkdir(parents=True, exist_ok=True)
        self.facts: set[Fact] = {f for f, there in ((("reviewer",), self.reviewer is not None), (("request.given", kind), kind), (("folder.versioned",), self._versioned())) if there}
        self.start = self.marks.take()
        return self._steps()

    def go_on(self) -> Outcome:
        """goes on with a request that broke off, from the last step that was finished"""
        state = json.loads((self.home / "state.json").read_text(encoding="utf-8"))
        for name in self.KEPT:
            setattr(self, name, state[name])
        self.spent = state["spent"]
        self.facts = {tuple(f) for f in state["facts"]} - {("reviewer",)} | ({("reviewer",)} if self.reviewer else set())
        self.again = True
        return self._steps()

    def _state(self) -> None:
        state = {name: getattr(self, name) for name in self.KEPT} | {"spent": self.spent, "facts": sorted(self.facts, key=str)}
        (self.home / "state.json").write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")

    def _steps(self) -> Outcome:
        self.began = time.time()
        self._state()
        try:
            while True:
                steps, kind = self.decide()
                if self.guard:
                    self.guard.kind = kind
                if not steps:
                    return Outcome(kind, self.answer, round(time.time() - self.began, 1), self.log, self.spent, self.parts.get("explain", "") or self.answer)
                self.announce(steps, kind)
                got = together([lambda s=s: self._timed(s) for s in steps])
                for step, told in zip(steps, got):
                    if not isinstance(told, BaseException):
                        self.facts.add(("part.done", step[1]) if len(step) > 1 else ("did", step[0]))
                        rule, because = self.rule_of(step)
                        self.log.append({"step": " ".join(step), "rule": rule, "because": [list(f) for f in because], **told})
                self._state()
                for told in got:
                    if isinstance(told, BaseException):
                        raise told
        except KeyboardInterrupt:
            self.stopped.set()
            for m in (self.small, self.reviewer):
                if m:
                    m.stop()
            raise
        finally:
            try:
                self.end = self.marks.take()
                self._state()
            except NoMark:
                pass

    def _timed(self, step: tuple[str, ...]) -> dict[str, Any]:
        began, self.local.used = time.time(), {}
        told = getattr(self, f"_{step[0]}")(*step[1:]) or {}
        return told | {"s": round(time.time() - began, 1), "used": self.local.used}

    def _ran(self, step: str, tool: str, given: str, ok: bool | None, seconds: float | None) -> None:
        """a tool call, for the trace of this request"""
        if seconds is not None:
            self.ran_at.append((time.time() - seconds - 0.2, time.time() + 0.1))
        try:
            with self.lock, open(self.home / "calls.jsonl", "a", encoding="utf-8", errors="replace") as out:
                out.write(json.dumps({"step": step, "tool": tool, "input": given[:100_000], "ok": ok, "seconds": seconds}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _versioned(self) -> bool:
        """Is the folder under version control? Code that somebody maintains is."""
        return shell(self.folder, "git -c safe.directory='*' rev-parse --is-inside-work-tree 2>/dev/null", 60)[0].strip() == "true"

    # the models

    def _count(self, engine: Engine, used: Used) -> None:
        with self.lock:
            for s in (self.spent.setdefault(engine.name, {}), getattr(self.local, "used", {})):
                for k, n in (used | {"runs": 1}).items():
                    s[k] = None if n is None or s.get(k, 0) is None else s.get(k, 0) + n  # None: the price is not known

    def _ask(self, engine: Engine, system: str, question: str, effort: str | None = None, seconds: int = 1500) -> dict[str, Any] | None:
        """one question without tools, answered with a JSON object"""
        for wait in (5, 60, 300, 0):
            reply, used = engine.ask(system, question, effort, seconds)
            self._count(engine, used)
            if reply is not None:
                try:
                    return as_json(reply)
                except ValueError:
                    continue
            why = " ".join((engine.trouble or "no reason given").split())[:300]
            if why.startswith("fatal: "):  # somebody is waiting, and trying again does not bring a missing sign-in
                if engine is self.small:
                    raise Trouble(why.removeprefix("fatal: "), final=True)
                self.tell(f"{engine.name} does not answer: {why.removeprefix('fatal: ')}")
                return None
            wait = wait if self.left() > wait + 900 else 0
            self.tell(f"{engine.name} does not answer: {why}" + (f" Trying again in {wait} s." if wait else ""))
            if self.stopped.wait(wait):
                raise Stopped("stopped by you")
        return None

    def _work_on(self, step: str, system: str, question: str, on_reply: Callable[[str], str | None] | None = None) -> str:
        """the small model works with the shell until it is done"""
        try:
            reply, used = self.small.work(Job(step, system, question, self.home / step, on_reply, self.guard, self.watch, self.left, ran=lambda *x: self._ran(step, *x)))
        except Trouble as exc:
            self._count(self.small, exc.used)
            raise
        self._count(self.small, used)
        return reply

    def _asked(self) -> str:
        """the request as the small model gets it, with what went before"""
        return (f"{self.before}\n\n# The request now\n\n" if self.before else "") + self.request + (
            "\n\n(An earlier attempt at this request broke off. What it had done so far still lies in the folder: look at it first.)" if self.again and not self.parts else "")

    def _with_note(self, words: str) -> str:
        return words.replace("{note}", f" {self.note}" if self.note else "")

    # the steps

    def _classify(self) -> dict[str, Any]:
        form = self._ask(self.small, text("kind"), self.request[:20_000], effort="low", seconds=300) or {}
        for key, values, fact in (("wants", ("answer", "change", "result"), "request.wants"), ("may_change_files", ("yes", "no"), "request.may_change"), ("names_a_result", ("yes", "no"), "request.names_result")):
            if form.get(key) in values:
                self.facts.add((fact, form[key]))
        if type(form.get("asks")) is int:
            self.facts.add(("request.asks", form["asks"]))
        return {"form": form}

    def _part(self, name: str) -> dict[str, Any]:
        self.parts[name] = self._work_on(name, f"{text('question')}\n\n{text(name)}", self._asked())
        return {"characters": len(self.parts[name])}

    def _by_a_command(self, name: str) -> bool:
        """Was this file last changed while a command of a model ran? If not, the user or another program has changed it meanwhile."""
        path = self.folder / name
        try:
            at = path.lstat().st_ctime
        except OSError:  # it was deleted: its folder tells when
            while not path.is_dir():
                path = path.parent
            at = path.stat().st_mtime
        return any(a <= at <= b for a, b in self.ran_at)

    def _join(self) -> dict[str, Any]:
        self.answer = join.join([self.parts[p] for p in ("explain", "names", "trials")])
        changes = self.marks.changed(self.start, self.marks.take())  # a question changes nothing
        own = [c for c in changes if self._by_a_command(c[1])]
        if own:
            self.marks.put_back(self.start, own, self.home / "put-back")
            self.tell(f"Reverted, because a question changes no files: {', '.join(n for _, n in own[:12])}{' …' if len(own) > 12 else ''}. Copies: {self.home / 'put-back'}")
        if other := [n for c, n in changes if (c, n) not in own]:
            self.tell(f"Changed meanwhile, but not during a command of HX, and left as they are: {', '.join(other[:12])}{' …' if len(other) > 12 else ''}")
        return {"characters": len(self.answer), "put_back": [n for _, n in own]}

    def _work(self) -> dict[str, Any]:
        self.answer = self.report = self._work_on("work", self._with_note(text("change")), self._asked())
        self.after = self.marks.take()
        if self.after != self.start:
            self.facts.add(("files.changed",))
        return {"changed": self.after != self.start}

    def _review(self) -> dict[str, Any]:
        assert self.reviewer is not None
        diff = self.marks.diff(self.start, self.after)
        shown = self.marks.diff(self.start, self.after, "-W", paths=WRITTEN)
        if len(shown) > LONGEST_DIFF:
            shown = self.marks.diff(self.start, self.after, "-U12", paths=WRITTEN)[:LONGEST_DIFF]
        reply = self._ask(self.reviewer, text("reader"), f"# The request\n{self.request}\n\n# The change, with the functions around it\n```diff\n{shown}\n```")
        points = [p for p in (reply or {}).get("points") or [] if isinstance(p, dict) and p.get("point")][:14]
        self.kept = remarks.sort(points, diff)
        self.facts.add(("remarks_that_count", len(self.kept)))
        if reply is not None:
            self.tell(f"{len(points)} remarks, {len(self.kept)} of them count")
        return {"answered": reply is not None, "points": points, "kept": [points.index(p) for p in self.kept]}

    def _complete(self) -> dict[str, Any]:
        told = "\n".join(f"- {p['point']}" + (f" (why: {p['why']})" if p.get("why") else "") for p in self.kept)
        system = self._with_note(text("change").split("You are given a request")[0]) + text("maintainer").replace("{diff}", "")
        question = f"# The request\n\n{self.request}\n\n# What the colleague says about the change in the tree\n\n{self.report[:3000]}\n\n{text('told')}\n{told}"
        self.answer = self._work_on("complete", system, question)
        return {"changed": self.marks.take() != self.after}

    def _review_job(self, form: str) -> list[str]:
        assert self.reviewer is not None
        self.tell("job: second pair of eyes")
        files = self.marks.diff(self.start, self.marks.take())[:LONGEST_DIFF]
        reply = self._ask(self.reviewer, text("job_reader"), f"# The task\n{self.request}\n\n# The files as they are\n{files}\n\n# The form\n{form}")
        self.points = [p for p in (reply or {}).get("points") or [] if isinstance(p, dict) and p.get("point")][:8]
        self.counted = remarks.sort(self.points, job=True)
        if reply is not None:
            self.tell(f"{len(self.points)} remarks, {len(self.counted)} of them count")
        if self.counted:
            self.tell("job: completing")
        return [f"{p['point']}\n   Do: {p.get('do', '')}" for p in self.counted]

    def _stay(self) -> dict[str, Any]:
        self.points: list[dict[str, Any]] = []
        self.counted: list[dict[str, Any]] = []
        keeper = self.keeper = stay.Keeper(lambda command, seconds: shell(self.folder, command, seconds, self.stopped), self.left, self._review_job if self.reviewer else None, self.small.harder)
        self._work_on("stay", self._with_note(text("job")) + (f"\n\n{self.note}" if self.note else ""), self._asked(), keeper.reply)
        proof = keeper.proof()
        self.answer = keeper.said + (f"\n\nChecked by HX:\n{proof}" if proof else "")
        if self.marks.take() != self.start:
            self.facts.add(("files.changed",))
        return {"accepted": keeper.accepted, "hands": keeper.log, "points": self.points, "kept": [i for i, p in enumerate(self.points) if any(p is c for c in self.counted)]}
