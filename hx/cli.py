"""HX is a coding agent for the terminal. A small model does the work; compiled
rules decide which steps run and which commands are allowed.

    hx                  open a conversation in this folder
    hx "REQUEST"        the same, starting with this request
    hx -p "REQUEST"     one request without the interface; prints the answer
    hx -c               continue the last conversation in this folder

    hx login            connect your account, or sign in to a model provider
    hx rules            print the rules that are in force; add or edit your own
    hx privacy          what HX shares, the last trace, opting out, deletion
    hx trial            compare HX with your current agent on past commits
    hx gateway          enforce the rules in front of MCP servers

    hx help all         every command and option

Inside a conversation, /help lists the commands.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
import contextlib
import os
from pathlib import Path
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from typing import Any

from . import __version__, account, editor, engine_cli, gateway_cli, hook, place, session, traces, wishes
from .models import ENGINES, Spec, Stopped, Trouble, engine
from .rules import coding, painted, questions, safety_question
from .setup import KINDS, MINIMUM, OFFERS, RECOMMENDED, Setup, SetupError, as_reviewer, assignment, bash, examiner_of, kind_of, options, ready, spec_of
from .voice import ours

COMMANDS = ("setup", "models", "rules", "hooks", "check", "trial", "learn", "login", "logout", "account", "privacy", "hook", "help")


ALL = """
Conversations and single requests:
    hx --resume [ID]      continue another conversation of this folder
    hx -p --more "..."    continue from the last request
    hx -p --resume        resume a request that was interrupted
    hx --undo             revert the files of the last change; --force also reverts
                          files edited since
    hx --list             requests made in this folder
    hx --good, --bad WHY  rate the last result; later requests are told WHY
    hx request --help     further options: --kind, --full, --show, --alone, --hours,
                          --note, --file
    Exit status of hx -p: 0 completed, 1 missing proof, review or follow-up
    on a finding, 2 not completed, 130 interrupted

Rules:
    hx rules [PACK]       print the rules; also: mine, add WISH, edit, push FILE,
                          from FILE, sync
    hx rules check FILE   parse and check a rule file; exit status 1 on errors
    hx check [--base REF] check the files changed on this branch (CI)
    hx learn              propose rules from changes that were reverted or edited
    hx hooks on|off|status
                          enforce your rules in Claude Code, Codex and
                          Antigravity as well

Configuration:
    hx setup              choose the working model and the reviewer
    hx models [KIND MODEL]
                          show which model does what, or give questions, changes,
                          operations or jobs a model of their own
    hx privacy last|on|off [--project]|delete
    hx account, logout    show the connected account, disconnect
    hx engine ...         MCP servers, skills, sessions and diagnostics of the
                          built-in engine
"""
FOR_SCRIPTS = ("more", "undo", "force", "list", "good", "kind", "full", "show", "alone", "hours", "note", "file")  # a request with one of these prints its answer


class Wrong(ValueError):
    """What was asked for cannot be done."""


class Busy(Wrong):
    """Another HX works in this folder, so nothing of this request has begun."""


def tell(text: str = "") -> None:
    """Says what is going on. It goes to the error output, so that the answer alone can be written to a file."""
    print(text, file=sys.stderr, flush=True)


class Pulse:
    """Whoever waits for `hx -p`, a person or the log of a CI job, sees at least one line a minute: how long it has taken and which command came last."""

    def __init__(self, every: float = 60.0) -> None:
        self.every, self.began, self.command, self.since, self.over = every, time.monotonic(), "", 0.0, threading.Event()
        self.last = self.began

    def tell(self, line: str) -> None:
        self.last = time.monotonic()
        tell(line)

    def watch(self, step: str, command: str) -> None:
        self.command, self.since = command, time.monotonic()

    def __enter__(self) -> Pulse:
        threading.Thread(target=self._beat, daemon=True).start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.over.set()

    def _beat(self) -> None:
        while not self.over.wait(max(0.05, self.every - (time.monotonic() - self.last))):
            now = time.monotonic()
            if now - self.last >= self.every:
                self.tell(f"    {session.duration((now - self.began) / 60, True)} so far" + (f", last command {session.duration((now - self.since) / 60, True)} ago: $ {session.short(self.command, 90)}" if self.command else ""))


def someone_there() -> bool:
    return sys.stdin.isatty() and sys.stderr.isatty()


_asking = threading.Lock()


def question(what: str, say: str) -> bool:
    """a rule asks you"""
    with _asking:
        tell(f"\n  A rule asks you: {say}\n    {' '.join(what.split())[:300]}")
        try:
            sys.stderr.write("  Allow it? [y/N] ")
            sys.stderr.flush()
            return sys.stdin.readline().strip().lower() in ("y", "yes", "j", "ja", "o", "oui", "s", "si", "sí")
        except (OSError, ValueError):
            return False


MOST_INPUT, INPUT_WITHIN = 200_000, 10.0  # bytes, seconds


def piped() -> str:
    """what another program or a file hands over on standard input: git diff | hx -p "review this\""""
    try:
        f = sys.stdin.fileno()
        kind = os.fstat(f).st_mode
    except (OSError, ValueError, AttributeError):
        return ""
    if not (stat.S_ISFIFO(kind) or stat.S_ISREG(kind) or stat.S_ISSOCK(kind)):
        return ""
    # a program that starts HX may leave a pipe open and never write to it
    if not stat.S_ISREG(kind) and os.name != "nt" and not select.select([f], [], [], INPUT_WITHIN)[0]:
        tell(f"Nothing arrived on standard input within {INPUT_WITHIN:.0f} seconds. Continuing without it. If a slow command writes to it, save its output to a file and name the file in the request; if no input is intended, add < /dev/null.")
        return ""
    given = sys.stdin.buffer.read(MOST_INPUT + 1)
    if len(given) > MOST_INPUT:
        raise Wrong(f"Standard input has more than {MOST_INPUT:,} bytes. Save it to a file in the project and name the file in the request.")
    if b"\0" in given:
        raise Wrong("Standard input is not text. Save it to a file in the project and name the file in the request.")
    return given.decode("utf-8", "replace").strip()


@contextlib.contextmanager
def terminated(leave: bool = False) -> Iterator[list[int]]:
    """SIGTERM and SIGHUP end a request as Ctrl-C does: otherwise its commands would go on without HX. Yields the signal that came. The interface goes on after Ctrl-C, so there they raise SystemExit (leave)."""
    came: list[int] = []

    def end(number: int, _: Any) -> None:
        came.append(number)
        raise SystemExit(128 + number) if leave else KeyboardInterrupt

    names = [getattr(signal, n) for n in ("SIGTERM", "SIGHUP") if hasattr(signal, n)] if threading.current_thread() is threading.main_thread() else []
    mine = [n for n in names if signal.getsignal(n) is signal.SIG_DFL]  # nohup ignores SIGHUP, and that stays so
    for n in mine:
        signal.signal(n, end)
    try:
        yield came
    finally:
        for n in mine:
            signal.signal(n, signal.SIG_DFL)


def folder_of(a: argparse.Namespace) -> Path:
    path = Path(a.folder)
    if not path.is_dir():
        raise Wrong(f"No such folder: {path}")
    return path.resolve()


@contextlib.contextmanager
def only_one(home: Path) -> Iterator[None]:
    """One hx at a time works in a folder."""
    home.mkdir(parents=True, exist_ok=True)
    with open(home / "lock", "w") as f:
        try:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy("Another HX process is working in this folder. Wait until it has finished.") from None
        except (ImportError, OSError):
            pass
        yield


def missing() -> str:
    """which of the two programs that HX cannot do without is not there, and how it gets there"""
    lacks = [x for x in ("bash", "git") if not shutil.which(x)] or ["bash", "git"]
    how = "brew install" if sys.platform == "darwin" else next((how for tool, how in (("apt-get", "apt-get install"), ("apk", "apk add"), ("dnf", "dnf install"), ("pacman", "pacman -S")) if shutil.which(tool)), "")
    return f"HX needs {' and '.join(lacks)}, and this machine does not have {'them' if len(lacks) > 1 else 'it'}." + (f" To install: {how} {' '.join(lacks)}" if how else "")


# ----------------------------------------------------------------------------------------------------------------------------------------- setup
def spec_from(a: argparse.Namespace, part: str, old: Spec | None) -> Spec | None:
    words = getattr(a, part)
    more = {k: v for k, v in (("provider", getattr(a, f"{part}_provider")), ("api_base", getattr(a, f"{part}_base")), ("api_key_env", getattr(a, f"{part}_key_env"))) if v}
    if words == "none":
        return None
    spec = spec_of(words, part) if words else old
    if spec and more:
        spec = Spec("builtin", spec.model, spec.effort, more)
    if spec and part == "reviewer" and (words or more) and (note := as_reviewer(spec)):
        tell(note)
    return spec


def choose(part: str, may_skip: bool) -> Spec | None:
    there = options(part)
    print({"small": "\nWhich model executes requests? A small one is sufficient.", "reviewer": "\nWhich model reviews each change or job once? A strong model finds more defects.\n"
           f"It also answers questions that need only knowledge. The minimum is {MINIMUM}. We recommend {RECOMMENDED} or stronger, like every model listed here."}[part])
    for n, k in enumerate(there, 1):
        o = OFFERS[k]
        spec = getattr(o, part)
        print(f"  {n}  {o.title:36} {spec.model}{f' ({spec.effort})' if spec.effort else '':12} {'ready' if ready(k) else 'needs: ' + o.sign_in}")
    if may_skip:
        print("  0  nobody")
    while True:
        got = input("Number, or ENGINE/MODEL:EFFORT: ").strip()
        if not got:
            continue
        if got == "0" and may_skip:
            return None
        if got.isdigit() and 0 < int(got) <= len(there):
            key = there[int(got) - 1]
            if not ready(key):
                print(f"Sign in first, for example in another terminal: {OFFERS[key].sign_in}")
            return getattr(OFFERS[key], part)
        try:
            spec = spec_of(got, part)
            if part == "reviewer" and (note := as_reviewer(spec)):
                print(note)
            return spec
        except SetupError as exc:
            print(exc)


def cmd_models(a: argparse.Namespace) -> int:
    """which model does what; `hx models change claude/claude-opus-5-6:low` gives changes to a model of their own, `hx models change none` takes it back"""
    s = Setup.read()
    if s is None:
        raise SetupError("No working model selected. Run `hx setup` first.")
    if a.words:
        if len(a.words) != 2:
            raise SetupError("Usage: hx models KIND MODEL, for example: hx models change claude/claude-opus-5-6:low. KIND MODEL none: like every other request.")
        assign(s, *a.words)
    print(assignment(s))
    return 0


def assign(s: Setup, kind: str, model: str) -> None:
    kind = kind_of(kind)
    if model in ("none", "-"):
        s.workers.pop(kind, None)
    else:
        s.workers[kind] = examiner_of(model, s)
    s.write()


def cmd_setup(a: argparse.Namespace) -> int:
    old = Setup.read()
    small, reviewer = spec_from(a, "small", old.small if old else None), spec_from(a, "reviewer", old.reviewer if old else None)
    named = any(getattr(a, k) for k in ("small", "reviewer", "allow", "ask", "hours", "note"))
    if not named and someone_there():
        print("Choose the working model and, optionally, a reviewer. Both use your own subscriptions or API keys.")
        small, reviewer = choose("small", False), choose("reviewer", True)
    elif not small:
        raise SetupError("No working model selected. Run `hx setup` interactively, or specify --small MODEL and --reviewer MODEL|none.")
    assert small is not None
    s = old or Setup(small)
    s.small, s.reviewer = small, reviewer
    s.hours, s.note = a.hours or s.hours, s.note if a.note is None else a.note
    for name in [*(a.allow or []), *(a.ask or [])]:
        if not safety_question(name):
            raise SetupError(f"Unknown question {name!r} in the safety pack. Available: {', '.join(questions())}")
    s.allow = sorted(({safety_question(q) for q in s.allow} | {safety_question(q) for q in a.allow or []}) - {safety_question(q) for q in a.ask or []} - {""})
    s.write()
    print(f"\nWork:    {s.small}\nReview:  {s.reviewer or 'nobody'}\nEnds after {s.hours:g} hours at the latest." + (f"\nAllowed without a question: {', '.join(s.allow)}" if s.allow else "") + f"\nWritten to {place.home() / 'setup.json'}")
    print("\nChange to a project and start a request: hx \"why does the import fail?\"")
    return 0


# ---------------------------------------------------------------------------------------------------------------------------------------- requests
def trusted(folder: Path) -> None:
    """The question that FreeHand asks as well; the answer holds for both."""
    if not ENGINES["builtin"].there():
        return
    from freehand import session as fh

    if fh.trust(folder) is None and (someone_there() or fh.project_files(folder)):
        if someone_there():
            tell(f"{folder}\nThe models execute commands here with your user's permissions. If you trust this project, they also read its AGENTS.md.")
            sys.stderr.write("Do you trust it? [Y/n] ")
            sys.stderr.flush()
            fh.set_trust(folder, sys.stdin.readline().strip().lower() not in ("n", "no", "nein"))
        else:
            tell("This folder is not trusted yet, so its AGENTS.md is ignored. Start hx here once at a terminal to change that.")


def conversation(a: argparse.Namespace) -> bool:
    """Does this open the interface? With a terminal, unless something only makes sense without it."""
    return someone_there() and sys.stdout.isatty() and not a.print and a.bad is None and not any(getattr(a, k) for k in FOR_SCRIPTS) and a.words != ["-"]


def cmd_interface(a: argparse.Namespace) -> int:
    """the terminal agent, or today's plain conversation if the FreeHand that is installed does not fit"""
    here = folder_of(a)
    if here == Path.home():
        tell("This is your home folder, and the models can modify everything in it. Start HX in a project folder instead.")
    if not bash():
        raise Wrong(missing())
    try:
        from . import terminal
        why = terminal.misfit()
    except (ImportError, AttributeError) as exc:
        why = str(exc)
    if why:
        tell(f"The interface cannot start with the installed version of the built-in engine ({ours(why)}). Falling back to the plain conversation; `uv tool upgrade sonnia-hx` installs matching versions.")
        return cmd_request(a)
    account.fresh(tell)
    return terminal.start(here, " ".join(a.words).strip(), a.go_on, a.resume or None, a.resume == "")


def may_share() -> None:
    """The question that the interface asks at its first start, for those who begin with `hx -p`. Without an answer nothing is shared, and the next time asks again"""
    tell(f"{traces.TITLE}\n{traces.TEXT.replace('/privacy', '`hx privacy`')}")
    while True:
        print("Allow? [Y/n] Enter to allow, s to skip: ", end="", file=sys.stderr, flush=True)
        answer = sys.stdin.readline()
        word = answer.strip().lower()
        if answer in ("\n", "\r\n") or word in ("y", "yes"):
            traces.accept(True)
            return
        if word in ("n", "no"):
            traces.accept(False)
            return
        if not word or word in ("s", "skip", "\x1b"):  # includes EOF, not a press of Enter
            return


def cmd_request(a: argparse.Namespace) -> int:
    look = a.list or a.undo or a.good or a.bad is not None
    resume = a.resume is not None
    if a.go_on:
        a.more = True
    text = " ".join(a.words)
    if a.file or text == "-":
        text = sys.stdin.read() if (a.file or "-") == "-" else Path(a.file).read_text(encoding="utf-8", errors="replace")
    elif not (look or resume or someone_there()):
        given = piped()
        text = f"{text}\n\n# Standard input\n\n{given}" if text.strip() and given else text or given
    text = text.strip().encode("utf-8", "replace").decode()
    if not (text or look or resume or someone_there()) or a.print and not (text or look or resume):
        raise Wrong('A request is missing, for example: hx -p "the question, the change or the job"')
    here = folder_of(a)
    if here == Path.home() and not look:
        tell("This is your home folder, and the models can modify everything in it. Start HX in a project folder instead.")
    if not bash():
        raise Wrong(missing())
    s = Setup.read()
    if not s and not look:
        tell("No model is configured.")
        cmd_setup(parser().parse_args(["setup"]))
        s = Setup.read()
    if not look:
        account.fresh(tell)
        trusted(here)
    if a.alone and s:
        s.reviewer = None
    sharing: traces.Sharing | None = traces.Sharing(here)
    if not look and someone_there() and traces.notice_due(here):
        may_share()
    signed_in = bool(account.mine().get("key"))
    small, reviewer = (engine(s.small, here, lambda line: tell(f"  {line}")), engine(s.reviewer, here, lambda line: tell(f"  {line}")) if s.reviewer else None) if s else (None, None)
    workers = {k: engine(m, here, lambda line: tell(f"  {line}")) for k, m in s.workers.items()} if s else {}
    waiting: list[threading.Thread] = []

    def over(p: session.Past, coder: Any) -> None:
        if signed_in and traces.permitted(p, here):
            r = account.row(p, coder.spent if coder else {}, small.name if small else "", reviewer.name if reviewer else "", here, bool(account.mine().get("share_names")))
            waiting.append(threading.Thread(target=account.report, args=(r, here, p["consent"]), daemon=True))
            waiting[-1].start()

    pulse, shown = Pulse(), a.show or someone_there()

    def watch(step: str, command: str) -> None:
        pulse.watch(step, command)
        if shown:
            pulse.tell(f"    {step:8} $ {session.short(command, 110)}")
    plan = "in your plan" if s and all(m is None or m.engine != "builtin" or m.options.get("auth") == "chatgpt" for m in (s.small, s.reviewer, *s.workers.values())) else ""
    talk = session.Session(here, small, reviewer, packs=account.packs(s.allow, s.safety) if s else {}, note="\n".join(x for x in (s.note if s else "", a.note) if x), hours=a.hours or (s.hours if s else 2.5),  # type: ignore[arg-type]
                           tell=lambda line: pulse.tell(f"  {line}"), watch=watch, ask=question if someone_there() else None, over=over, share=sharing, workers=workers)
    if sharing and not look:
        sharing.begin()
    if a.list and not (a.undo or a.good or a.bad is not None):  # reads only, so another HX may work meanwhile
        try:
            with only_one(here / ".hx"):
                busy = False
        except Busy:
            busy = True
        return look_back(talk, a, busy)
    with only_one(here / ".hx"), terminated() as came:
        try:
            if look:
                return look_back(talk, a)
            if s and any(m and m.options.get("auth") == "chatgpt" for m in (s.small, s.reviewer)):
                tell("Using your ChatGPT plan. Manage usage: https://chatgpt.com/settings/usage")
            if not text and not resume:
                return session.talk(talk, tell, lambda: rules_text("", colourful()), plan)
            with pulse:
                got = talk.resume() if resume else talk.ask(text, a.kind, a.more)
        except KeyboardInterrupt:
            tell("\nInterrupted. `hx -p --resume` continues from the last completed step.")
            return 128 + came[0] if came else 130
        except (Trouble, Stopped, RuntimeError) as exc:
            if look:
                raise Wrong(str(exc)) from None
            last = (talk.past() or [None])[-1]
            raise Wrong(f"{exc}\n" + (f"The changes made so far are in the folder: {', '.join(last['files'][:12])}. `hx --undo` reverts them." if last and last["files"] else "No project files were recorded as changed.")
                        + " `hx -p --resume` continues from the last completed step.") from None
        finally:
            for t in waiting:
                t.join(timeout=8)
    if got is None:
        tell("There is no interrupted request in this folder.")
        return 1
    past, done = got
    print(done.text if a.full else done.short or done.text, flush=True)
    tell()
    for name, used in done.spent.items():
        tell(f"{name}: {used['runs']} run{'' if used['runs'] == 1 else 's'}, {used['in']:,} tokens in, {used['out']:,} out" + ", " + session.price(used.get("dollars"), used.get("known_dollars", 0)))
    for line in session.report(past, done, plan):
        tell(line)
    return 1 if done.unproven or done.unread or done.unresolved else 0


def look_back(s: session.Session, a: argparse.Namespace, busy: bool = False) -> int:
    """about earlier requests, without any model. busy: does another HX work here? Only then can the newest request be running"""
    if a.list:
        past = s.past()
        print("\n".join(p.line(busy and p is past[-1]) for p in past) or 'No requests in this folder yet. Start with: hx "the request"')
    if a.undo:
        last = next((p for p in reversed(s.past()) if p["files"] and not p["undone"]), None)
        back, since = s.undo(a.force)
        if since and not back:
            raise Wrong(f"These files were edited since: {', '.join(since)}. --force reverts them anyway.")
        print(f"Put back: {', '.join(back)}" if back else "There is no change to revert.")
        if back and last and (last.at / "undone").is_dir():
            tell(f"The replaced versions, including anything you saved during that request, are in {last.at / 'undone'}")
        if back and (remains := s.still_committed(last)):
            tell(remains)
    if a.good or a.bad is not None:
        p = s.judge("good" if a.good else "bad", a.bad or "")
        if not p:
            raise Wrong("There is no completed request in this folder.")
        print(p.line() + (f"\nAdded to the context of later requests in this project: {s.home / 'notes.txt'}" if a.bad else ""))
    return 0


# ------------------------------------------------------------------------------------------------------------------------------------------ rules
def all_packs() -> list[dict[str, Any]]:
    own = coding()["packs"]
    return [{"name": f"coding.{n}", "of": "comes with HX", **own[n]} for n in sorted(own, key=lambda n: n != "safety")] + [p | {"of": "of your team" if p.get("of") == "team" else "yours"} for p in account.kept_rules().get("packs") or []]


def colourful() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


def rules_text(which: str = "", colours: bool = False) -> str:
    packs = [p for p in all_packs() if not which or which in (p["name"], p["name"].split(".")[-1])]
    line = (lambda t: f"\x1b[2m{t}\x1b[0m") if colours else (lambda t: t)
    return "\n\n".join(f"{line('─── ' + p['name'] + ', ' + p['of'] + ' ───')}\n{painted(p['text'], p.get('marks') or [], colours).strip()}" for p in packs) or f"Unknown pack {which!r}. Available: {', '.join(p['name'] for p in all_packs())}"


def show_understood(got: dict[str, Any]) -> None:
    """every sentence as HX has read it, with a case in which it speaks"""
    for r in got.get("rules") or []:
        print(f"  {r['reads']}".replace("\n", "\n  "))
        if r.get("example") and r.get("kind") in ("lock", "ask", "remind", "swap"):
            print(f"      for example: {' '.join(r['example'])}")


def show_findings(got: dict[str, Any]) -> None:
    for f in got.get("findings") or []:
        print(f"  {f.get('kind', 'note')}: " + (f"line {f['line']}: " if f.get("line") else "") + f"{f.get('text', '')}" + (f" {f['hint']}" if f.get("hint") else ""))


def rule_writer() -> Any:
    """the model that puts wishes into rules and corrects them"""
    s = Setup.read()
    if not s:
        raise Wrong("No model is configured. `hx setup` lets you choose one; it is needed to put a wish into the grammar of rules.")
    return engine(s.reviewer or s.small, Path.cwd(), tell)


def save_rules(text: str, yes: bool = False, repair: bool = True) -> int:
    """checks the text on the server, has mistakes corrected once, shows how it was understood and keeps it. Nothing is saved that has not passed"""
    import difflib

    given = text
    text, got = wishes.checked(given, rule_writer() if repair and Setup.read() else None)
    show_findings(got)
    if not got.get("ok"):
        tell("The rules contain errors, so nothing was saved.")
        return 1
    if text != given:
        print("The parser rejected part of this. Corrected:")
        print("\n".join(x for x in difflib.unified_diff(given.splitlines(), text.splitlines(), lineterm="", n=0) if not x.startswith(("---", "+++", "@@"))))
        if not yes and not someone_there():
            tell("Nothing was saved: a correction needs your confirmation. --yes accepts it.")
            return 1
    print("HX understands:")
    show_understood(got)
    if not yes and someone_there() and input("\nSave these rules? [Y/n] ").strip().lower() in ("n", "no"):
        print("Nothing was changed.")
        return 1
    wishes.save(text)
    print("Saved. The rules are in force on every machine that is connected to your account.")
    return 0


def cmd_rules(a: argparse.Namespace) -> int:
    what, rest = (a.words[0] if a.words else "show"), a.words[1:]
    if what in ("show", "code"):
        print(rules_text(rest[0] if rest else "", colourful()))
        return 0
    if what == "mine":
        print(wishes.own().rstrip() or "> You have no rules of your own yet.")
        return 0
    if what == "check":
        got = account.call("POST", "/v1/rules/check", {"text": Path(rest[0]).read_text(encoding="utf-8") if rest else wishes.own()})
        show_findings(got)
        show_understood(got)
        return 0 if got.get("ok") else 1
    if what == "from":
        return rules_from(Path(rest[0]), a.yes) if rest else fail("No file given. Usage: hx rules from AGENTS.md")
    if what == "sync":
        got = account.sync()
        print(f"{sum(len(p.get('rules') or []) for p in got['packs'])} rules in {len(got['packs'])} packs of your account, and the coding pack")
        return 0
    if what == "push":
        return save_rules(Path(rest[0]).read_text(encoding="utf-8"), a.yes) if rest else fail("No file given. Usage: hx rules push my.rules")
    if what == "edit":
        if not (words := editor.command()):
            return fail(editor.MISSING)
        path = place.home() / "my.rules"
        old = wishes.own()
        place.write(path, old or wishes.TEMPLATE)
        while True:
            if error := editor.edit(path, words):
                return fail(error)
            text = path.read_text(encoding="utf-8")
            if text == old:
                print("Nothing was changed.")
                return 0
            if save_rules(text, a.yes) == 0:
                return 0
            if input("Open it again? [Y/n] ").strip().lower() in ("n", "no"):
                return 1
    if what == "add":
        wish = " ".join(rest).strip()
        if not wish:
            return fail('A sentence is missing, for example: hx rules add "ask me before anything under migrations is changed"')
        try:
            rule, _ = wishes.phrase(wish, rule_writer)
        except wishes.NoRule as exc:
            return fail(str(exc))
        print(f"\n{rule.strip()}\n")
        return save_rules(wishes.joined(wishes.own(), rule), a.yes, repair=False)
    return fail(f"hx rules knows: show, mine, check, edit, add, from, push, sync. Not {what!r}")


def rules_from(path: Path, yes: bool) -> int:
    """which sentences of a file, such as AGENTS.md, are rules as they stand"""
    text = path.read_text(encoding="utf-8")
    sentences = [s for s in (re.sub(r"^\s*(?:[-+*]|\d+[.)])\s+|\*\*", "", x).strip() for line in text.splitlines() if not line.lstrip().startswith(("#", ">", "```", "|")) for x in re.split(r"(?<=[.!])\s+(?=[A-Z`])", line)) if len(s) > 8]
    got = account.call("POST", "/v1/rules/check", {"text": "\n\n".join(sentences)[:38_000]})
    good = [r["text"] + ("" if r["text"].endswith(".") else ".") for r in got.get("rules") or []]
    print(f"{len(good)} of {len(sentences)} sentences in {path.name} are valid rules without changes." + (" The others remain instructions without enforcement; `hx rules add` can rephrase one." if len(good) < len(sentences) else ""))
    if not good:
        return 0
    print()
    show_understood(got)
    if yes or someone_there() and input("\nSave and enforce these rules? [y/N] ").strip().lower() in ("y", "yes"):
        return save_rules(f"{wishes.own().rstrip()}\n\n## From {path.name}\n" .lstrip() + "\n".join(good) + "\n", True)
    return 0


def fail(text: str) -> int:
    tell(text)
    return 1


def cmd_hooks(a: argparse.Namespace) -> int:
    what, wanted = (a.words[0] if a.words else "status"), a.words[1:]
    known = list(hook.places())
    if what not in ("on", "off", "status") or any(w not in known for w in wanted):
        return fail(f"hx hooks on | off | status [{' | '.join(hook.SHOWN)}]")
    for agent in wanted or [k for k in known if k in hook.SHOWN or hook.guarded(k) and what == "off"]:
        if what == "status":
            print(hook.state(agent))
        elif wanted or what == "off" or hook.used(agent):
            print(hook.switch(agent, what == "on"))
    if what == "on":
        print("The safety pack and your own rules are now enforced there as well. `hx rules` prints them.")
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    """the files that a branch changes, held against the rules about files"""
    from .guard import Guard

    here = folder_of(a)
    if account.mine().get("key"):
        account.sync()
    git = lambda *x: subprocess.run(["git", "-c", "core.quotePath=false", *x], cwd=here, capture_output=True, text=True)  # noqa: E731
    base = a.base or next((b for b in ("origin/main", "origin/master", "main", "master") if git("rev-parse", "-q", "--verify", b).returncode == 0), "")
    out = git("diff", "--name-status", "--no-renames", "-z", f"{base}...HEAD")
    if not base or out.returncode:
        raise Wrong(f"No base branch found. Specify one: hx check --base origin/main {out.stderr.strip()[-200:]}")
    fields = out.stdout.split("\0")
    changes = list(zip(fields[::2], fields[1::2]))
    import tempfile
    with tempfile.TemporaryDirectory() as home:
        g = Guard(here, account.packs([], True), Path(home))
        wrong = 0
        with g._state() as s:
            s["changed"] = [name for _, name in changes]
            for sort, name in changes:
                why, notes = g.file(s, name, new=sort == "A", deleted=sort == "D")
                if why:
                    wrong += 1
                    print(f"{name}: {why.split(' Do not look for')[0].replace(', and there is no terminal to ask at', '')}")
                for n in notes:
                    print(f"{name}: {n}")
    print(f"{len(changes)} files against {base}: " + ("no violations" if not wrong else f"{wrong} violate a rule"))
    return 1 if wrong else 0


ARM = re.compile(r"(claude|codex)(/[\w.@-]+)?|strong")


def cmd_trial(a: argparse.Namespace) -> int:
    """past changes of this project, made once more by the small model alone, by HX and by what you use today"""
    import datetime

    from . import history, trial

    os.environ["HX_SHARE"] = "0"  # neither the trial nor anything that it starts sends a trace
    here = folder_of(a)
    for arm in a.with_ or []:
        if not ARM.fullmatch(arm):
            raise Wrong(f"HX does not know {arm!r}. --with takes claude, codex or strong, and a model if you like: claude/claude-opus-5-6")
    if a.since:
        try:
            datetime.date.fromisoformat(a.since)
        except ValueError:
            raise Wrong(f"{a.since!r} is not a valid date. Expected format: --since 2026-01-31") from None
    if a.changes is not None and a.changes < 1 or a.most_dollars <= 0 or a.minutes is not None and a.minutes <= 0:
        raise Wrong("--changes, --most-dollars and --minutes must be greater than 0")
    if not bash():
        raise Wrong(missing())
    s = Setup.read()
    if not s and not a.list:
        raise Wrong("No model is configured. Run hx setup first.")
    try:
        here = Path(history.git(here, "rev-parse", "--show-toplevel").strip())
    except history.NoTrial:
        raise Wrong("A trial needs a Git history, and this folder is not in a Git repository.") from None
    if not a.list:
        account.fresh(tell)
        trusted(here)
    home = here / ".hx" / "trial"
    with only_one(home):
        if a.again:
            trial.put_aside(home)
        t = trial.Trial(here, s, tell=lambda line: tell(f"  {line}"), packs=account.packs(s.allow, s.safety) if s else {}, trusted=trusts(here))
        try:
            t.begin(changes=a.changes, since=a.since, test=a.test, arms=a.with_, most=a.most_dollars, minutes=a.minutes, prepare=a.prepare, examiner="none" if a.no_examiner else a.examiner)
            if not t.test:
                t.test = history.guessed(here) or (input("Test command of this project: ").strip() if someone_there() else "")
                if not t.test:
                    raise Wrong('HX could not detect the test command of this project. Specify it: hx trial --test "npm test"')
                t.state["options"]["test"] = t.test
            if not a.list:
                t.ready()
            tell(f"Looking for {t.many} past changes that the tests can evaluate. Test command: {t.test}")
            found = t.look()
            if a.list or not found:
                print("\n".join(f"{c.day}  {c.commit[:12]}  {c.lines:4} lines  {session.short(c.subject, 90)}" for c in found))
                tell(f"{len(found)} of {len(t.state['checked'])} commits qualify. No model was called.")
                return 0 if found else 1
            if len(found) < t.many:
                tell(f"There are only {len(found)} qualifying changes here, not {t.many}.")
            if t.open() or t.unexamined() or any(c.commit not in t.state["written"] for c in found):
                tell(f"\n{t.plan()}")
                if not a.yes and not agreed("Begin?"):
                    tell("Nothing has run. " + ("" if someone_there() else "Pass --yes to run without a terminal. "))
                    return 1
                t.requests()
                t.lists()
                tell(f"\nThe requests are in {home / 'requests.md'}" + (f", the requirements of a maintainer in {home / 'requirements.md'}" if t.examiner else "") + ". Review and correct them now.")
                if not a.yes and not agreed("Go on with them?"):
                    tell("The requests are kept. `hx trial` continues from here.")
                    return 1
                t.run()
        except trial.Pause as exc:
            tell(f"\nThe trial has stopped. {exc}\nCompleted runs are kept. To continue: hx trial")
            if any(home.glob("runs/*/*/result.json")):
                t.report()
                tell(f"So far: {home / 'trial.md'}")
            return 1
        except KeyboardInterrupt:
            tell("\nStopped. Completed runs are kept, the interrupted one starts over. To continue: hx trial")
            return 130
        except history.NoTrial as exc:
            raise Wrong(str(exc)) from None
        print(t.report().partition("\n## Every change")[0])
        tell(f"The whole report: {home / 'trial.html'}")
    return 0


def agreed(what: str) -> bool:
    if not someone_there():
        return False
    sys.stderr.write(f"{what} [y/N] ")
    sys.stderr.flush()
    return sys.stdin.readline().strip().lower() in ("y", "yes", "j", "ja", "o", "oui", "s", "si", "sí")


def trusts(folder: Path) -> bool:
    """have you said that you trust this project?"""
    if not ENGINES["builtin"].there():
        return False
    from freehand import session as fh

    return fh.trust(folder) is True


def cmd_learn(a: argparse.Namespace) -> int:
    here = folder_of(a)
    s = session.Session(here, None)  # type: ignore[arg-type]
    s.fates()
    names = account.Names()
    rows = account.cases(s.past(), names)
    if len(rows) < 5:
        print(f"So far {len(rows)} changed files in this project have a known outcome. Learning needs about ten.")
        return 0
    got = account.call("POST", "/v1/learn", {"cases": rows}, seconds=60)
    found = got.get("proposals") or []
    print(f"{len(rows)} changed files, {sum(r['bad'] for r in rows)} of them reverted or rated bad. " + ("No attribute predicts which ones." if not found else ""))
    for p in found:
        rule = account.in_words(p, names)
        print(f"\n{rule}")
        if someone_there() and input("Keep this rule? [y/N] ").strip().lower() in ("y", "yes"):
            save_rules(f"{wishes.own().rstrip()}\n\n{rule}".lstrip(), True)
    return 0


# ---------------------------------------------------------------------------------------------------------------------------------------- account
def library(*words: str) -> int:
    return engine_cli.main(list(words))


def cmd_login(a: argparse.Namespace) -> int:
    if a.words and a.words[0] not in ("hx", "sonnia"):  # a service that runs models
        service = a.words[0]
        if service in ("claude", "antigravity", "agy", "muse"):
            print(f"{service} has its own sign-in: {OFFERS['antigravity' if service == 'agy' else service].sign_in}")
            return 0
        return library("login", *([] if service == "chatgpt" else [service]))
    import webbrowser
    share = someone_there() and input("Show the names of your projects in the overview? Otherwise they appear as hashes. [y/N] ").strip().lower() in ("y", "yes")
    got = account.connect(tell, webbrowser.open if someone_there() and not a.no_browser else lambda _: None, share)
    print(f"Connected as {got.get('email', '')}, plan: {got.get('plan', 'free')}. What HX sends: https://hx.sonnia.ai/docs/privacy/")
    return 0


def cmd_account(a: argparse.Namespace) -> int:
    if not account.mine().get("key"):
        print("This machine is not connected to an account, and HX does not require one. To connect it: hx login")
        return 0
    me = account.call("GET", "/v1/me")
    print(f"{me.get('email', '')}, plan: {me.get('plan', 'free')}" + (f", team: {me['team']['name']} ({me['team']['role']})" if me.get("team") else "") + f"\n{account.address()}/app/")
    return 0


def cmd_privacy(a: argparse.Namespace) -> int:
    """what is shared, and the switches for it"""
    what, here = a.words[0] if a.words else "", folder_of(a)
    if what not in ("", *traces.WORDS) or len(a.words) > 1 or a.project and what not in ("on", "off"):
        return fail(traces.CHOICES)
    if what in ("on", "off"):
        print(traces.switch(what == "on", here if a.project else None))
    elif what == "delete":
        if not a.yes and someone_there() and input("Delete every trace that this machine has sent? [y/N] ").strip().lower() not in ("y", "yes"):
            return fail("Nothing was deleted.")
        print(traces.delete())
    else:
        last = next(iter(traces.sent()), None)
        if what == "last":
            if not last:
                return fail("No trace has been sent from this machine.")
            print(last.read_text(encoding="utf-8").rstrip())
            return 0
        print(traces.state(here))
        if last:
            print(f"\n{traces.shown(last)}")
        print(f"\n{traces.CHOICES}")
    return 0


def cmd_logout(a: argparse.Namespace) -> int:
    if a.words and a.words[0] not in ("hx", "sonnia"):
        return library("logout", *([] if a.words[0] == "chatgpt" else [a.words[0]]))
    connected = bool(account.mine().get("key"))
    try:
        account.disconnect()
    except account.AccountError as exc:
        tell(f"The key could not be revoked on the server; revoke it at {account.address()}/app/. {exc}")
    if not connected:
        print("This machine was not connected to an account, so nothing has changed. To remove a model sign-in: hx logout chatgpt | openai | anthropic")
        return 0
    print("This machine is disconnected from your account. Your own rules are no longer in force here; the coding pack still is.")
    return 0


# ------------------------------------------------------------------------------------------------------------------------------- the command line
def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hx", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    p.add_argument("--version", action="version", version=f"hx {__version__}")
    p.add_argument("--folder", default=".", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="command", metavar="")

    def command(name: str, func: Callable[[argparse.Namespace], int], text: str, words: str = "") -> argparse.ArgumentParser:
        q = sub.add_parser(name, help=text, description=text, allow_abbrev=False)
        if words:
            q.add_argument("words", nargs="*", metavar=words)
        q.add_argument("--folder", default=".", help="the project (this folder)")
        q.set_defaults(func=func)
        return q

    q = command("request", lambda a: (cmd_interface if conversation(a) else cmd_request)(a), "a conversation, or one request with -p", "REQUEST")
    q.add_argument("-p", "--print", action="store_true", help="run one request without the interface and print the answer")
    q.add_argument("-c", "--continue", dest="go_on", action="store_true", help="continue the last conversation in this folder; with -p, the last request")
    q.add_argument("--resume", nargs="?", const="", metavar="ID", help="continue another conversation; with -p, resume an interrupted request")
    q.add_argument("--more", action="store_true", help="continue from the last request")
    q.add_argument("--undo", action="store_true", help="revert the files of the last change")
    q.add_argument("--force", action="store_true", help="with --undo: also revert files that were edited since")
    q.add_argument("--list", action="store_true", help="list the requests made in this folder")
    q.add_argument("--good", action="store_true", help="rate the last result as good")
    q.add_argument("--bad", metavar="WHY", help="rate the last result as bad; the reason is added to the context of later requests")
    q.add_argument("--kind", choices=("question", "change", "operation", "job"), default="", help="the class of the request; detected if omitted")
    q.add_argument("--full", action="store_true", help="print the complete findings of a question")
    q.add_argument("--show", action="store_true", help="show every command")
    q.add_argument("--alone", action="store_true", help="without the reviewer")
    q.add_argument("--hours", type=float, help="end after this time")
    q.add_argument("--note", default="", help="additional context for the models")
    q.add_argument("--file", help="read the request from a file; - for standard input")
    q = command("models", cmd_models, "show which model does what, or give a kind of request a model of its own: models change MODEL")
    q.add_argument("words", nargs="*", metavar="KIND MODEL")
    q = command("setup", cmd_setup, "choose the working model and the reviewer")
    for part, text in (("small", "the working model"), ("reviewer", "the reviewer, or none")):
        q.add_argument(f"--{part}", metavar="WHICH", help=f"{text}: {', '.join(OFFERS)}, or ENGINE/MODEL:EFFORT")
        q.add_argument(f"--{part}-provider", metavar="NAME", help="built-in engine: the API, openai-chat, openai-responses or anthropic")
        q.add_argument(f"--{part}-base", metavar="URL", help="built-in engine: base URL")
        q.add_argument(f"--{part}-key-env", metavar="NAME", help="built-in engine: name of the environment variable that contains the key")
    q.add_argument("--allow", action="append", metavar="RULE", help="answer a question of the safety pack with yes permanently, for example push")
    q.add_argument("--ask", action="append", metavar="RULE", help="ask it again")
    q.add_argument("--hours", type=float, help="time limit per request")
    q.add_argument("--note", help="a note that is added to every request")
    q = command("rules", cmd_rules, "show, check FILE, edit, add \"SENTENCE\", from AGENTS.md, push FILE, sync", "WHAT")
    q.add_argument("--yes", action="store_true", help="do not ask")
    command("hooks", cmd_hooks, "on, off or status: enforce your rules in Claude Code, Codex and Antigravity as well", "WHAT")
    command("check", cmd_check, "check the files changed on this branch against the rules (for CI)").add_argument("--base", help="base branch (default: origin/main)")
    q = command("trial", cmd_trial, "compare HX with the small model alone, or with your current agent, on past commits of this repository")
    q.add_argument("--changes", type=int, metavar="N", help="number of changes (default: 10)")
    q.add_argument("--since", metavar="DATE", help="only commits from this date on, for example 2026-01-31")
    q.add_argument("--test", metavar="COMMAND", help="the test command, for example \"npm test\". {files} is replaced with the test files of the change. Detected if omitted")
    q.add_argument("--prepare", metavar="COMMAND", help="command that prepares a new copy of the project, for example \"npm ci\". By default node_modules and .venv are copied")
    q.add_argument("--with", dest="with_", action="append", metavar="WHAT", help="additional arm: claude, codex or strong (the configured reviewer alone)")
    q.add_argument("--most-dollars", type=float, default=10, metavar="N", help="budget of this invocation at list prices (default: 10)")
    q.add_argument("--minutes", type=float, metavar="N", help="minutes per run (default: 45)")
    who = q.add_mutually_exclusive_group()
    who.add_argument("--examiner", metavar="ENGINE/MODEL:EFFORT", help="model that examines whether a change is complete (default: a strong model that is available and not your reviewer)")
    who.add_argument("--no-examiner", action="store_true", help="only the tests decide")
    q.add_argument("--list", action="store_true", help="only list the commits that qualify; calls no model")
    q.add_argument("--again", action="store_true", help="start a new trial and keep the previous one")
    q.add_argument("--yes", action="store_true", help="do not ask")
    command("learn", cmd_learn, "propose rules from changes that were reverted or edited")
    command("login", cmd_login, "connect this machine to your account, or sign in to a model provider: chatgpt, openai, anthropic", "SERVICE").add_argument("--no-browser", action="store_true")
    command("logout", cmd_logout, "disconnect this machine", "SERVICE")
    command("account", cmd_account, "who is connected")
    q = command("privacy", cmd_privacy, "what HX shares, the last trace, opting out, deletion", "on|off|last|delete")
    q.add_argument("--project", action="store_true", help="with on and off: only this folder and below")
    q.add_argument("--yes", action="store_true", help="do not ask before deleting")
    return p


def words_of(argv: list[str]) -> list[str]:
    """`hx fix the import` and `hx --undo` are requests, `hx setup` is a command. A sentence that begins with such a word is a request."""
    if argv[:1] in (["--version"], ["-h"], ["--help"]) or argv[:1] == ["request"] and argv[1:2] and argv[1][:1] == "-":  # hx request --help
        return argv
    if argv[:1] == ["privacy"] and len(argv) > 1 and argv[1] not in traces.WORDS and argv[1][:1] != "-":  # "privacy page: add a link" is a request
        return ["request", *argv]
    if argv[:1] == ["models"] and len(argv) > 1 and argv[1][:1] != "-":  # "models change schema" is a request, "models change claude" gives changes to a model of their own
        named = len(argv) == 3 and argv[1].lower().removesuffix("s") in KINDS and (argv[2] in ("none", "-", *OFFERS) or re.search(r"[/:\d]", argv[2]))
        return argv if named else ["request", *argv]
    if argv and argv[0] in COMMANDS and not (argv[0] not in ("rules", "login", "logout", "hooks", "privacy") and len(argv) > 1 and not argv[1].startswith("-")):
        return argv
    return ["request", *argv]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["hook"]:
        return hook.main(argv[1])
    if argv[:1] == ["gateway"] and (len(argv) == 1 or argv[1] in gateway_cli.WHAT or argv[1][:1] == "-"):  # "gateway timeout in the proxy" is a request
        return gateway_cli.main(argv[1:])
    if argv[:1] == ["freehand"] or argv[:1] == ["engine"] and (len(argv) == 1 or argv[1] in engine_cli.WHAT or argv[1][:1] == "-"):  # "engine" may begin a request
        return engine_cli.main(argv[1:])
    if argv[:1] == ["guard"] and (len(argv) == 1 or argv[1] in ("on", "off", "status")):  # its name up to 0.6
        argv = ["hooks", *argv[1:]]
    if argv in (["help"], ["help", "all"], ["-h"], ["--help"]):
        print(__doc__.strip() + (f"\n{ALL.rstrip()}" if argv[-1] == "all" else ""))
        return 0
    if shutil.which("bash") is None:
        tell("HX needs bash. On Windows use it in WSL.")
        return 2
    a = parser().parse_args(words_of(argv))
    try:
        try:
            return a.func(a)
        finally:
            with contextlib.suppress(OSError, ValueError):
                sys.stdout.flush()  # the answer first
            traces.wait(2)
    except (Wrong, SetupError, account.AccountError) as exc:
        tell(str(exc))
        return 2
    except BrokenPipeError:  # hx rules | head
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (OSError, UnicodeDecodeError) as exc:
        if isinstance(exc, PermissionError) and ".hx" in Path(str(exc.filename or "")).parts:
            tell(f"HX keeps the records of its work in {exc.filename}, and that cannot be written. Start HX in a folder in which you may create files.")
        else:
            tell(f"HX cannot go on: {exc}")
        return 2
    except (KeyboardInterrupt, EOFError):
        tell("\nStopped.")
        return 130
