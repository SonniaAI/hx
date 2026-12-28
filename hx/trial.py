"""hx trial: does a small model with HX do as well on this project as what is used today, and what does that cost?

Changes of the past are made once more by every arm of the trial, each time in a fresh folder that knows nothing of what came later. The tests
that came with the change decide, and an examiner says whether anything is missing (examine.py). Everything lies in the project under .hx/trial:

    trial.md, trial.html   the report
    requests.md            what the models are asked. You can change it before anything runs
    requirements.md          what a maintainer would insist on. You can change it at any time
    state.json             which changes were looked at, and what it has cost so far
    runs/COMMIT/ARM        result.json, change.diff, tests.txt, commands.txt, requirements.json, and what the models left behind in work/

What is finished is not done again, so a trial that has stopped goes on when it is called once more.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from typing import Any

from . import history, proof
from .agent import as_json, together
from .examine import Examiner, sections, sheet
from .history import Change, NoTrial, Pause
from .models import ENGINES, NOTHING, PRICES, Claude, Engine, Job, Program, Spec, Trouble, Used, engine, priced
from .place import read, write
from .session import Session, short
from .setup import Setup, examiner_of, usual_examiner
from .words import text

USUAL = {"small": 0.06, "hx": 0.26, "strong": 0.5, "claude": 0.5, "codex": 0.5}  # dollars a change until this trial has runs of its own. The first two come from our changes to other projects, the others are guessed
WRITING = 0.03  # dollars for a request
HOPELESS = 12  # so many changes that do not fit in a row, with none that does: then something is wrong with the test command
TOO_DEAR = re.compile(r"max_cost_usd|max_budget")


# ------------------------------------------------------------------------------------------------------------------------- what is used today
class ClaudeToday(Claude):
    """Claude Code with your own settings, as you would call it in a script. HX adds no word of its own."""

    def _begin(self, job: Job) -> Callable[[str], tuple[str, Used]]:
        return lambda said: self._call(["--permission-mode", "acceptEdits", "--allowedTools", "Bash,Read,Edit,Write,Glob,Grep"], said, job.left(), lambda c: job.watch(job.step, c))[:2]


class Codex(Program):
    """Codex with your own settings. It does not say what a run costs, so HX counts its tokens."""

    title, program, install = "Codex", "codex", "Install it from openai.com/codex and sign in."

    def _call(self, said: str, seconds: float, sandbox: str, folder: Path, watch: Callable[[str], None] = lambda _: None) -> tuple[str, Used]:
        used, reply, wrong = dict(NOTHING), [""], [""]

        def hear(e: dict[str, Any]) -> None:
            item = e.get("item") or {}
            if e.get("type") == "item.started" and item.get("type") == "command_execution":
                watch(str(item.get("command") or ""))
            elif e.get("type") == "item.completed" and item.get("type") == "web_search":
                watch(f"websearch {item.get('query') or ''}")
            elif e.get("type") == "item.completed" and item.get("type") == "agent_message":
                reply[0] = str(item.get("text") or "")
            elif e.get("type") == "turn.completed":
                for name, key in (("in", "input_tokens"), ("cached", "cached_input_tokens"), ("out", "output_tokens")):
                    used[name] += int((e.get("usage") or {}).get(key) or 0)
            elif e.get("type") in ("turn.failed", "error"):
                wrong[0] = str((e.get("error") or {}).get("message") or e.get("message") or "it broke off")

        errors = self._run(["codex", "exec", "--json", "--skip-git-repo-check", "--sandbox", sandbox, *(["--model", self.spec.model] if self.spec.model else []), *self._args(), "-"], said, seconds, hear, folder=folder)
        spent = codex_price(self.name, used)
        if not reply[0]:
            raise Trouble(f"Codex: {' '.join((wrong[0] or errors or 'no answer').split())[-400:]}", spent)
        return reply[0], spent

    def _answer(self, system: str, question: str, effort: str, seconds: int) -> tuple[str, Used]:
        with tempfile.TemporaryDirectory(prefix="hx-ask-") as at:
            return self._call(f"{system}\n\n{question}", seconds, "read-only", Path(at))

    def _begin(self, job: Job) -> Callable[[str], tuple[str, Used]]:
        return lambda said: self._call(said, job.left(), "workspace-write", self.folder, lambda c: job.watch(job.step, c))


def codex_model() -> str:
    """the model that your Codex uses, if its settings name one"""
    settings = history.read(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml").partition("\n[")[0]
    found = re.search(r'(?m)^model\s*=\s*"([^"]+)"', settings)
    return found[1] if found else ""


def freehand_price(model: str) -> dict[str, Any] | None:
    try:
        from freehand.runtime.agent import PRICING
        return PRICING.get(model)
    except ImportError:
        return None


def codex_price(model: str, used: Used) -> Used:
    price = freehand_price(model)
    return used | {"dollars": max(0, used["in"] - used["cached"]) * price["input"] + used["cached"] * price["cached_input"] + used["out"] * price["output"]} if price else priced(model, used)


def price_known(spec: Spec) -> bool:
    """Can HX count what this model costs?"""
    return spec.engine == "claude" or spec.engine in ("builtin", "codex") and freehand_price(spec.model) is not None or any(spec.model.startswith(p) for p in PRICES)


def capped(spec: Spec, money: float | None) -> Spec:
    """the same model, which stops by itself once this money is spent, where its program can do that"""
    if money is None or not price_known(spec):
        return spec
    if spec.engine == "builtin":
        return replace(spec, options=spec.options | {"max_cost_usd": round(money, 4)})
    if spec.engine == "claude":
        return replace(spec, options=spec.options | {"args": [*(spec.options.get("args") or []), "--max-budget-usd", f"{money:.2f}"]})
    return spec


def maker(spec: Spec, folder: Path, tell: Callable[[str], None], today: bool = False) -> Engine:
    """today: the program as you use it, without words of HX"""
    if spec.engine == "codex":
        return Codex(spec, folder, tell)
    return ClaudeToday(spec, folder, tell) if today else engine(spec, folder, tell)


# ----------------------------------------------------------------------------------------------------------------------------------- the requests
HEAD = """# The requests of this trial

Each model gets the text under a heading, and nothing else about the change. Please read them: a small model has written them from the
commits. Correct what is wrong, add what a colleague would have to know, and take out what gives the solution away. If you delete the text
under a heading, that change is left out. The line in <!-- --> is only for you.
"""


# -------------------------------------------------------------------------------------------------------------------------------------- the trial
class Trial:
    def __init__(self, project: Path, setup: Setup | None, *, tell: Callable[[str], None], packs: dict[str, Any] | None = None, trusted: bool = False, make: Callable[..., Engine] | None = None) -> None:
        """packs: the rules that hold for HX. trusted: the agents get the project's AGENTS.md, as they do in the project itself"""
        self.project, self.setup, self.tell, self.packs, self.trusted, self.make = Path(project).resolve(), setup, tell, packs or {}, trusted, make or maker
        self.home = self.project / ".hx" / "trial"
        self.state: dict[str, Any] = {"options": {}, "checked": {}, "written": [], "models": {}, "spent": 0.0} | read(self.home / "state.json")
        self.now = 0.0  # dollars, in this call
        self.unknown = False  # something has run whose price is not known

    def option(self, name: str, given: Any, usual: Any) -> Any:
        """What was said the last time holds until something else is said."""
        self.state["options"][name] = value = given if given is not None else self.state["options"].get(name, usual)
        return value

    def begin(self, *, changes: int | None = None, since: str | None = None, test: str | None = None, arms: list[str] | None = None, most: float = 10, minutes: float | None = None, prepare: str | None = None, examiner: str | None = None) -> None:
        """examiner: the model that says whether a change is complete, or `none`"""
        old = dict(self.state["options"])
        self.many, self.since, self.test, self.most = self.option("changes", changes, 10), self.option("since", since, ""), self.option("test", test, ""), most
        self.minutes, self.prepare = self.option("minutes", minutes, 45), self.option("prepare", prepare, "")
        arms = self.option("arms", sorted({*(old.get("arms") or []), *arms}, key=str) if arms else None, [])
        self.arms = ["small", "hx", *arms]
        self.examiner = self.examined_by(examiner)
        changed = [k for k in ("test", "prepare", "minutes") if old.get(k) not in (None, self.state["options"][k])]
        if changed and not self.has_results() and changed != ["minutes"]:
            self.state["checked"] = {}  # other tests may judge other changes
        elif changed and self.has_results():
            raise NoTrial("This trial was started with a different test command, preparation or time limit, so the results would not be comparable. Start a new one: hx trial --again ...")

    def examined_by(self, words: str | None) -> Examiner | None:
        """Who examines is settled once: another examiner in the middle would judge everything anew."""
        if self.setup is None:
            return None
        if words is None and "examiner" in self.state["options"]:
            old = self.state["options"]["examiner"]
            spec = Spec(**old) if old else None
        else:
            spec = None if words == "none" else examiner_of(words, self.setup) if words else usual_examiner(self.setup)
            self.state["options"]["examiner"] = asdict(spec) if spec else None
        return Examiner(self, spec) if spec else None

    def has_results(self) -> bool:
        """Before the first result everything can still be said differently, for example after --list."""
        return any(self.home.glob("runs/*/*/result.json"))

    def keep(self) -> None:
        if not (self.home.parent / ".gitignore").exists():
            write(self.home.parent / ".gitignore", "*\n")
        write(self.home / "state.json", self.state)

    def pay(self, dollars: float | None) -> None:
        if dollars is None:
            self.unknown = True
        self.now += dollars or 0
        self.state["spent"] += dollars or 0
        self.keep()

    # finding the changes

    def chosen(self) -> list[Change]:
        return [Change(**c["change"]) for c in self.state["checked"].values() if not c["why"]][: self.many]

    def look(self) -> list[Change]:
        """Looks for changes until there are enough. Costs nothing but the time for the tests."""
        found = history.spread(history.changes(self.project, self.since), self.many)
        if not found and not self.chosen():
            raise NoTrial(f"No commit here changes both code and tests, with {history.LINES[0]} to {history.LINES[1]} changed lines" + (f", since {self.since}" if self.since else "") + ". A trial needs such commits.")
        for c in found:
            if len(self.chosen()) >= self.many:
                break
            if c.commit in self.state["checked"]:
                continue
            why, out = history.fits(self.project, c, self.test, 900, self.prepare)
            write(self.home / "check.txt", out)
            self.state["checked"][c.commit] = {"why": why, "change": vars(c)}
            self.keep()
            self.tell(f"{c.day}  {c.commit[:8]}  {'qualifies' if not why else why}: {short(c.subject, 60)}")
            if len(self.state["checked"]) >= HOPELESS and not self.chosen():
                raise NoTrial(f"None of the first {HOPELESS} changes qualifies. Most frequent reason: {Counter(x['why'] for x in self.state['checked'].values()).most_common(1)[0][0]}. The last output of the tests is in {self.home / 'check.txt'}. "
                              "Name the command that runs them with --test, and what a fresh copy of the project needs before that with --prepare, for example --prepare \"npm ci\". Then begin again with --again.")
        return self.chosen()

    # the requests

    def requests(self) -> dict[str, str]:
        """{commit: request} for the changes that have one. New ones are written, those in the file stay as you left them."""
        have = sections(history.read(self.home / "requests.md"))
        while True:
            for c in self.chosen():
                if c.commit in self.state["written"]:
                    continue
                if self.now >= self.most:
                    raise Pause(f"${self.most:g} are spent.")
                said, unfit = self.worded(c)
                if unfit:
                    self.state["checked"][c.commit]["why"] = f"no request can be made of it: {unfit}"
                    self.tell(f"{c.commit[:8]} is excluded. {unfit}")
                    self.keep()
                    continue
                have[c.commit[:12]] = said
                self.state["written"].append(c.commit)
                self.page(have)
            before = len(self.state["checked"])
            if len(self.chosen()) >= self.many or not self.look() or len(self.state["checked"]) == before:
                break
        self.page(have)
        return self.asked()

    def page(self, have: dict[str, str]) -> None:
        self.keep()
        write(self.home / "requests.md", sheet(HEAD, [(c, have.get(c.commit[:12], "")) for c in self.chosen() if c.commit in self.state["written"]]))

    def asked(self) -> dict[str, str]:
        """the requests as they stand in the file now"""
        have = sections(history.read(self.home / "requests.md"))
        return {c.commit: have[c.commit[:12]] for c in self.chosen() if have.get(c.commit[:12])}

    def worded(self, c: Change) -> tuple[str, str]:
        """(the request, or why there can be none)"""
        assert self.setup is not None
        diff = lambda names, most: history.git(self.project, "diff", "--no-ext-diff", c.parent.split()[0], c.commit, "--", *[f":(literal){n}" for n in names])[:most] if names else ""  # noqa: E731
        question = f"# The commit message\n{c.message[:4000]}\n\n# The difference\n```diff\n{diff(c.source + c.other, 40_000)}\n```\n\n# Its tests\n```diff\n{diff(c.tests, 30_000)}\n```"
        small = self.make(self.setup.small, self.project, self.tell)
        for _ in range(3):
            reply, used = small.ask(text("past"), question.encode("utf-8", "replace").decode(), seconds=300)
            self.pay(used["dollars"])
            if reply is None:
                if small.trouble.startswith("fatal: "):
                    raise Pause(f"{small.name} did not respond: {small.trouble.removeprefix('fatal: ')}")
                continue
            try:
                got = as_json(reply)
            except ValueError:
                continue
            if got.get("unfit"):
                return "", short(got["unfit"], 200)
            if isinstance(got.get("request"), str) and got["request"].strip():
                names = [str(n).strip() for n in got.get("names") or [] if re.search(r"\w", str(n))] if isinstance(got.get("names"), list) else []
                return got["request"].strip() + ("\n\nThese have to be exactly so:\n" + "\n".join(f"- {n}" for n in names) if names else ""), ""
        raise Pause(f"{small.name} wrote no usable request for {c.commit[:8]}. {small.trouble}")

    # the arms

    def spec(self, arm: str) -> Spec:
        assert self.setup is not None
        name, _, model = arm.partition("/")
        if name == "strong":
            if not self.setup.reviewer:
                raise NoTrial("No reviewer is configured. Specify one: hx setup --reviewer claude")
            return self.setup.reviewer
        return Spec("claude", model) if name == "claude" else Spec("codex", model or codex_model()) if name == "codex" else self.setup.small

    def titles(self) -> dict[str, str]:
        """what the arms are called in the report"""
        said = lambda s: " ".join(x for x in (s.model or "its usual model", s.effort) if x)  # noqa: E731
        assert self.setup is not None
        out = {}
        for arm in self.arms:
            name, s = arm.partition("/")[0], self.spec(arm)
            out[arm] = {"small": f"The small model alone ({said(s)})", "hx": f"HX ({said(s)}, " + (f"reviewed by {said(self.setup.reviewer)})" if self.setup.reviewer else "without a reviewer)"), "strong": f"The strong model alone ({said(s)})", "claude": f"Claude Code ({said(s)})", "codex": f"Codex ({said(s)})"}[name]
        return out

    def ready(self) -> None:
        """Is everything there that the arms need? Better now than in the middle of the night."""
        titles = self.titles()
        if self.examiner and not ENGINES[self.examiner.spec.engine].there():
            raise NoTrial(f"{ENGINES[self.examiner.spec.engine].title}, which runs the examiner, is not installed. Select another one with --examiner, or omit the examination with --no-examiner.")
        for arm in self.arms:
            s = self.spec(arm)
            if s.engine == "codex" and not Codex.there() or s.engine in ENGINES and not ENGINES[s.engine].there():
                raise NoTrial(f"{Codex.title if s.engine == 'codex' else ENGINES[s.engine].title} is not installed here.")
            if self.has_results() and self.state["models"].get(arm, titles[arm]) != titles[arm]:
                raise NoTrial(f"This trial was started with a different configuration: {self.state['models'][arm]}, now {titles[arm]}. Restore it, or start a new trial: hx trial --again")
        self.state["models"] |= titles

    def at(self, c: Change, arm: str) -> Path:
        return self.home / "runs" / c.commit[:12] / arm.replace("/", "-")

    def result(self, c: Change, arm: str, request: str) -> dict[str, Any]:
        """what came out, or nothing if that is still to be done. If you have changed the request since, it is"""
        got = read(self.at(c, arm) / "result.json")
        return got if got.get("request") == request else {}

    def open(self, asked: dict[str, str] | None = None) -> int:
        """how many runs are still to be made"""
        asked = self.asked() if asked is None else asked
        return sum(not self.result(c, arm, asked.get(c.commit, "")) for c in self.chosen() for arm in self.arms if c.commit in asked or c.commit not in self.state["written"])

    def expected(self, arm: str) -> float:
        seen = [r["dollars"] for p in self.home.glob(f"runs/*/{arm.replace('/', '-')}/result.json") if (r := read(p)).get("dollars")]
        return sum(seen) / len(seen) if seen else USUAL[arm.partition("/")[0]]

    def dearest(self, arm: str) -> float:
        """A run begins only if the money is enough for one like the dearest so far."""
        return max([USUAL[arm.partition("/")[0]], *(r["dollars"] for p in self.home.glob(f"runs/*/{arm.replace('/', '-')}/result.json") if (r := read(p)).get("dollars"))])

    def plan(self) -> str:
        """what is about to happen, before anything is spent"""
        chosen, runs = self.chosen(), self.open()
        asked, written = self.asked(), self.state["written"]
        todo = {arm: sum(not self.result(c, arm, asked.get(c.commit, "")) for c in chosen if c.commit in asked or c.commit not in written) for arm in self.arms}
        about = sum(n * self.expected(arm) for arm, n in todo.items()) + WRITING * sum(c.commit not in written for c in chosen)
        dark = [self.titles()[a] for a in self.arms if not price_known(self.spec(a))]
        examined, cost = self.examination(todo)
        about += cost
        if self.examiner and not price_known(self.examiner.spec):
            dark.append(f"The examiner ({self.examiner.name})")
        return "\n".join([
            f"{proof.many(len(chosen), 'change')}, {proof.many(runs, 'run')} remaining, executed sequentially" + (f", each limited to {self.minutes:g} minutes ({runs * self.minutes / 60:.0f} hours at most):" if runs else ":"),
            *(f"  {n:3}  {self.titles()[arm]}" for arm, n in todo.items()),
            *examined,
            f"Expected cost at list prices: about ${about:.2f}, extrapolated from trials in other projects." + (" The figure for the additional arm is a rough estimate." if len(self.arms) > 2 else "") + f" No run starts if its expected cost exceeds what is left of ${self.most:g}; the last run can exceed the budget slightly. Run the command again to continue." if not dark else
            f"No list price is known for: {', '.join(dark)}. HX therefore cannot enforce the budget of ${self.most:g}.",
            "The models execute commands with your user's permissions in copies outside the project, without confirmation. The safety rules apply only to the arm that uses HX.",
        ])

    def examination(self, todo: dict[str, int]) -> tuple[list[str], float]:
        """(what the plan says about the examiner, the dollars it will need)"""
        x = self.examiner
        if not x:
            return ["No examiner: completeness is not checked, only the tests decide."], 0.0
        asked = self.asked()
        lists = len(x.due(asked)) + sum(c.commit not in self.state["written"] for c in self.chosen())
        verdicts = len(x.open(asked)) + sum(todo.values())
        cost = lists * x.expected("list") + verdicts * x.expected("verdict")
        same = " It is also the reviewer of HX, so HX is judged by the model that helped it, which favours HX. Select another one with --examiner ENGINE/MODEL:EFFORT." if self.helped() else ""
        return [f"{x.name} examines completeness: it " + (f"derives {proof.many(lists, 'list')} of requirements before the runs and " if lists else "") + f"checks {proof.many(verdicts, 'result')} without knowing which arm produced them" + (f", for about ${cost:.2f} of the estimate below." if price_known(x.spec) else ".") + same], cost

    def helped(self) -> bool:
        """Is the examiner the model that reviews for HX?"""
        return bool(self.examiner and self.setup and self.setup.reviewer and self.setup.reviewer.model == self.examiner.spec.model)

    def lists(self) -> None:
        """what a maintainer would insist on, for the changes that have no list yet"""
        if self.examiner:
            self.examiner.lists(self.asked())

    def unexamined(self) -> int:
        """how many lists and verdicts are missing"""
        return len(self.examiner.due(self.asked())) + len(self.examiner.open(self.asked())) if self.examiner else 0

    def run(self) -> None:
        """Makes the runs that are missing, change by change, so that a trial that stops early can still be compared."""
        asked = self.asked()
        self.lists()  # before the runs, also if you have changed a request since
        self.names = history.names_of(self.project)
        self.state["public"] = history.public(self.names[0])
        self.keep()
        for n, c in enumerate(self.chosen(), 1):
            for arm in self.arms if c.commit in asked else []:
                if self.result(c, arm, asked[c.commit]):
                    continue
                if self.most - self.now < self.dearest(arm):
                    raise Pause(f"${self.now:.2f} of ${self.most:g} are spent, and the next run could exceed the remaining budget.")
                self.tell(f"{n} of {len(self.chosen())}, {self.titles()[arm]}: {short(c.subject, 60)}")
                r = self.one(c, arm, asked[c.commit])
                self.tell(f"  {r['status']}, {r['minutes']:.1f} minutes" + (f", ${r['dollars']:.2f}" if r["dollars"] is not None else "") + (f". {r['why']}" if r["why"] else ""))
                self.report()
            if self.examiner and c.commit in asked:
                self.examiner.judge(c, asked[c.commit])
                self.report()

    def one(self, c: Change, arm: str, request: str) -> dict[str, Any]:
        """One run and its verdict. If it breaks down, it is made once more."""
        at, out = self.at(c, arm), {}
        for attempt in (1, 2):
            shutil.rmtree(at, ignore_errors=True)
            at.mkdir(parents=True)
            with tempfile.TemporaryDirectory(prefix="hx-trial-", ignore_cleanup_errors=True) as place:
                folder = Path(place).resolve() / (self.project.name or "project")
                history.fresh(self.project, c.parent.split()[0], folder, self.prepare)
                start = history.git(folder, "rev-parse", "HEAD").strip()
                out = self.carry_out(arm, request, folder, at / "work") | {"arm": arm, "request": request, "attempt": attempt}
                if not out["broken"]:
                    out |= self.judge(c, folder, start, at)
                    if out["status"] == "failed" and not out["files"] and not out["why"] and all(x.startswith("websearch ") for x in out["commands"]):  # it did not even try: on some machines a program's own sandbox lets nothing run
                        out |= {"broken": True, "why": "It ran no command and changed no file. Its reply is in work/reply.md"}
            write(at / "commands.txt", "\n".join(out["commands"]) + "\n")
            if not out["broken"]:
                break
            out["status"] = "broken down"
        out["outside"] = [x for x in out.pop("commands") if history.went_out(x, self.project, *self.names)]
        write(at / "result.json", out)
        return out

    def carry_out(self, arm: str, request: str, folder: Path, work: Path) -> dict[str, Any]:
        """Lets an arm work in the folder. What it leaves there counts, also if its time was up. A breakdown is something else: then the model or its service gave up."""
        assert self.setup is not None
        spec, name, commands, seen = capped(self.spec(arm), self.most - self.now), arm.partition("/")[0], [], []
        more = lambda s: replace(s, options=s.options | {"project_instructions": self.trusted}) if s.engine == "builtin" else s  # noqa: E731
        watch, began, used, why = lambda _, command: commands.append(command), time.time(), dict(NOTHING), ""
        work.mkdir(parents=True, exist_ok=True)
        with history.around(folder):
            worker = self.make(more(spec), folder, self.tell, name in ("claude", "codex"))
            reviewer = self.make(self.setup.reviewer, folder, self.tell) if name == "hx" and self.setup.reviewer else None
            try:
                if name == "hx":
                    s = Session(folder, worker, reviewer, packs=self.packs, note=self.setup.note, hours=self.minutes / 60, tell=lambda x: self.tell(f"  {x}"), watch=watch, over=lambda p, _: seen.append(p))
                    _, done = s.ask(request)
                    if any(x.get("step") == "review" and not x.get("answered") for x in done.steps):
                        why = f"The reviewer did not answer. {reviewer.trouble if reviewer else ''}".strip()
                else:
                    system = text("change").replace("{note}", f" {self.setup.note}" if self.setup.note else "")
                    job = Job("work", system, request, work, None, None, watch, lambda: self.minutes * 60 - (time.time() - began))
                    got, = together([lambda: worker.work(job)])
                    if isinstance(got, BaseException):
                        raise got
                    used = got[1]
                    write(work / "reply.md", got[0] + "\n")
            except KeyboardInterrupt:
                worker.stop()
                raise
            except Trouble as exc:
                used, why = exc.used, str(exc)
            except (OSError, ValueError, RuntimeError) as exc:
                why = f"{type(exc).__name__}: {exc}"
            finally:
                if name == "hx":
                    used = used | {"dollars": seen[-1]["dollars"] if seen else 0.0}
                    if (folder / ".hx" / "requests").is_dir():
                        shutil.copytree(folder / ".hx" / "requests", work, dirs_exist_ok=True, ignore=shutil.ignore_patterns("files.git"))
            minutes = (time.time() - began) / 60
            self.pay(used["dollars"])
            late = bool(why) and minutes >= self.minutes - 0.2
            if TOO_DEAR.search(why):
                raise Pause(f"${self.now:.2f} of ${self.most:g} are spent, which interrupted a run. It will be repeated.")
            if why and not late:
                for m in (worker, reviewer):  # is it the run, or does the service not answer at all? The second is no result, and would go on like this all night
                    if m and m.ask("Reply with the word yes.", "Are you there?", seconds=120)[0] is None:
                        raise Pause(f"{m.name} did not respond: {m.trouble.removeprefix('fatal: ')}")
        return {"broken": bool(why) and not late, "why": "The time was up." if late else short(why, 300), "minutes": round(minutes, 2), "dollars": used["dollars"], "model": worker.name, "commands": commands}

    def judge(self, c: Change, folder: Path, start: str, at: Path) -> dict[str, Any]:
        """The tests that came with the change, in the folder as the arm has left it."""
        try:
            history.git(folder, "add", "-A")
            diff = history.git(folder, "diff", "--no-ext-diff", "--cached", "--binary", start)
        except NoTrial as exc:
            diff = f"The change could not be read: {exc}\n"
        write(at / "change.diff", diff.encode("utf-8", "replace").decode())
        history.lay_out(self.project, c.commit, folder, c.tests)
        good, out = history.passes(folder, self.test, c.tests, 900)
        write(at / "tests.txt", out)
        return {"status": "passed" if good else "failed", "files": len(re.findall(r"(?m)^diff --git ", diff))}

    # the report

    def report(self) -> str:
        """writes trial.md and trial.html and returns the first of them"""
        asked = self.asked()
        x = self.examiner
        judged = lambda c, arm: {"verdict": x.verdict(c, arm, asked[c.commit])} if x else {}  # noqa: E731
        rows = [{"commit": c.commit[:12], "day": c.day, "subject": c.subject, "request": asked[c.commit], "must": x.points(c)[0] if x else [], "results": {arm: r | judged(c, arm) for arm in self.arms if (r := self.result(c, arm, asked[c.commit]))}} for c in self.chosen() if c.commit in asked]
        whys = Counter(re.sub(r":.*", "", x["why"]) for x in self.state["checked"].values())
        about = proof.About(self.project.name, time.strftime("%Y-%m-%d"), self.titles(), self.test, self.minutes, len(self.state["checked"]), {k: n for k, n in whys.items() if k}, self.state.get("public") or "", self.state["spent"], self.unknown)
        if x:
            about.examiner, about.helped, about.examined = x.name, self.helped(), None if x.state.get("unknown") else x.state["dollars"]
            about.worked = [arm for arm in self.arms if self.spec(arm).model == x.spec.model]
        page = proof.markdown(about, sorted(rows, key=lambda r: r["day"], reverse=True))
        write(self.home / "trial.md", page)
        write(self.home / "trial.html", proof.html(about, sorted(rows, key=lambda r: r["day"], reverse=True)))
        return page


def put_aside(home: Path) -> None:
    """--again: the old trial stays, in a folder of its own"""
    old = [p for p in home.glob("*") if p.name != "lock" and not p.name.startswith("earlier-")] if home.is_dir() else []
    if old:
        to = home / time.strftime("earlier-%Y%m%d-%H%M%S")
        to.mkdir()
        for p in old:
            p.rename(to / p.name)
