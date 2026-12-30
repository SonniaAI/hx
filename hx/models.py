"""The programs that run the models. HX has no connection to a model of its own.

    builtin       the engine that is installed with HX (see NOTICE). It runs your ChatGPT plan, your API keys and any compatible service
    claude        Claude Code, with your Claude plan or your key
    antigravity   Google Antigravity, with your Google account
    muse          Muse Code, with your Meta account

Each of them runs as its maker ships it, on this machine, with the sign-in that you made there. HX decides around them: what a model is
asked, which commands it may run, and whether its work is done.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import functools
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import uuid

from .guard import Guard
from .voice import ours

Used = dict[str, Any]  # tokens "in", "cached" and "out", and "dollars": what they cost at list prices, None if the price is not known
# dollars for a million tokens: input, input from the cache, output. Only for programs that do not say themselves what a run costs
PRICES = {"gemini-4-neon": (2.0, 0.1, 10.0), "gemini-helium": (1.5, 0.075, 7.5), "claude-sonnet-5-5": (2.0, 0.1, 10.0), "claude-opus-5-6": (4.0, 0.2, 20.0), "muse-ember-1.1": (0.07, 0.002, 0.35)}
HARDER = {"": "high", "none": "high", "minimal": "high", "low": "high", "medium": "high", "high": "max", "xhigh": "max"}
LONGEST_WORD = 100_000  # characters that fit into one word of a command line
NOTHING: Used = {"in": 0, "cached": 0, "out": 0, "dollars": 0.0}


class Trouble(RuntimeError):
    """A model gave no answer. used: what the attempt has cost. final: trying again does not help."""

    def __init__(self, text: str, used: Used | None = None, final: bool = False) -> None:
        super().__init__(text)
        self.used, self.final = used or dict(NOTHING), final


# What no further attempt changes: a missing sign-in, a quota that is used up, an account or a model that the provider does not serve, a text that its safety check has turned down.
CLOSED = re.compile(r"\blog ?in\b|\bsign(?:ed)?[ -]?in\b|(?:invalid|incorrect|missing|no) api key|api key (?:not|is|has|was)\b|unauthori[sz]ed|user_blocked|\b(?:http|api error:?|status(?: code)?:?) ?40[1-4]\b|^40[1-4]\b|"
                    r"\b(?:access|account|organi[sz]ation|token|key)\b[^.;]{0,40}\b(?:restricted|blocked|disabled|suspended|revoked|expired)\b|"
                    r"quota|usage limit|spend limit|(?<!rate )limit reached|hit your [^.;]{0,40}limit|credit balance|issue with the selected model|"
                    r"flagged (?:for|as)\b|usage polic|content[ _]policy|prohibited[ _]content|safety (?:classifier|system|reasons)", re.I)
CROWDED = re.compile(r"not your usage limit|temporarily (?:limiting|overloaded|unavailable)|try again in a (?:moment|minute)|per[ -]min", re.I)


def closed(why: str) -> bool:
    """Does the provider not serve this user, this model or this text? Then asking again is useless, and after a refusal it is not allowed either. A crowded moment passes."""
    return bool(CLOSED.search(why)) and not CROWDED.search(why)


class Stopped(RuntimeError):
    """You stopped the request. A model may already have reported usage."""

    def __init__(self, text: str, used: Used | None = None) -> None:
        super().__init__(text)
        self.used = used


@dataclass(frozen=True)
class Spec:
    """A model as it stands in the setup."""

    engine: str
    model: str
    effort: str = ""
    options: dict[str, Any] = field(default_factory=dict)  # builtin: provider, api_base, api_key_env, ... The others: {"args": [more words for the command line]}

    def __post_init__(self) -> None:
        if self.engine == "freehand":  # its name in the setup of earlier versions
            object.__setattr__(self, "engine", "builtin")

    def __str__(self) -> str:
        return f"{self.model}{f' ({self.effort})' if self.effort else ''}{', ' if self.engine == 'builtin' else ' in '}{ENGINES[self.engine].title}"


@dataclass
class Job:
    """One piece of work with tools."""

    step: str
    system: str
    question: str
    home: Path  # what the run leaves behind
    on_reply: Callable[[str], str | None] | None = None  # says how to go on, or nothing if the work is done
    guard: Guard | None = None
    watch: Callable[[str, str], None] = lambda *_: None  # hears of every command
    left: Callable[[], float] = lambda: 3600.0  # seconds
    ended: Callable[[str, str, bool], None] = lambda *_: None  # hears how a command ended, from a program that tells: the command, what came out, was it an error
    asks: Callable[..., bool] | None = None  # puts the question of a rule to the user, for a program whose commands are looked at in a process of their own
    session: str = ""  # a conversation of the program that this goes on from; afterwards the one that it was
    ran: Callable[[str, str, bool | None, float | None], None] = lambda *_: None  # hears of every tool call once it is over: tool, arguments, did it succeed (None: not known), seconds
    pause: Callable[[bool], str] = lambda _: ""  # from an engine that waits for it: right before a command (True) and right after it (False). What it returns before a command, the model reads with the result
    charge: Callable[[Used], None] | None = None  # for each reply, before a verifier or a reviewer can interrupt the job


def arguments(given: Any) -> str:
    """the arguments of a tool call that say what it does. Texts that go into a file are left out: the diff has them"""
    if not isinstance(given, dict):
        return ""
    return str(given.get("command") or next((given[k] for k in ("file_path", "path", "url", "query", "pattern", "cmd") if given.get(k)), ""))


@contextmanager
def answered(job: Job) -> Iterator[None]:
    """While a program runs, the questions that rules have in its hooks are put to the user."""
    from .hook import answer_questions

    over = threading.Event()
    listener = threading.Thread(target=answer_questions, args=(job.guard.home, job.asks, over.is_set), daemon=True) if job.guard and job.asks else None
    if listener:
        listener.start()
    try:
        yield
    finally:
        over.set()
        if listener:
            listener.join(2)


def known(usage: Used) -> float:
    """The part that can be priced, not necessarily the full cost."""
    return usage.get("known_dollars") or usage.get("dollars") or 0.0


def reported(usage: Used) -> Used:
    """A reply with no reported tokens or cost isn't evidence that it was free."""
    if not any(usage.get(k) for k in ("in", "out", "dollars")):
        return usage | {"dollars": None}
    return usage


def add(a: Used, b: Used) -> Used:
    total = {k: None if a.get(k) is None or b.get(k) is None else a[k] + b[k] for k in NOTHING}
    if total["dollars"] is None and (part := known(a) + known(b)):
        total["known_dollars"] = part
    return total


def priced(model: str, used: Used) -> Used:
    price = next((p for name, p in PRICES.items() if model.startswith(name)), None)
    return used | {"dollars": None if price is None else (max(0, used["in"] - used["cached"]) * price[0] + used["cached"] * price[1] + used["out"] * price[2]) / 1e6}


class Engine:
    title = program = install = ""

    def __init__(self, spec: Spec, folder: Path, tell: Callable[[str], None] | None = None) -> None:
        self.spec, self.folder, self.tell, self.trouble, self.effort = spec, Path(folder).resolve(), tell or (lambda _: None), "", spec.effort
        self.name = spec.model
        self.running: set[Any] = set()
        self.lock = threading.Lock()

    @classmethod
    def there(cls) -> bool:
        return shutil.which(cls.program) is not None

    def harder(self) -> None:
        """From here on the model thinks harder."""
        self.effort = HARDER.get(self.effort, self.effort)

    def stop(self) -> None:
        for x in list(self.running):
            self._end(x)

    def _end(self, process: subprocess.Popen) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass

    def ask(self, system: str, question: str, effort: str | None = None, seconds: int = 1500) -> tuple[str | None, Used]:
        """One question without tools: (the answer or None, what it cost). Why there is none stands in `trouble`."""
        try:
            answer, used = self._answer(system, question, effort or self.spec.effort, seconds)
            return answer, reported(used)
        except Trouble as exc:
            self.trouble = ("fatal: " if exc.final else "") + str(exc)
            return None, exc.used

    def work(self, job: Job) -> tuple[str, Used]:
        """Works until a reply is the end: (the last reply, what it cost)"""
        used, reply = dict(NOTHING), ""
        job.home.mkdir(parents=True, exist_ok=True)
        if job.guard:
            job.guard.begin()
        say: Callable[[str], tuple[str, Used]] = self._begin(job)
        text = job.question
        for _ in range(80):
            try:
                reply, more = say(text)
            except (Trouble, Stopped) as exc:
                if job.charge and exc.used is not None:
                    job.charge(exc.used)
                exc.used = add(used, exc.used or NOTHING)
                raise
            more = reported(more)
            if job.charge:
                job.charge(more)
            used = add(used, more)
            told = job.guard.whole_run() if job.guard and not self.sees_commands else ""
            text = (job.on_reply(reply) if job.on_reply else None) or ""
            text = "\n\n".join(x for x in (told, text) if x) or (job.guard.ending() if job.guard else "")
            if not text:
                break
        return reply, used

    sees_commands = True

    def _answer(self, system: str, question: str, effort: str, seconds: int) -> tuple[str, Used]:
        raise NotImplementedError

    def _begin(self, job: Job) -> Callable[[str], tuple[str, Used]]:
        """starts a conversation: say(text) -> (reply, what it cost)"""
        raise NotImplementedError


# ------------------------------------------------------------------------------------------------------------------------------------------- FreeHand
def _your_path(shell: str, command: str, env: dict[str, str], login: bool = True) -> list[str]:
    """The engine starts a login shell, and /etc/profile of Debian and macOS sets PATH anew there: `python` would not be the one of the activated virtual environment."""
    from freehand.runtime import osutil

    argv: list[str] = osutil.of_freehand(shell, command, env, login)
    if not login or osutil.WINDOWS or not env.get("PATH"):
        return argv
    env["HX_PATH"] = env["PATH"]
    return [shell, "-lc", 'PATH=$HX_PATH:$PATH; unset HX_PATH; __hx=$1; shift; eval "$__hx"', "bash", command]


@functools.lru_cache(maxsize=1)
def _worker() -> Any:
    from freehand.runtime import osutil
    from freehand.runtime.agent import Agent, tool_specs

    if not hasattr(osutil, "of_freehand"):
        osutil.of_freehand = osutil.bash_argv
        osutil.bash_argv = _your_path

    class Worker(Agent):
        """FreeHand's agent. HX stands before and behind its one tool."""

        job: Job | None = None
        code: int | None = None

        @property
        def tools(self) -> list[dict[str, Any]]:
            return tool_specs(self.user, interactive=False) if self.job else []

        def tool_bash(self, args: dict[str, Any], k: int) -> str:
            job, command = self.job, str(args.get("command") or "")
            assert job is not None
            why = note = other = ""
            if job.guard:  # another command may have to run in its place; the rules then judge that one
                command, other, why = job.guard.changed(command, here=True)
                args = args | {"command": command}
            job.watch(job.step, command)
            if job.guard and not why:
                why, note = job.guard.before(command)
            note = "\n".join(x for x in (other, note) if x)
            if why:
                job.ran("bash", command, False, 0.0)
                return f"[the command was not run] {why}"
            left = job.left()
            try:
                args = args | {"timeout_s": int(max(20, min(float(args.get("timeout_s") or 300), 3600, left)))}
            except (TypeError, ValueError):
                pass  # FreeHand explains what is wrong with it
            note = "\n".join(x for x in (note, job.pause(True)) if x)
            self.code, began = None, time.time()
            try:
                result = super().tool_bash(args, k)
            finally:
                elapsed = round(time.time() - began, 1)
                try:
                    # Check interrupted tools too. Take the next user-edit baseline *after* a rollback.
                    if job.guard:
                        told = job.guard.after(command, self.code if self.code is not None else 1)
                        note = "\n".join(x for x in (note, told) if x)
                finally:
                    job.pause(False)
                    job.ran("bash", command, None if self.code is None else self.code == 0, elapsed)
            notes = [f"[{x}]" for x in (note, "The time is nearly up. Finish now." if left < 300 else "") if x]
            body, _, end = result.rpartition("\n")
            # the interface reads the last line as the exit status, so that has to stay the last one
            return "\n".join(x for x in (body, *notes, end) if x) if notes and end.startswith(("[exit ", "[killed ")) else "\n".join((result, *notes))

    return Worker


class FreeHand(Engine):
    title, program = "built in", "builtin"
    refusal = ""  # why the last call to the provider failed, if none has succeeded since

    @classmethod
    def there(cls) -> bool:
        try:
            import freehand.runtime.agent  # noqa: F401
            return True
        except ImportError:
            return False

    def _agent(self, at: Path, system: str, effort: str, job: Job | None) -> Any:
        from freehand import session

        try:
            (at / "prompt.md").write_text(system, encoding="utf-8")
            agent = _worker()(at)
            agent.job, agent.log_to_stderr = job, False
            agent.post_bash_hook = lambda _command, code, _seconds: setattr(agent, "code", code)
            agent.observer = self._heard
            agent.start()
        except Exception as exc:  # noqa: BLE001
            raise Trouble(f"The built-in engine could not start: {ours(str(exc))}", final=True) from None
        if problem := session.credentials_problem(agent.cfg):
            raise Trouble(ours(" ".join(problem.split())), final=True)
        if effort:
            self._think(agent, effort)
        return agent

    def _think(self, agent: Any, effort: str) -> None:
        from freehand import session

        session.apply_run_overrides(agent.cfg, {"reasoning_effort": effort})
        if self.spec.options.get("provider") == "openai-chat":  # FreeHand names the field only for services that it knows
            agent.cfg["request_extra"] = (agent.cfg.get("request_extra") or {}) | {"reasoning_effort": effort}

    def _config(self, effort: str) -> dict[str, Any]:
        more = {k: v for k, v in self.spec.options.items() if k != "args"}
        if effort and more.get("provider") == "openai-chat":
            more["request_extra"] = {"reasoning_effort": effort} | (more.get("request_extra") or {})
        return {
            "model": self.spec.model, **({"reasoning_effort": effort} if effort else {}), "status_line": False, "progress_updates": False, "bash_timeout_s": 300, "tool_output_max_chars": 16_000,
            "compaction": {"enabled": True, "threshold_tokens": 150_000}, "shell_environment_policy": {"exclude": ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "HX_KEY", *([more["api_key_env"]] if more.get("api_key_env") else [])]}, **more,
        }

    def _heard(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "retry":
            self.refusal = ours(str(data.get("reason")))
            if float(data.get("wait_s") or 0) >= 5:
                self.tell(f"{self.name}: {self.refusal}. Trying again in {float(data['wait_s']):.0f} s.")
        elif kind in ("stream", "assistant", "tool_start"):
            self.refusal = ""

    def _spent(self, agent: Any, before: dict[str, Any]) -> Used:
        m = agent.meta
        used = {name: int(m.get(key) or 0) - int(before.get(key) or 0) for name, key in (("in", "input_tokens"), ("cached", "cached_tokens"), ("out", "output_tokens"))}
        if m.get("cost_known", True) and (m.get("cost_usd") or not used["out"]):
            return used | {"dollars": float(m.get("cost_usd") or 0) - float(before.get("cost_usd") or 0)}
        return priced(self.spec.model, used)

    def _submit(self, agent: Any, text: str, seconds: float) -> tuple[str, Used]:
        from freehand.runtime.agent import Cancelled

        before, late = dict(agent.meta), threading.Event()

        def end() -> None:
            late.set()
            agent.cancel()

        timer = threading.Timer(max(5.0, seconds), end)
        timer.daemon = True
        with self.lock:
            self.running.add(agent)
        timer.start()
        try:
            status, reply = agent.submit(text, interactive=False)
        except Cancelled:
            used = reported(self._spent(agent, before))
            if late.is_set():
                raise Trouble(f"{self.name} was stopped at the time limit" + (f". It did not get through at the end: {self.refusal}" if self.refusal else ""), used, final=True) from None
            raise Stopped("stopped by you", used) from None
        finally:
            timer.cancel()
            with self.lock:
                self.running.discard(agent)
        used = self._spent(agent, before)
        if status not in ("replied", "done"):
            raise Trouble(ours(" ".join(str(reply).split())) or status, used, final=status in ("stopped_usage_limit", "stopped_refusal") or "nothing is listening at" in str(reply) or closed(str(reply)))
        return str(reply or ""), used

    def _answer(self, system: str, question: str, effort: str, seconds: int) -> tuple[str, Used]:
        import tempfile

        from freehand import session

        with tempfile.TemporaryDirectory(prefix="hx-ask-") as folder:  # nothing of it stays in the list of your conversations
            at = Path(folder) / "session"
            at.mkdir()
            (at / "config.json").write_text(json.dumps(session.new_config(Path(folder), interactive=False, overrides=self._config(effort))), encoding="utf-8")
            return self._submit(self._agent(at, system, effort, None), question, seconds)

    def _begin(self, job: Job) -> Callable[[str], tuple[str, Used]]:
        from freehand import session

        at = session.create(self.folder, interactive=False, overrides=self._config(self.effort))
        agent = self._agent(at, job.system, "", job)
        (job.home / "session.txt").write_text(f"{at.name}\nRequests and responses of this session: hx engine trace {at.name}\n", encoding="utf-8")
        asked = [self.effort]
        first = [session.context_block(self.folder, project=agent.cfg.get("project_instructions") is True)]

        def say(text: str) -> tuple[str, Used]:
            if not first and self.effort and self.effort != asked[-1]:
                self._think(agent, self.effort)
                asked.append(self.effort)
            got = self._submit(agent, (first.pop() if first else "") + text, job.left())
            if not agent.meta.get("hx_title"):
                agent.meta["hx_title"] = True
                try:
                    session.set_title(at, f"HX {job.step}: {' '.join(job.question.split())[:60]}")
                except OSError:
                    pass
            return got

        return say

    def _end(self, agent: Any) -> None:
        agent.cancel()


# ------------------------------------------------------------------------------------------------------------------------------ programs of the vendors
@contextmanager
def retain_usage(receipt: Callable[[], Used]) -> Iterator[None]:
    """An external program may have printed usage before it was stopped."""
    try:
        yield
    except (Stopped, Trouble) as exc:
        if isinstance(exc, Stopped) or exc.used.get("dollars") is None:
            exc.used = reported(receipt())
        raise


class Program(Engine):
    def _run(self, argv: list[str], given: str, seconds: float, hear: Callable[[dict[str, Any]], None], env: dict[str, str] | None = None, folder: Path | None = None) -> str:
        """Runs the program and hears every line of JSON that it prints. Returns the end of its error output."""
        found = shutil.which(argv[0])
        if not found:
            raise Trouble(f"{self.title} is not installed here. {self.install}", final=True)
        import tempfile

        with tempfile.TemporaryFile() as errors, tempfile.TemporaryFile() as stdin:
            stdin.write(given.encode("utf-8", "replace"))
            stdin.seek(0)
            p = subprocess.Popen([found, *argv[1:]], cwd=folder or self.folder, env=os.environ | (env or {}), stdin=stdin, stdout=subprocess.PIPE, stderr=errors, start_new_session=True)
            late = threading.Event()

            def end() -> None:
                late.set()
                self._end(p)

            timer = threading.Timer(max(5.0, seconds), end)
            timer.daemon = True
            with self.lock:
                self.running.add(p)
            timer.start()
            try:
                assert p.stdout is not None
                for line in p.stdout:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict):
                        hear(event)
                p.wait()
            finally:
                timer.cancel()
                with self.lock:
                    stopped = p not in self.running
                    self.running.discard(p)
                self._end(p)
            if late.is_set():
                raise Trouble(f"{self.name} was stopped at the time limit", NOTHING | {"dollars": None}, final=True)
            if stopped:
                raise Stopped("stopped by you")
            size = errors.seek(0, os.SEEK_END)
            errors.seek(max(0, size - 4000))
            return errors.read().decode("utf-8", "replace").strip()

    def stop(self) -> None:
        with self.lock:
            processes = list(self.running)
            self.running.clear()  # so the thread that waits knows why it ended
        for p in processes:
            self._end(p)

    def _args(self) -> list[str]:
        return [str(x) for x in self.spec.options.get("args") or []]

    def _word(self, text: str, home: Path) -> str:
        """a text for the command line. One that is too long goes into a file"""
        if len(text.encode("utf-8", "replace")) <= LONGEST_WORD:
            return text
        path = home / f"task-{uuid.uuid4().hex[:6]}.md"
        path.write_text(text, encoding="utf-8", errors="replace")
        return f"Your instructions and the task stand in the file {path}. Read the whole file first, then do what it says."


class Claude(Program):
    title, program, install = "Claude Code", "claude", "Install it from claude.com/claude-code and sign in."
    tells_ends = True

    def _call(self, argv: list[str], text: str, seconds: float, watch: Callable[[str], None] = lambda _: None, env: dict[str, str] | None = None, folder: Path | None = None, ended: Callable[[str, str, bool], None] = lambda *_: None,
              ran: Callable[[str, str, bool | None, float | None], None] = lambda *_: None) -> tuple[str, Used, str]:
        last: dict[str, Any] = {}
        under_way: dict[str, str] = {}
        calls: dict[str, tuple[str, str, float]] = {}

        def hear(e: dict[str, Any]) -> None:
            if e.get("type") == "user":
                said = (e.get("message") or {}).get("content")
                for block in said if isinstance(said, list) else []:
                    if isinstance(block, dict) and block.get("tool_use_id") in under_way:
                        out = block.get("content")
                        out = "\n".join(str(x.get("text") or "") for x in out if isinstance(x, dict)) if isinstance(out, list) else str(out or "")
                        tool, given, began = calls.pop(block["tool_use_id"])
                        ran(tool, given, not block.get("is_error"), round(time.time() - began, 1))
                        ended(under_way.pop(block["tool_use_id"]), out, bool(block.get("is_error")))
            elif e.get("type") == "assistant":
                for block in (e.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        given = block.get("input") or {}
                        what = str(given.get("command") or f"{str(block.get('name')).lower()} {given.get('file_path') or given.get('url') or given.get('query') or given.get('pattern') or ''}")
                        under_way[str(block.get("id"))] = what
                        calls[str(block.get("id"))] = str(block.get("name")).lower(), arguments(given), time.time()
                        watch(what)
            elif e.get("type") == "result":
                last.update(e)

        def receipt() -> Used:
            u = last.get("usage") or {}
            cached = int(u.get("cache_read_input_tokens") or 0)
            return {"in": int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) + cached, "cached": cached, "out": int(u.get("output_tokens") or 0), "dollars": last.get("total_cost_usd")}

        with retain_usage(receipt):
            try:
                errors = self._run(["claude", "-p", *(["--model", self.spec.model] if self.spec.model else []), "--output-format", "stream-json", "--verbose", *argv, *self._args()], text, seconds, hear, env, folder)
            finally:
                for tool, given, began in calls.values():
                    ran(tool, given, None, round(time.time() - began, 1))
        used = receipt()
        if not self.spec.model and isinstance(last.get("modelUsage"), dict) and last["modelUsage"]:  # the one that your own settings name
            self.name = max(last["modelUsage"], key=lambda m: (last["modelUsage"][m] or {}).get("costUSD") or 0)
        if not last:
            raise Trouble(f"Claude Code returned no answer. {' '.join(errors.split())[-300:]}")
        if last.get("is_error") or last.get("subtype") != "success":
            why = " ".join(str(last.get("result") or last.get("subtype") or "").split())[:400]
            why = why.replace("Run --model to pick a different model.", "Choose another one with `hx setup`, or with /model or /reviewer in a conversation.")
            raise Trouble(f"Claude Code: {why}", used, final=closed(why))
        return str(last.get("result") or ""), used, str(last.get("session_id") or "")

    def _answer(self, system: str, question: str, effort: str, seconds: int) -> tuple[str, Used]:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="hx-ask-") as folder:  # an empty folder: the question holds all that is needed
            return self._call(["--system-prompt", system, "--tools", "", "--no-session-persistence", *(["--effort", effort] if effort else [])], question, seconds, folder=Path(folder))[:2]

    def _begin(self, job: Job) -> Callable[[str], tuple[str, Used]]:
        tools = "Bash,Read,Edit,Write,Glob,Grep"
        line = [sys.executable, "-I", "-m", "hx", "hook", "claude"]
        import shlex

        hook = [{"matcher": "Bash|Edit|Write|NotebookEdit", "hooks": [{"type": "command", "command": shlex.join(line), "timeout": 960 if job.asks else 60}]}]  # a user may take his time
        settings = json.dumps({"hooks": {"PreToolUse": hook, "PostToolUse": hook}})
        env = {"HX_REQUEST": str(job.guard.home), "HX_REQUEST_KIND": job.guard.kind, "HX_FOLDER": str(self.folder)} if job.guard else {}
        if job.guard and job.asks:
            env["HX_ASKS"] = "1"
        session = [job.session]

        def say(text: str) -> tuple[str, Used]:
            argv = ["--append-system-prompt", job.system, "--tools", tools, "--allowedTools", tools, *(["--effort", self.effort] if self.effort else []), *(["--settings", settings] if job.guard else []), *(["--resume", session[0]] if session[0] else [])]
            with answered(job):
                reply, used, session[0] = self._call(argv, text, job.left(), lambda c: job.watch(job.step, c), env, ended=job.ended, ran=job.ran)
            job.session = session[0]
            (job.home / "session.txt").write_text(f"{session[0]}\nTo inspect or continue it in Claude Code: claude --resume {session[0]}\n", encoding="utf-8")
            return reply, used

        return say


class Antigravity(Program):
    title, program, install, sees_commands = "Antigravity", "agy", "Install it from antigravity.google and sign in with: agy login", False

    def _call(self, text: str, effort: str, seconds: float, conversation: str, home: Path, folder: Path | None = None) -> tuple[str, Used, str]:
        last: dict[str, Any] = {}

        def receipt() -> Used:
            u = last.get("usage") or {}
            return priced(self.spec.model, {"in": int(u.get("input_tokens") or 0), "cached": int(u.get("cache_read_tokens") or 0), "out": int(u.get("output_tokens") or 0) + int(u.get("thinking_tokens") or 0)})

        with retain_usage(receipt):
            errors = self._run(["agy", "-p", self._word(text, home), "--output-format", "json", "--model", self.spec.model, *(["--effort", effort] if effort else []), *(["--conversation", conversation] if conversation else []), "--dangerously-skip-permissions", *self._args()],
                               "", seconds, last.update, folder=folder)
        used = receipt()
        if last.get("error") or not last.get("response"):
            why = " ".join(str(last.get("error") or errors or "no answer").split())[:400]
            raise Trouble(f"Antigravity: {why}", used, final=closed(why))
        return str(last["response"]), used, str(last.get("conversation_id") or "")

    def _answer(self, system: str, question: str, effort: str, seconds: int) -> tuple[str, Used]:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="hx-ask-") as folder:
            return self._call(f"{system}\n\nEverything you need stands below. Answer from it, without tools.\n\n{question}", effort, seconds, "", Path(folder), Path(folder))[:2]

    def _begin(self, job: Job) -> Callable[[str], tuple[str, Used]]:
        conversation = [job.session]

        def say(text: str) -> tuple[str, Used]:
            reply, used, conversation[0] = self._call(text if conversation[0] else f"{job.system}\n\n# The request\n\n{text}", self.effort, job.left(), conversation[0], job.home)
            job.session = conversation[0]
            (job.home / "session.txt").write_text(f"{conversation[0]}\nTo inspect or continue it in Antigravity: agy --conversation {conversation[0]}\n", encoding="utf-8")
            return reply, used

        return say


class Muse(Program):
    title, program, install, sees_commands = "Muse Code", "muse", "Install Muse Code and sign in with: muse login", False

    def _call(self, text: str, effort: str, seconds: float, session: str, home: Path, folder: Path, watch: Callable[[str], None] = lambda _: None, more: list[str] | None = None,
              ran: Callable[[str, str, bool | None, float | None], None] = lambda *_: None) -> tuple[str, Used]:
        end: dict[str, Any] = {}
        spent = dict(NOTHING)

        def hear(e: dict[str, Any]) -> None:
            kind, x = e.get("payload_type"), e.get("payload") or {}
            if kind == "run.terminal.completed" or str(kind).startswith("run.terminal"):
                end.update(x)
            elif kind == "run.usage":
                for m in x.get("models") or []:
                    for name, key in (("in", "input_tokens"), ("cached", "cached_tokens"), ("out", "output_tokens")):
                        spent[name] += int(m.get(key) or 0)
            elif kind == "tool.call" or kind == "tool.requested":
                given = x.get("arguments") or x.get("input") or {}
                watch(json.dumps(given, ensure_ascii=False)[:300])
                ran(str(x.get("name") or x.get("tool") or "tool"), arguments(given), None, None)

        path = home / f"task-{uuid.uuid4().hex[:6]}.md"
        path.write_text(text, encoding="utf-8", errors="replace")

        def receipt() -> Used:
            return priced(self.spec.model, spent)

        with retain_usage(receipt):
            errors = self._run(["muse", "exec", "--json", "--model", self.spec.model, *(["--reasoning-effort", effort] if effort else []), "--workspace", str(folder), "--trust-workspace", "--approval-mode", "never", *(["--session-id", session] if session else ["--no-session-log"]), "--prompt-file", str(path), *(more or []), *self._args()],
                               "", seconds, hear, folder=folder)
        used = receipt()
        if end.get("terminal") != "completed" or not end.get("text"):
            why = " ".join(str(end.get("reason") or end.get("text") or errors or "no answer").split())[-400:]
            raise Trouble(f"Muse Code: {why}", used, final=closed(why))
        return str(end["text"]), used

    def _answer(self, system: str, question: str, effort: str, seconds: int) -> tuple[str, Used]:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="hx-ask-") as folder:
            at = Path(folder)
            (at / "empty").mkdir()
            return self._call(f"{system}\n\nEverything you need stands below. Answer from it, without tools.\n\n{question}", effort, seconds, "", at, at / "empty", more=["--disable-web-tools", "--disable-reminders"])

    def _begin(self, job: Job) -> Callable[[str], tuple[str, Used]]:
        session, begun = job.session or str(uuid.uuid4()), [1] if job.session else []

        def say(text: str) -> tuple[str, Used]:
            got = self._call(text if begun else f"{job.system}\n\n# The request\n\n{text}", self.effort, job.left(), session, job.home, self.folder, lambda c: job.watch(job.step, c), ran=job.ran)
            begun.append(1)
            job.session = session
            (job.home / "session.txt").write_text(f"{session}\nTo inspect or continue it in Muse Code: muse resume {session}\n", encoding="utf-8")
            return got

        return say


ENGINES: dict[str, type[Engine]] = {"builtin": FreeHand, "claude": Claude, "antigravity": Antigravity, "muse": Muse}


def engine(spec: Spec, folder: Path, tell: Callable[[str], None] | None = None) -> Engine:
    return ENGINES[spec.engine](spec, folder, tell)
