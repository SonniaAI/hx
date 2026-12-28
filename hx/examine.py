"""The second measure of a trial: is a change complete, so that a maintainer could merge it?

A change can pass its tests and still lack half of what belongs to it. So a strong model, the examiner, writes down for each change what a
maintainer would insist on, from the real commit and before it is held against any run. Then it holds what each arm has made against
this list. It is not told who made a change, and nothing in its question says so. It has no tools.

    requirements.md                       the lists. You can correct them, and what depends on them is judged anew
    runs/COMMIT/ARM/requirements.json     what is met, what is missing, and where
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
from pathlib import Path
import random
import re
import tempfile
from typing import TYPE_CHECKING, Any

from . import history
from .agent import as_json
from .history import Change, NoTrial, Pause, git
from .models import Spec
from .place import read, write
from .session import short
from .words import text

if TYPE_CHECKING:
    from .trial import Trial

USUAL = {"list": 0.06, "verdict": 0.06}  # dollars, until this trial has some of its own. With GPT-6.2 Sol (medium) it was 0.03 for each; stronger models cost at least twice as much
MOST = 12  # must-haves for one change
LONGEST = {"code": 60_000, "tests": 20_000}  # characters of a difference
OF_AGENTS = re.compile(r"(^|/)\.(hx|claude|codex|freehand|gemini|agents?|muse)(/|$)")  # what a program leaves behind would tell who it was
ASIDE = re.compile(r"(not foreseeable|not met by the real commit):", re.I)
HEAD = """# Requirements

What a maintainer would insist on before merging, for each change. {who} derived them from the original commits before it saw any
result. A change could be merged if its tests pass and every requirement is met. Correct what is wrong or unfair. Each requirement
begins with "- ". A requirement marked "- not foreseeable:" or "- not met by the real commit:" does not count; remove the mark to count
it. If you delete all requirements under a heading, that change is excluded from this measure. Changes that you edit are examined again.
"""


# ----------------------------------------------------------------------------------------------------------------------- files that you can change
def sheet(head: str, rows: list[tuple[Change, str]]) -> str:
    """a page with one heading for every change"""
    note = lambda c: f"{c.day}: {c.subject}".replace("--", "- -")  # noqa: E731
    return head + "".join(f"\n## {n}. {c.commit[:12]}\n<!-- {note(c)} -->\n\n{said}\n" for n, (c, said) in enumerate(rows, 1))


def sections(page: str) -> dict[str, str]:
    """{the first twelve characters of the commit: what stands under its heading}"""
    parts = re.split(r"(?m)^## \d+\. ([0-9a-f]{12})[ \t]*$", page)
    return {commit: re.sub(r"\A\s*<!--.*?-->", "", said, flags=re.S).strip() for commit, said in zip(parts[1::2], parts[2::2])}


def points_in(said: str) -> tuple[list[str], list[str]]:
    """(the must-haves that count, those that do not)"""
    points = [" ".join(re.split(r"(?m)^\s+Shown by:", item)[0].split()) for item in re.split(r"(?m)^[-*][ \t]+", said)[1:]]
    return [p for p in points if p and not ASIDE.match(p)], [p for p in points if ASIDE.match(p)]


# ----------------------------------------------------------------------------------------------------------------------- what the examiner reads
@contextlib.contextmanager
def applied(project: Path, parent: str, patch: Path) -> Iterator[tuple[str, dict[str, str]]]:
    """(the state after a patch, the environment in which git knows it). Nothing of it is written into the project's repository."""
    with tempfile.TemporaryDirectory(prefix="hx-index-") as at:
        (Path(at) / "objects").mkdir()
        objects = (project / git(project, "rev-parse", "--git-path", "objects").strip()).resolve()
        env = {"GIT_INDEX_FILE": str(Path(at) / "index"), "GIT_OBJECT_DIRECTORY": str(Path(at) / "objects"), "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(objects)}
        git(project, "read-tree", parent, env=env)
        git(project, "apply", "--cached", "--whitespace=nowarn", str(patch.resolve()), env=env)
        yield git(project, "write-tree", env=env).strip(), env


def cut(diff: str, most: int) -> str:
    return diff if len(diff) <= most else diff[:most] + "\n[The change goes on, but the rest is not shown. Do not count something as missing only because it may stand there.]"


def shown(project: Path, before: str, after: str, env: dict[str, str] | None = None, tests: bool = False) -> str:
    """A change with the functions around it: its code, or its tests. Without lock files, generated files and what agents leave behind."""
    names = [n for n in git(project, "diff", "--no-renames", "--name-only", "-z", before, after, env=env).split("\0") if n and not history.GENERATED.search(n) and not OF_AGENTS.search(n)]
    names = [f":(literal){n}" for n in names if bool(history.TEST_FILE.search(n) or history.TEST_FOLDER.search(n)) == tests]
    if not names:
        return ""
    most = LONGEST["tests" if tests else "code"]
    for around in ("-W", "-U12", "-U3"):
        diff = git(project, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", around, before, after, "--", *names, env=env)
        if len(diff) <= most:
            break
    return cut(diff, most)


def made(project: Path, c: Change, patch: Path) -> str:
    """what an arm has made, as the examiner reads it"""
    if not history.read(patch).strip():
        return ""
    parent = c.parent.split()[0]
    try:
        with applied(project, parent, patch) as (state, env):
            return shown(project, parent, state, env)
    except NoTrial:  # for example a file that is not in UTF-8: then with fewer lines around it
        parts = re.split(r"(?m)^(?=diff --git )", history.read(patch))
        name = lambda part: part.partition("\n")[0].rpartition(" b/")[2]  # noqa: E731
        return cut("".join(p for p in parts if p.startswith("diff --git ") and not any(x.search(name(p)) for x in (history.GENERATED, OF_AGENTS, history.TEST_FILE, history.TEST_FOLDER))), LONGEST["code"])


# -------------------------------------------------------------------------------------------------------------------------------- the examiner
class Examiner:
    def __init__(self, trial: Trial, spec: Spec) -> None:
        self.trial, self.spec, self.name = trial, spec, " ".join(x for x in (spec.model or "its usual model", spec.effort) if x)
        self.state: dict[str, Any] = trial.state.setdefault("examination", {})
        for key, empty in (("lists", {}), ("dollars", 0.0), ("list", [0, 0.0]), ("verdict", [0, 0.0])):
            self.state.setdefault(key, empty)

    def expected(self, kind: str) -> float:
        """dollars for a list (with its check), or for the verdict on one change (all readings)"""
        n, dollars = self.state[kind]
        return dollars / n if n else USUAL[kind]

    def afford(self, kind: str) -> None:
        t = self.trial
        if t.most - t.now < self.expected(kind):
            raise Pause(f"${t.now:.2f} of ${t.most:g} are spent, and the examination would exceed the remaining budget.")

    def ask(self, kind: str, system: str, question: str, understood: Callable[[dict[str, Any]], Any]) -> Any:
        """one question without tools, asked again if the answer is of no use"""
        model = self.trial.make(self.spec, self.trial.project, self.trial.tell)
        for _ in range(3):
            reply, used = model.ask(system, question.encode("utf-8", "replace").decode(), seconds=900)
            self.state["dollars"] += used["dollars"] or 0
            self.state["unknown"] = self.state.get("unknown", False) or used["dollars"] is None
            self.state[kind][1] += used["dollars"] or 0
            self.trial.pay(used["dollars"])
            if reply is None:
                if model.trouble.startswith("fatal: "):
                    raise Pause(f"The examiner {model.name} did not respond: {model.trouble.removeprefix('fatal: ')}. Select another one with --examiner ENGINE/MODEL:EFFORT, or none with --no-examiner")
                continue
            try:
                return understood(as_json(reply))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        raise Pause(f"The examiner {model.name} returned no usable answer. {model.trouble}".strip())

    # the lists

    def file(self) -> Path:
        return self.trial.home / "requirements.md"

    def due(self, asked: dict[str, str]) -> list[Change]:
        """The changes that need a list. One that you have changed stays, also if the request or the examiner is another one now."""
        have, out = sections(history.read(self.file())), []
        for c in self.trial.chosen():
            old, body = self.state["lists"].get(c.commit), have.get(c.commit[:12])
            if c.commit in asked and (not old or body is None or old["for"] != [self.name, asked[c.commit]] and body == old["text"]):
                out.append(c)
        return out

    def lists(self, asked: dict[str, str]) -> None:
        """Writes the lists that are missing, before the runs."""
        for c in self.due(asked):
            self.afford("list")
            self.trial.tell(f"Deriving requirements: {short(c.subject, 60)}")
            body = self.written(c, asked[c.commit])
            self.state["list"][0] += 1
            self.state["lists"][c.commit] = {"for": [self.name, asked[c.commit]], "text": body}
            have = sections(history.read(self.file())) | {c.commit[:12]: body}
            self.trial.keep()
            write(self.file(), sheet(HEAD.format(who=self.name), [(x, have[x.commit[:12]]) for x in self.trial.chosen() if x.commit[:12] in have]))

    def written(self, c: Change, request: str) -> str:
        """The list for one change. The real commit is held against it as well: what it does not meet itself cannot be asked of others."""
        project, parent = self.trial.project, c.parent.split()[0]
        code, tests = shown(project, parent, c.commit), shown(project, parent, c.commit, tests=True)

        def understood(got: dict[str, Any]) -> list[tuple[str, str, bool]]:
            points = [(" ".join(p["point"].split()), " ".join(str(p.get("where") or "").split()), p.get("foreseeable") is not False) for p in got["must"][:MOST] if p["point"].strip()]
            if not points:
                raise ValueError("no must-haves")
            return points

        points = self.ask("list", text("musthaves"), f"# The request\n{request}\n\n# What the project said about its change\n{c.message[:4000]}\n\n# The change that the project merged\n```diff\n{code}\n```\n\n# Its tests\n```diff\n{tests}\n```", understood)
        fair = [p for p in points if p[2]]
        met = self.reading("list", self.question(request, code), [p[0] for p in fair]) if fair else []
        kept = [p for p, m in zip(fair, met) if m["met"]]
        line = lambda p, before="": f"- {before}{p[0]}" + (f"\n  Shown by: {p[1]}" if p[1] else "")  # noqa: E731
        return "\n".join([*map(line, kept), *(line(p, "not foreseeable: ") for p in points if not p[2]), *(line(p, "not met by the real commit: ") for p, m in zip(fair, met) if not m["met"])])

    def points(self, c: Change) -> tuple[list[str], list[str]]:
        """(the must-haves that count, those that do not), as they stand in the file now"""
        return points_in(sections(history.read(self.file())).get(c.commit[:12], ""))

    # the verdicts

    @staticmethod
    def question(request: str, change: str, merged: str = "") -> str:
        """What the examiner gets. The list comes last, so that a service has to read what stands before it only once."""
        return f"# The request\n{request}\n\n" + (f"# The change that the project merged, for comparison\n```diff\n{merged}\n```\n\n" if merged else "") + f"# The change under review\n```diff\n{change}\n```\n\n"

    def reading(self, kind: str, question: str, points: list[str]) -> list[dict[str, Any]]:
        """what one reading says about every point"""
        def understood(got: dict[str, Any]) -> list[dict[str, Any]]:
            said = {p["n"]: p for p in got["points"]}
            if set(said) != set(range(1, len(points) + 1)) or any(type(p["met"]) is not bool for p in said.values()):
                raise ValueError("not every point has its verdict")
            return [{"met": said[n]["met"], "where": short(str(said[n].get("where") or ""), 120), "why": short(str(said[n].get("why") or ""), 200)} for n in sorted(said)]

        return self.ask(kind, text("examine"), question + "# The must-haves\n" + "\n".join(f"{n}. {p}" for n, p in enumerate(points, 1)), understood)

    def verdicts(self, request: str, change: str, merged: str, points: list[str]) -> list[dict[str, Any]]:
        """Two readings, the second with the points in the opposite order. Where they disagree a third one decides."""
        if not change:
            return [{"met": False, "where": "", "why": "Nothing was changed outside of tests.", "readings": []} for _ in points]
        question = self.question(request, change, merged)
        one, two = self.reading("verdict", question, points), self.reading("verdict", question, points[::-1])[::-1]
        split = [i for i in range(len(points)) if one[i]["met"] != two[i]["met"]]
        last = dict(zip(split, self.reading("verdict", question, [points[i] for i in split]))) if split else {}
        return [last.get(i, one[i]) | {"readings": [r[i]["met"] for r in (one, two, last) if r is not last or i in last]} for i in range(len(points))]

    def verdict(self, c: Change, arm: str, request: str) -> dict[str, Any]:
        """what was found, or nothing if that is still to be done: also if the list, the request or the examiner is another one now"""
        got, points = read(self.trial.at(c, arm) / "requirements.json"), self.points(c)[0]
        return got if points and (got.get("points"), got.get("request"), got.get("examiner")) == (points, request, self.name) else {}

    def open(self, asked: dict[str, str]) -> list[tuple[Change, str]]:
        """The results that lie there and are still to be judged, also those whose list is still to be written."""
        due = {c.commit for c in self.due(asked)}
        done = lambda c, arm: self.trial.result(c, arm, asked[c.commit]).get("status") in ("passed", "failed")  # noqa: E731
        return [(c, arm) for c in self.trial.chosen() if c.commit in asked and (c.commit in due or self.points(c)[0]) for arm in self.trial.arms if done(c, arm) and (c.commit in due or not self.verdict(c, arm, asked[c.commit]))]

    def judge(self, c: Change, request: str) -> None:
        """Judges what the arms have made of one change, in an order that says nothing."""
        t = self.trial
        todo = [t.at(c, arm) for x, arm in self.open({c.commit: request}) if x.commit == c.commit]
        random.shuffle(todo)
        points, merged = self.points(c)[0], shown(t.project, c.parent.split()[0], c.commit) if todo else ""
        for n, at in enumerate(todo, 1):
            self.afford("verdict")
            t.tell(f"  examining result {n} of {len(todo)}")
            before = self.state["dollars"]
            found = self.verdicts(request, made(t.project, c, at / "change.diff"), merged, points)
            self.state["verdict"][0] += 1
            t.keep()
            write(at / "requirements.json", {"examiner": self.name, "request": request, "points": points, "verdicts": found, "dollars": self.state["dollars"] - before})
