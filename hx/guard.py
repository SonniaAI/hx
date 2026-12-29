"""Holds an agent to rules: locks, questions and reminders.

    lock     what it is about does not happen. The agent hears why
    ask      you are asked first. If nobody is there to answer, it does not happen
    remind   the agent hears something, once, and goes on

They can be about a command (before it runs), about a file (after a command has changed it: if it is not allowed, the file is put back) and
about the end of the work. Every decision is written down with the rule and the facts behind it.

A rule sees the command as it stands there. What a script does inside, it does not see: the files that come out of it, it does. If a line
holds several commands, every one of them is checked by itself and the line as a whole, so what is allowed for one does not cover its neighbour.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any, Callable, Iterator

from .engine import Fact, Fired, apply, pattern
from .marks import Marks, NoMark
from .permission import commit_request
from .shell import Read, read

Ask = Callable[[str, str], bool]  # (what it is about, the question) -> yes
ANYWAY = "Do not look for a way round it. If the task cannot be done without it, say so in your answer."
HIDDEN = "It has run in a line that does not say how it ended, because of a pipe, `;`, `||` or `&`. Run it by itself."
END = "This message comes from HX, which checks the work in this folder against rules that the user has set. The work cannot end yet."
MOST_REFUSALS = 4  # so often the end of a run is refused by the same rule


def heard(before: str, f: Fired) -> str:
    """Not allowed by the rule “Server”: Releases are made by hand. A rule without a name of its own is called by its first words, which are not said twice"""
    return f"{before}: {f.say}" if f.say.startswith(f.rule.removesuffix(" …")) else f"{before} by the rule “{f.rule}”: {f.say}"


def spoken(program: dict[str, Any]) -> tuple[set[str], set[str]]:
    """the facts that a program looks at, and the actions that its locks are about"""
    names: set[str] = set()

    def visit(x: Any) -> None:
        if isinstance(x, list):
            if len(x) > 1 and x[0] in ("is", "not") and isinstance(x[1], str):
                names.add(x[1])
            for y in x:
                visit(y)

    for rule in [r for group in program["strata"] for r in group] + program["locks"]:
        visit(rule["when"])
    return names, {a for lock in program["locks"] for a in lock["on"]}


class Guard:
    def __init__(self, folder: Path | str, packs: dict[str, dict[str, Any]], home: Path, *, kind: str = "", ask: Ask | None = None,
                 cost: Callable[[], float | None] | None = None, tell: Callable[[str], None] | None = None) -> None:
        """packs: name -> program. home: where the state and the record of decisions lie. The state is on the disk, because a hook of another program is a process of its own."""
        self.folder, self.packs, self.home, self.kind = Path(folder).resolve(), packs, Path(home), kind
        self.ask, self.cost, self.tell, self.lock = ask, cost, tell or (lambda _: None), threading.RLock()
        seen = [spoken(p) for p in packs.values()]
        self.facts = set().union(*(names for names, _ in seen)) if seen else set()
        self.about = set().union(*(actions for _, actions in seen)) if seen else set()
        self.watch_files = "edit" in self.about or bool(self.facts & {"changed", "files_changed", "passed"})
        self.marks = Marks(self.folder, self.home)
        self.at = ""  # where commands run, if that is not the folder
        self.asked: tuple[str, Fired] | None = None  # the pack and the rule that ask right now
        self.unseen = ""  # the state before a run whose commands cannot be seen one by one

    # the state

    @contextmanager
    def _state(self) -> Iterator[dict[str, Any]]:
        self.home.mkdir(parents=True, exist_ok=True)
        with self.lock, open(self.home / "guard.lock", "w") as f:
            try:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX)
            except (ImportError, OSError):
                pass
            path = self.home / "guard.json"
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {"began": time.time(), "did": [], "passed": [], "changed": [], "reminded": [], "agreed": [], "refused": {}, "tree": ""}
            yield state
            new = path.with_suffix(".new")
            new.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            os.replace(new, path)

    def _request(self) -> list[str]:
        """what you have asked for, and what you have added while the work was under way. Nothing is known of it if another program calls the guard by itself"""
        try:
            p = json.loads((self.home / "request.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(p, dict) or any(not isinstance(p.get(k, ""), str) for k in ("request", "added")):
            return []
        return [x for x in (p.get("request"), p.get("added")) if x]

    def _known(self, s: dict[str, Any]) -> list[Fact]:
        facts: list[Fact] = [("run", x) for x in s["did"]] + [("passed", x) for x in s["passed"]] + [("changed", x) for x in s["changed"]]
        facts += [("files_changed", len(s["changed"])), ("minutes", int((time.time() - s["began"]) / 60))]
        if self.kind:
            facts.append(("request.kind", self.kind))
        if "request.text" in self.facts:
            facts += [("request.text", x) for text in self._request() for x in dict.fromkeys((text[:20_000], text[:20_000].lower()))]
        if self.cost and (spent := self.cost()) is not None:
            facts.append(("cost", int(spent * 100)))
        if "branch" in self.facts:
            try:
                out = subprocess.run(["git", "-c", "core.fsmonitor=false", "symbolic-ref", "--short", "-q", "HEAD"], cwd=self.folder, capture_output=True, text=True, timeout=10).stdout.strip()
                facts += [("branch", out)] * bool(out)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return facts

    def _record(self, action: str, what: str, pack: str, f: Fired, outcome: str) -> None:
        row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "action": action, "what": what[:2000], "pack": pack, "rule": f.rule, "kind": f.kind, "outcome": outcome, "because": [list(b) for b in f.because][:20]}
        with open(self.home / "decisions.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _speak(self, s: dict[str, Any], action: str, what: str, *views: list[Fact]) -> tuple[str, list[str]]:
        """(why it does not happen, or nothing; reminders). views: the facts, for a line of several commands once for each of them.
        Locks go before questions, so nobody is asked about what is locked anyway."""
        found = {(pack, f.rule, f.kind): (pack, f) for facts in reversed(views) for pack, program in self.packs.items() if any(action in lock["on"] for lock in program["locks"]) for f in apply(program, facts, action).fired}
        fired = [found[k] for pack in self.packs for k in found if k[0] == pack]
        for pack, f in fired:
            if f.kind == "lock":
                self._record(action, what, pack, f, "refused")
                self.tell(f"refused by the rule “{f.rule}”  {' '.join(what.split())[:100]}")
                if action == "finish":
                    return f"{END} {f.say if f.say.startswith(f.rule.removesuffix(' …')) else f'The rule “{f.rule}” says: {f.say}'} {ANYWAY}", []
                return f"{heard('Not allowed', f)} {ANYWAY}", []
        for pack, f in fired:
            if f.kind == "ask" and [f"{pack}/{f.rule}", what] not in s["agreed"]:
                if self.ask is None:
                    self._record(action, what, pack, f, "refused, nobody was there to ask")
                    self.tell(f"refused by the rule “{f.rule}”, because nobody is here to answer  {' '.join(what.split())[:100]}")
                    return f"The user has to be asked first (rule “{f.rule}”), and nobody is here to answer: {f.say} {ANYWAY}", []
                self.asked = (pack, f)
                part = ", ".join(dict.fromkeys(str(b[-1]) for b in f.because if b[0].startswith("command.") and len(str(b[-1])) < 100))
                if not self.ask(what, f"{f.say} ({part})" if part and part != what else f.say):
                    self._record(action, what, pack, f, "refused by you")
                    return f"The user was asked and said no: {f.say} {ANYWAY}", []
                self._record(action, what, pack, f, "allowed by you")
                s["agreed"].append([f"{pack}/{f.rule}", what])
        notes = []
        for pack, f in fired:
            if f.kind == "remind" and f"{pack}/{f.rule}" not in s["reminded"]:
                s["reminded"].append(f"{pack}/{f.rule}")
                self._record(action, what, pack, f, "reminded")
                notes.append(heard("Reminder", f))
        return "", notes

    # what an agent does

    def begin(self) -> None:
        """keeps the state of the files before the first command"""
        if self.watch_files:
            with self._state() as s:
                if not s["tree"]:
                    s["tree"] = self.marks.take()

    def _starting(self, s: dict[str, Any]) -> str:
        """Only commands own the interval from approval to completion. Don't take a new
        baseline while another tool is writing, even when its hook is a separate process."""
        if not self.watch_files:
            return ""
        if s.get("pending_check"):
            return "HX could not check the previous action's files. Check the project before continuing."
        if not s.get("active"):
            try:
                now = self.marks.take()
            except NoMark as exc:
                return f"HX could not check the files before this action: {exc}. The action was not started."
            if now != s["tree"]:
                # Saved between tools: not a change by the agent. Earlier test passes are stale.
                s["tree"], s["passed"] = now, []
        s["active"] = s.get("active", 0) + 1
        return ""

    def before(self, command: str) -> tuple[str, str]:
        """(why the command does not run, or nothing; what the agent is reminded of)"""
        if "command" not in self.about:
            if not self.watch_files:
                return "", ""
            with self._state() as s:
                return self._starting(s), ""
        got = read(command, self.folder, at=(self.at,))
        with self._state() as s:
            known = [("command.text", command), *self._known(s)]
            # Outside HX, standalone tool hooks have no user request to interpret.
            commit = "request.commit" in self.facts and "git commit" in got.runs and bool(self.kind or (self.home / "request.json").exists())
            if commit:
                instructions = self._request()
                permission = commit_request(instructions, self.kind)
                if permission == "yes":
                    repeat = s.get("commit_started") or "git commit" in s["did"]
                    multiple = sum("git commit" in r.runs for r in got.parts) != 1
                    wider = "staged" in instructions[-1].lower() and any(run in got.runs for run in ("git commit --all", "git add"))
                    if repeat or multiple or wider:
                        permission = "ask"
                known.append(("request.commit", permission))
                # The same command can commit different files next time. An interactive
                # answer is for this attempt, not a standing exception on disk.
                s["agreed"] = [a for a in s["agreed"] if a[1] != command]
            why, notes = self._speak(s, "command", command, *([*(("command.runs", x) for x in r.runs), *(("command.names", x) for x in r.names), *known] for r in ([got] if len(got.parts) < 2 else [got, *got.parts])))
            if commit and not why and self._request() != instructions:
                # An answer to an earlier confirmation does not override a new instruction.
                why = "The request changed during approval. The commit was not started. Check the latest instructions."
                self.tell(why)
            why = why or self._starting(s)
            if commit and not why:
                s["commit_started"] = True  # under the same lock for concurrent workers and hooks
            return why, "\n".join(notes)

    def after(self, command: str, code: int | None, key: str = "") -> str:
        """what the agent hears after a command, for example that a file was put back. code: how it ended; None if that is not known yet, then settle() says so later"""
        return self.checked(command, code, key)[0]

    def checked(self, command: str, code: int | None, key: str = "") -> tuple[str, bool]:
        """Message to the worker and whether the files it checked survived the guard."""
        with self._state() as s:
            got = read(command, self.folder, at=(self.at,)) if self.facts & {"run", "passed"} else Read()
            s["did"] = list(dict.fromkeys([*s["did"], *got.runs]))[-3000:]
            tree = s["tree"]
            told, intact = self._files(s)
            if not intact:
                # Even exit 0 cannot prove a check on files that had to be reverted.
                s["passed"] = []
                return told, False
            passed = got.sure if s["tree"] == tree else got.last  # what ran before files were changed says nothing about them
            if code is None:
                s["unsure"] = [*s.get("unsure", []), [key, passed, got.runs, s["tree"]]][-50:]
                return told, True
            self._ended(s, passed if not code else [], got.runs if not code else [])
            return told, True

    def settle(self, codes: Callable[[set[str]], dict[str, int]]) -> None:
        """how commands have ended of which that was not known. codes: key -> exit code, for those that are known by now"""
        with self._state() as s:
            waiting = s.get("unsure", [])
            known = codes({w[0] for w in waiting}) if waiting else {}
            for key, passed, runs, tree in waiting:
                if known.get(key) == 0:
                    self._ended(s, passed if tree == s["tree"] else [], runs)
            s["unsure"] = [w for w in waiting if w[0] not in known]

    def _ended(self, s: dict[str, Any], passed: list[str], runs: list[str]) -> None:
        s["passed"] = list(dict.fromkeys([*s["passed"], *passed]))[-3000:]
        s["hidden"] = [x for x in dict.fromkeys([*s.get("hidden", []), *runs]) if x not in s["passed"]][-1000:]

    def _files(self, s: dict[str, Any]) -> tuple[str, bool]:
        if not self.watch_files:
            return "", True
        s["active"] = max(0, s.get("active", 0) - 1)
        try:
            now = self.marks.take()
            changes = self.marks.changed(s["tree"], now) if s["tree"] else []
        except NoMark as exc:
            s["passed"] = []
            s["pending_check"] = True
            self.tell(f"The changed files could not be checked: {exc}")
            return "HX could not check the files this time. Stop and tell the user.", False
        s.pop("pending_check", None)
        told, back = [], []
        for sort, name in changes:
            why, notes = self.file(s, name, new=sort == "A", deleted=sort == "D")
            told += notes
            if why:
                back.append((sort, name))
                told.append(f"HX reverted {name}. {why}")
        if back:
            self.marks.put_back(s["tree"], back, keep=self.home / "put-back")
            self.tell(f"Reverted: {', '.join(n for _, n in back[:12])}{' …' if len(back) > 12 else ''}."
                      + (f" HX cannot tell who saved a file during a command. A copy is in {self.home / 'put-back'}" if any(sort != "D" for sort, _ in back) else ""))
            now = self.marks.take()
        kept = [name for change in changes if change not in back for name in change[1:]]
        if kept:
            s["changed"], s["passed"] = list(dict.fromkeys([*s["changed"], *kept]))[-5000:], []
        s["tree"] = now
        return "\n".join(told), not back

    def file(self, s: dict[str, Any], name: str, *, new: bool = False, deleted: bool = False) -> tuple[str, list[str]]:
        if "edit" not in self.about:
            return "", []
        facts = [("file", name), ("file.path", name, name), *[("file.new", name)] * new, *[("file.deleted", name)] * deleted, *self._known(s)]
        return self._speak(s, "edit", f"{'delete' if deleted else 'create' if new else 'change'} {name}", facts)

    def edit(self, name: str) -> tuple[str, str]:
        """before a program writes a file with a tool of its own"""
        with self._state() as s:
            why, notes = self.file(s, name, new=not (self.folder / name).exists())
            return why or self._starting(s), "\n".join(notes)

    def edits(self, files: list[tuple[str, bool, bool]]) -> tuple[str, str]:
        """the same for several files at once: (path, is it new, is it deleted)"""
        with self._state() as s:
            told: list[str] = []
            for name, new, deleted in files:
                why, notes = self.file(s, name, new=new, deleted=deleted)
                told += notes
                if why:
                    return why, ""
            return self._starting(s), "\n".join(told)

    def ending(self) -> str:
        """why the work cannot end yet, or nothing"""
        if "finish" not in self.about:
            return ""
        with self._state() as s:
            why, notes = self._speak(s, "finish", "end the work", self._known(s))
            if why:
                s["refused"][why] = s["refused"].get(why, 0) + 1
                if s["refused"][why] > MOST_REFUSALS:
                    self.tell("The work ends although a rule is not met. See decisions.jsonl.")
                    return ""
                return why.replace(ANYWAY, "Do what is missing, then end again.") + (f" {HIDDEN}" if self._hidden(s) else "")
            return "\n".join(notes)

    def _hidden(self, s: dict[str, Any]) -> bool:
        """whether something that has to pass has run in a line that does not say how it ended"""
        def patterns(x: Any) -> Iterator[str]:
            if isinstance(x, list):
                if x[:2] == ["not", "passed"]:
                    yield from (y for y in x[2] if isinstance(y, str) and y[:1] != "?")
                elif len(x) == 2 and x[0] == "none" and any(isinstance(y, list) and y[:2] == ["is", "passed"] for y in x[1]):
                    yield from (z for y in x[1] if isinstance(y, list) and y[0] in ("in", "like") for z in ([y[2]] if isinstance(y[2], str) else y[2]))
                for y in x:
                    yield from patterns(y)
        wanted = [pattern(t) for p in self.packs.values() for lock in p["locks"] if "finish" in lock["on"] for t in patterns(lock["when"])]
        return any(w.fullmatch(x) for w in wanted for x in s.get("hidden", ()))

    # a program whose commands HX cannot see one by one

    def whole_run(self) -> str:
        """checks the files that a whole run has left behind"""
        with self._state() as s:
            return self._files(s)[0]

    def decisions(self) -> list[dict[str, Any]]:
        try:
            return [json.loads(line) for line in (self.home / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]
        except OSError:
            return []
