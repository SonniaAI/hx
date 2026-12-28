"""HX: a small model does the work, rules that you can read decide around it.

    hx                    opens it here: ask about the code, order a change, give a job
    hx "the request"      the same, and begins with this
    hx -p "the request"   one request, prints the answer (scripts, pipes, CI)
    hx -c                 goes on with the last conversation here
    hx --resume [ID]      goes on with another one

In the conversation: /rules shows what holds here, /why what a rule has decided,
/undo takes a change back, /model and /reviewer choose the models, /help the rest.

For scripts and other agents:
    hx guard on           the same rules in Claude Code, Codex, Antigravity, FreeHand
    hx check              do the changes of this branch keep to the rules? For your CI
    hx trial              does it do as well as what you use today? On past changes
    hx gateway            the same rules in front of your company's tools (MCP)
    hx login              connects this machine to your account. Not needed

hx help all shows every command and option.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
import contextlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from typing import Any

from . import __version__, account, engine_cli, gateway_cli, hook, place, session
from .models import ENGINES, Spec, Stopped, Trouble, engine
from .rules import coding, painted, questions, safety_question
from .setup import OFFERS, Setup, SetupError, bash, ready, spec_of, suggestion

COMMANDS = ("setup", "rules", "guard", "check", "trial", "learn", "login", "logout", "account", "hook", "freehand", "help")


ALL = """
Without the screen (each of these prints and ends):
    hx --more "..."       goes on from the last request
    hx -p --resume        goes on with a request that broke off
    hx --undo             takes the last change back
    hx --list             what has been asked here
    hx --good, --bad WHY  how the last one turned out. What you criticise goes along
                          with every further request
    hx request --help     more: --kind, --full, --show, --alone, --hours, --note, --file

Other commands:
    hx setup              which model does the work, and which one reviews it
    hx rules              the rules in plain English: show, check, add, edit, from,
                          push, sync
    hx learn              rules from what became of earlier changes in this project
    hx account, logout    who is connected, and disconnecting
    hx freehand ...       FreeHand itself, with its own options
"""
FOR_SCRIPTS = ("more", "undo", "force", "list", "good", "kind", "full", "show", "alone", "hours", "note", "file")  # a request with one of these prints its answer


class Wrong(ValueError):
    """What was asked for cannot be done."""


def tell(text: str = "") -> None:
    """Says what is going on. It goes to the error output, so that the answer alone can be written to a file."""
    print(text, file=sys.stderr, flush=True)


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


def folder_of(a: argparse.Namespace) -> Path:
    path = Path(a.folder)
    if not path.is_dir():
        raise Wrong(f"There is no folder {path}")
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
            raise Wrong("HX is already at work in this folder. Wait until it is done.") from None
        except (ImportError, OSError):
            pass
        yield


# ----------------------------------------------------------------------------------------------------------------------------------------- setup
def spec_from(a: argparse.Namespace, part: str, old: Spec | None) -> Spec | None:
    words = getattr(a, part)
    more = {k: v for k, v in (("provider", getattr(a, f"{part}_provider")), ("api_base", getattr(a, f"{part}_base")), ("api_key_env", getattr(a, f"{part}_key_env"))) if v}
    if words == "none":
        return None
    spec = spec_of(words, part) if words else old
    if spec and more:
        spec = Spec("builtin", spec.model, spec.effort, more)
    return spec


def choose(part: str, wish: str, may_skip: bool) -> Spec | None:
    there = [k for k in OFFERS if getattr(OFFERS[k], part)]
    print({"small": "\nWhich model does the work? A small one is enough.", "reviewer": "\nWhich model reviews a change or a job once before it is done? A strong one finds more."}[part])
    for n, k in enumerate(there, 1):
        o = OFFERS[k]
        spec = getattr(o, part)
        print(f"  {n}  {o.title:36} {spec.model}{f' ({spec.effort})' if spec.effort else '':12} {'ready' if ready(k) else 'needs: ' + o.sign_in}")
    if may_skip:
        print("  0  nobody")
    usual = str(there.index(wish) + 1) if wish in there else "0" if may_skip else "1"
    while True:
        got = input(f"Number, or ENGINE/MODEL:EFFORT [{usual}]: ").strip() or usual
        if got == "0" and may_skip:
            return None
        if got.isdigit() and 0 < int(got) <= len(there):
            key = there[int(got) - 1]
            if not ready(key):
                print(f"Sign in first, in another window if you like: {OFFERS[key].sign_in}")
            return getattr(OFFERS[key], part)
        try:
            return spec_of(got, part)
        except SetupError as exc:
            print(exc)


def cmd_setup(a: argparse.Namespace) -> int:
    old = Setup.read()
    small, reviewer = spec_from(a, "small", old.small if old else None), spec_from(a, "reviewer", old.reviewer if old else None)
    named = any(getattr(a, k) for k in ("small", "reviewer", "allow", "ask", "hours", "note"))
    if not named and someone_there():
        wish = suggestion()
        print("HX uses two models: a small one does the work, a strong one looks at it once. Both run with your own sign-ins.")
        small, reviewer = choose("small", wish[0], False), choose("reviewer", wish[1], True)
    elif not old and not small:
        wish = suggestion()
        if not wish[0]:
            raise SetupError("HX has found no model here. Sign in with one of these, then call hx setup again:\n" + "\n".join(f"  {o.sign_in:26} {o.title}" for o in OFFERS.values()))
        small, reviewer = OFFERS[wish[0]].small, reviewer or (OFFERS[wish[1]].reviewer if wish[1] and not a.reviewer else None)
    assert small is not None
    s = old or Setup(small)
    s.small, s.reviewer = small, reviewer
    s.hours, s.note = a.hours or s.hours, s.note if a.note is None else a.note
    for name in [*(a.allow or []), *(a.ask or [])]:
        if not safety_question(name):
            raise SetupError(f"There is no question {name!r} in the safety pack. There are: {', '.join(questions())}")
    s.allow = sorted(({safety_question(q) for q in s.allow} | {safety_question(q) for q in a.allow or []}) - {safety_question(q) for q in a.ask or []} - {""})
    s.write()
    print(f"\nWork:    {s.small}\nReview:  {s.reviewer or 'nobody'}\nEnds after {s.hours:g} hours at the latest." + (f"\nAllowed without a question: {', '.join(s.allow)}" if s.allow else "") + f"\nWritten to {place.home() / 'setup.json'}")
    print("\nNow go to a project and say what you want: hx \"why does the import fail?\"")
    return 0


# ---------------------------------------------------------------------------------------------------------------------------------------- requests
def trusted(folder: Path) -> None:
    """The question that FreeHand asks as well; the answer holds for both."""
    if not ENGINES["builtin"].there():
        return
    from freehand import session as fh

    if fh.trust(folder) is None and (someone_there() or fh.project_files(folder)):
        if someone_there():
            tell(f"{folder}\nThe models run commands here with your rights. If you trust this project, they also get its AGENTS.md.")
            sys.stderr.write("Do you trust it? [Y/n] ")
            sys.stderr.flush()
            fh.set_trust(folder, sys.stdin.readline().strip().lower() not in ("n", "no", "nein"))
        else:
            tell("This folder has not been trusted so far, so its AGENTS.md is not read. Start hx here once by hand to change that.")


def conversation(a: argparse.Namespace) -> bool:
    """Does this open the interface? With a terminal, unless something only makes sense without it."""
    return someone_there() and sys.stdout.isatty() and not a.print and a.bad is None and not any(getattr(a, k) for k in FOR_SCRIPTS) and a.words != ["-"]


def cmd_interface(a: argparse.Namespace) -> int:
    """the terminal agent, or today's plain conversation if the FreeHand that is installed does not fit"""
    here = folder_of(a)
    if here == Path.home():
        tell("This is your home folder, and the models work in it. The folder of the project is the better place.")
    if not bash():
        raise Wrong("HX needs bash and git on this machine.")
    try:
        from . import terminal
        why = terminal.misfit()
    except (ImportError, AttributeError) as exc:
        why = str(exc)
    if why:
        tell(f"The FreeHand on this machine does not fit the interface of HX ({why}), so this is the plain conversation.")
        return cmd_request(a)
    account.fresh(tell)
    return terminal.start(here, " ".join(a.words).strip(), a.go_on, a.resume or None, a.resume == "")


def cmd_request(a: argparse.Namespace) -> int:
    look = a.list or a.undo or a.good or a.bad is not None
    resume = a.resume is not None
    if a.go_on:
        a.more = True
    text = " ".join(a.words)
    if a.file or text == "-":
        text = sys.stdin.read() if (a.file or "-") == "-" else Path(a.file).read_text(encoding="utf-8", errors="replace")
    text = text.strip().encode("utf-8", "replace").decode()
    if not (text or look or resume or someone_there()) or a.print and not (text or look or resume):
        raise Wrong('Say what you want: hx -p "the question, the change or the job"')
    here = folder_of(a)
    if here == Path.home() and not look:
        tell("This is your home folder, and the models work in it. The folder of the project is the better place.")
    if not bash():
        raise Wrong("HX needs bash and git on this machine.")
    s = Setup.read()
    if not s and not look:
        tell("There is no setup yet.")
        cmd_setup(parser().parse_args(["setup"]))
        s = Setup.read()
    if not look:
        account.fresh(tell)
        trusted(here)
    if a.alone and s:
        s.reviewer = None
    signed_in = bool(account.mine().get("key"))
    small, reviewer = (engine(s.small, here, lambda line: tell(f"  {line}")), engine(s.reviewer, here, lambda line: tell(f"  {line}")) if s.reviewer else None) if s else (None, None)
    waiting: list[threading.Thread] = []

    def over(p: session.Past, coder: Any) -> None:
        if signed_in:
            r = account.row(p, coder.spent if coder else {}, small.name if small else "", reviewer.name if reviewer else "", here, bool(account.mine().get("share_names")))
            waiting.append(threading.Thread(target=account.report, args=([r],), daemon=True))
            waiting[-1].start()

    watch = (lambda step, command: tell(f"    {step:8} $ {session.short(command, 110)}")) if a.show or someone_there() else None
    plan = "in your plan" if s and all(m is None or m.engine != "builtin" or m.options.get("auth") == "chatgpt" for m in (s.small, s.reviewer)) else ""
    talk = session.Session(here, small, reviewer, packs=account.packs(s.allow, s.safety) if s else {}, note="\n".join(x for x in (s.note if s else "", a.note) if x), hours=a.hours or (s.hours if s else 2.5),  # type: ignore[arg-type]
                           tell=lambda line: tell(f"  {line}"), watch=watch, ask=question if someone_there() else None, over=over)
    with only_one(here / ".hx"):
        try:
            if look:
                return look_back(talk, a)
            if s and any(m and m.options.get("auth") == "chatgpt" for m in (s.small, s.reviewer)):
                tell("Using your ChatGPT plan. Manage usage: https://chatgpt.com/settings/usage")
            if not text and not resume:
                return session.talk(talk, tell, lambda: rules_text("", colourful()), plan)
            got = talk.resume() if resume else talk.ask(text, a.kind, a.more)
        except KeyboardInterrupt:
            tell("\nStopped. `hx --undo` takes back what was changed so far, `hx --resume` goes on.")
            return 130
        except (Trouble, Stopped, RuntimeError) as exc:
            last = (talk.past() or [None])[-1]
            raise Wrong(f"{exc}\n" + (f"What was changed so far is in the folder: {', '.join(last['files'][:12])}. `hx --undo` takes it back." if last and last["files"] else "Nothing was changed.")
                        + " `hx --resume` goes on from the last finished step.") from None
        finally:
            for t in waiting:
                t.join(timeout=8)
    if got is None:
        tell("No request has broken off here.")
        return 1
    past, done = got
    print(done.text if a.full else done.short or done.text, flush=True)
    tell()
    for name, used in done.spent.items():
        tell(f"{name}: {used['runs']} run{'' if used['runs'] == 1 else 's'}, {used['in']:,} tokens in, {used['out']:,} out" + ("" if used.get("dollars") is None else f", ${used['dollars']:.2f}"))
    for line in session.report(past, done, plan):
        tell(line)
    return 0


def look_back(s: session.Session, a: argparse.Namespace) -> int:
    """about earlier requests, without any model"""
    if a.list:
        print("\n".join(p.line() for p in s.past()) or 'Nothing has been asked here so far. Start with: hx "the request"')
    if a.undo:
        back, since = s.undo(a.force)
        if since and not back:
            raise Wrong(f"These files have been changed since: {', '.join(since)}. With --force they are put back all the same.")
        print(f"Put back: {', '.join(back)}" if back else "There is nothing to put back.")
    if a.good or a.bad is not None:
        p = s.judge("good" if a.good else "bad", a.bad or "")
        if not p:
            raise Wrong("There is no finished request here.")
        print(p.line() + (f"\nThis goes along with every further request here: {s.home / 'notes.txt'}" if a.bad else ""))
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
    return "\n\n".join(f"{line('─── ' + p['name'] + ', ' + p['of'] + ' ───')}\n{painted(p['text'], p.get('marks') or [], colours).strip()}" for p in packs) or f"There is no pack {which!r}. There are: {', '.join(p['name'] for p in all_packs())}"


def show_understood(got: dict[str, Any]) -> None:
    """every sentence as HX has read it, with a case in which it speaks"""
    for r in got.get("rules") or []:
        print(f"  {r['reads']}".replace("\n", "\n  "))
        if r.get("example") and r.get("kind") in ("lock", "ask", "remind"):
            print(f"      for example: {' '.join(r['example'])}")


def show_findings(got: dict[str, Any]) -> None:
    for f in got.get("findings") or []:
        print(f"  {f.get('kind', 'note')}: " + (f"line {f['line']}: " if f.get("line") else "") + f"{f.get('text', '')}" + (f" {f['hint']}" if f.get("hint") else ""))


def own_rules() -> str:
    return next((p["text"] for p in account.call("GET", "/v1/rules").get("packs") or [] if p.get("of") != "team"), "")


def save_rules(text: str, yes: bool = False) -> int:
    """checks the text on the server, reads it out and keeps it"""
    got = account.call("POST", "/v1/rules/check", {"text": text})
    show_findings(got)
    if not got.get("ok"):
        return 1
    print("HX understands:")
    show_understood(got)
    if not yes and someone_there() and input("\nIs this what you mean? [Y/n] ").strip().lower() in ("n", "no"):
        print("Nothing was changed.")
        return 1
    account.call("PUT", "/v1/rules", {"text": text})
    account.sync()
    print("Kept. These rules hold from now on, on every machine that is connected to your account.")
    return 0


ADD = """You put a wish into the sentences described below. Reply with a heading of two to four words and the sentence or sentences below it, without a code block and without an explanation. Begin with `Never` if it must not happen at all, with `Ask before` if the user wants to be asked, and with `When ..., remember:` if the agent should only hear something. Use only the forms and conditions shown here, word for word. Say the reason behind `because` if the wish gives one or it is plain. If the wish cannot be said with these forms, reply with one line that begins with CANNOT: and says why.

"""


def cmd_rules(a: argparse.Namespace) -> int:
    what, rest = (a.words[0] if a.words else "show"), a.words[1:]
    if what in ("show", "code"):
        print(rules_text(rest[0] if rest else "", colourful()))
        return 0
    if what == "mine":
        print(own_rules().rstrip() or "> You have no rules of your own yet.")
        return 0
    if what == "check":
        got = account.call("POST", "/v1/rules/check", {"text": Path(rest[0]).read_text(encoding="utf-8") if rest else own_rules()})
        show_findings(got)
        show_understood(got)
        return 0 if got.get("ok") else 1
    if what == "from":
        return rules_from(Path(rest[0]), a.yes) if rest else fail("Which file? hx rules from AGENTS.md")
    if what == "sync":
        got = account.sync()
        print(f"{sum(len(p.get('rules') or []) for p in got['packs'])} rules in {len(got['packs'])} packs of your account, and the coding pack")
        return 0
    if what == "push":
        return save_rules(Path(rest[0]).read_text(encoding="utf-8"), a.yes) if rest else fail("Which file? hx rules push my.rules")
    if what == "edit":
        import shlex
        path = place.home() / "my.rules"
        old = own_rules()
        place.write(path, old or "# My rules\n> Every sentence is a rule. How they are written: https://hx.sonnia.ai/docs/rules/\n\n## Migrations\nNever change `migrations/*`, unless the file is new, because old migrations have already run.\n")
        while True:
            subprocess.call([*shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"), str(path)])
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
            return fail('Say it in a sentence: hx rules add "ask me before anything under migrations is changed"')
        sentence = wish[:1].upper() + wish[1:] + ("" if wish.endswith(".") else ".")
        if account.call("POST", "/v1/rules/check", {"text": sentence}).get("ok"):  # it is a rule as it stands
            return save_rules(f"{own_rules().rstrip()}\n\n{sentence}\n".lstrip(), a.yes)
        s = Setup.read()
        if not s:
            raise Wrong("Call hx setup first, one of your models puts it into the right words.")
        from .words import text
        writer = engine(s.reviewer or s.small, Path.cwd(), tell)
        reply, _ = writer.ask(ADD + text("rules"), wish)
        if not reply:
            raise Wrong(f"{writer.name} does not answer: {writer.trouble.removeprefix('fatal: ')}")
        rule = reply.strip().strip("`").removeprefix("text").strip()
        if rule.startswith("CANNOT"):
            return fail(rule)
        print(f"\n{rule}\n")
        return save_rules(f"{own_rules().rstrip()}\n\n{rule}\n".lstrip(), a.yes)
    return fail(f"hx rules knows: show, mine, check, edit, add, from, push, sync. Not {what!r}")


def rules_from(path: Path, yes: bool) -> int:
    """which sentences of a file, such as AGENTS.md, are rules as they stand"""
    text = path.read_text(encoding="utf-8")
    sentences = [s for s in (re.sub(r"^\s*(?:[-+*]|\d+[.)])\s+|\*\*", "", x).strip() for line in text.splitlines() if not line.lstrip().startswith(("#", ">", "```", "|")) for x in re.split(r"(?<=[.!])\s+(?=[A-Z`])", line)) if len(s) > 8]
    got = account.call("POST", "/v1/rules/check", {"text": "\n\n".join(sentences)[:38_000]})
    good = [r["text"] + ("" if r["text"].endswith(".") else ".") for r in got.get("rules") or []]
    print(f"{len(good)} of {len(sentences)} sentences in {path.name} are rules as they stand." + (" The others stay advice for the agent; say one again with hx rules add." if len(good) < len(sentences) else ""))
    if not good:
        return 0
    print()
    show_understood(got)
    if yes or someone_there() and input("\nShall HX enforce them from now on? [y/N] ").strip().lower() in ("y", "yes"):
        return save_rules(f"{own_rules().rstrip()}\n\n## From {path.name}\n" .lstrip() + "\n".join(good) + "\n", True)
    return 0


def fail(text: str) -> int:
    tell(text)
    return 1


def cmd_guard(a: argparse.Namespace) -> int:
    what, wanted = (a.words[0] if a.words else "status"), a.words[1:]
    known = list(hook.places())
    if what not in ("on", "off", "status") or any(w not in known for w in wanted):
        return fail(f"hx guard on | off | status, and if you like one of: {', '.join(known)}")
    for agent in wanted or known:
        title, path, _ = hook.places()[agent]
        if what == "status":
            print(f"{title:12} " + ("guarded" if hook.guarded(agent) else "not guarded" if hook.used(agent) else "not on this machine"))
        elif wanted or what == "off" or hook.used(agent):
            print(hook.switch(agent, what == "on"))
    if what == "on":
        print("The safety pack and your own rules hold there now as well: hx rules show\nThese agents also know how rules are written. Ask one of them, for example: turn the conventions in our AGENTS.md into HX rules.")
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
        raise Wrong(f"There is no branch to compare with. Name one: hx check --base origin/main {out.stderr.strip()[-200:]}")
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
                    print(f"{name}: {why.split(' Do not look for')[0].replace(', and nobody is here to answer', '')}")
                for n in notes:
                    print(f"{name}: {n}")
    print(f"{len(changes)} files against {base}: " + ("all keep to the rules" if not wrong else f"{wrong} do not keep to the rules"))
    return 1 if wrong else 0


ARM = re.compile(r"(claude|codex)(/[\w.@-]+)?|strong")


def cmd_trial(a: argparse.Namespace) -> int:
    """past changes of this project, made once more by the small model alone, by HX and by what you use today"""
    import datetime

    from . import history, trial

    here = folder_of(a)
    for arm in a.with_ or []:
        if not ARM.fullmatch(arm):
            raise Wrong(f"HX does not know {arm!r}. --with takes claude, codex or strong, and a model if you like: claude/claude-opus-5-6")
    if a.since:
        try:
            datetime.date.fromisoformat(a.since)
        except ValueError:
            raise Wrong(f"{a.since!r} is no date. Write it like this: --since 2026-01-31") from None
    if a.changes is not None and a.changes < 1 or a.most_dollars <= 0 or a.minutes is not None and a.minutes <= 0:
        raise Wrong("--changes, --most-dollars and --minutes have to be larger than 0")
    if not bash():
        raise Wrong("HX needs bash and git on this machine.")
    s = Setup.read()
    if not s and not a.list:
        raise Wrong("There is no setup yet. Call hx setup first.")
    try:
        here = Path(history.git(here, "rev-parse", "--show-toplevel").strip())
    except history.NoTrial:
        raise Wrong("A trial needs the history of the project, and this folder is not in a git repository.") from None
    if not a.list:
        account.fresh(tell)
        trusted(here)
    home = here / ".hx" / "trial"
    with only_one(home):
        if a.again:
            trial.put_aside(home)
        t = trial.Trial(here, s, tell=lambda line: tell(f"  {line}"), packs=account.packs(s.allow, s.safety) if s else {}, trusted=trusts(here))
        try:
            t.begin(changes=a.changes, since=a.since, test=a.test, arms=a.with_, most=a.most_dollars, minutes=a.minutes, prepare=a.prepare)
            if not t.test:
                t.test = history.guessed(here) or (input("Which command runs the tests of this project? ").strip() if someone_there() else "")
                if not t.test:
                    raise Wrong('HX cannot tell how the tests of this project are run. Say it: hx trial --test "npm test"')
                t.state["options"]["test"] = t.test
            if not a.list:
                t.ready()
            tell(f"Looking for {t.many} past changes that the tests can judge. The tests run with: {t.test}")
            found = t.look()
            if a.list or not found:
                print("\n".join(f"{c.day}  {c.commit[:12]}  {c.lines:4} lines  {session.short(c.subject, 90)}" for c in found))
                tell(f"{len(found)} of {len(t.state['checked'])} commits can be examined. No model was asked.")
                return 0 if found else 1
            if len(found) < t.many:
                tell(f"There are only {len(found)} changes here that can be examined, not {t.many}.")
            if t.open() or any(c.commit not in t.state["written"] for c in found):
                tell(f"\n{t.plan()}")
                if not a.yes and not agreed("Begin?"):
                    tell("Nothing has run. " + ("" if someone_there() else "Say --yes if nobody is there to answer. "))
                    return 1
                t.requests()
                tell(f"\nThe requests stand in {home / 'requests.md'}. You can read and change them now.")
                if not a.yes and not agreed("Go on with them?"):
                    tell("The requests are kept. hx trial goes on from here.")
                    return 1
                t.run()
        except trial.Pause as exc:
            tell(f"\nThe trial stops here. {exc}\nWhat is finished is kept. To go on: hx trial")
            if any(home.glob("runs/*/*/result.json")):
                t.report()
                tell(f"So far: {home / 'trial.md'}")
            return 1
        except KeyboardInterrupt:
            tell("\nStopped. What is finished is kept, the run that was cut off begins anew. To go on: hx trial")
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
        print(f"So far {len(rows)} changed files in this project have a known fate. Learning begins to make sense with about ten.")
        return 0
    got = account.call("POST", "/v1/learn", {"cases": rows}, seconds=60)
    found = got.get("proposals") or []
    print(f"{len(rows)} changed files, {sum(r['bad'] for r in rows)} of them taken back or called bad. " + ("Nothing in them says beforehand which ones." if not found else ""))
    for p in found:
        rule = account.in_words(p, names)
        print(f"\n{rule}")
        if someone_there() and input("Keep this rule? [y/N] ").strip().lower() in ("y", "yes"):
            save_rules(f"{own_rules().rstrip()}\n\n{rule}".lstrip(), True)
    return 0


# ---------------------------------------------------------------------------------------------------------------------------------------- account
def freehand(*words: str) -> int:
    return engine_cli.main(list(words))


def cmd_login(a: argparse.Namespace) -> int:
    if a.words and a.words[0] not in ("hx", "sonnia"):  # a service that runs models: FreeHand has the sign-in
        service = a.words[0]
        if service in ("claude", "antigravity", "agy", "muse"):
            print(f"{service} has its own sign-in: {OFFERS['antigravity' if service == 'agy' else service].sign_in}")
            return 0
        return freehand("login", *([] if service == "chatgpt" else [service]))
    import webbrowser
    share = someone_there() and input("Show the names of your projects in the overview? Otherwise they appear as numbers. [y/N] ").strip().lower() in ("y", "yes")
    got = account.connect(tell, webbrowser.open if someone_there() and not a.no_browser else lambda _: None, share)
    print(f"Connected as {got.get('email', '')}, plan: {got.get('plan', 'free')}. What is sent, and what is not: https://hx.sonnia.ai/docs/privacy/")
    return 0


def cmd_account(a: argparse.Namespace) -> int:
    if not account.mine().get("key"):
        print("This machine is not connected to an account. HX works without one. To connect it: hx login")
        return 0
    me = account.call("GET", "/v1/me")
    print(f"{me.get('email', '')}, plan: {me.get('plan', 'free')}" + (f", team: {me['team']['name']} ({me['team']['role']})" if me.get("team") else "") + f"\n{account.address()}/app/")
    return 0


def cmd_logout(a: argparse.Namespace) -> int:
    if a.words and a.words[0] not in ("hx", "sonnia"):
        return freehand("logout", *([] if a.words[0] == "chatgpt" else [a.words[0]]))
    try:
        account.disconnect()
    except account.AccountError as exc:
        tell(f"The key could not be taken back on the server, do that at {account.address()}/app/. {exc}")
    print("This machine is not connected any more. Your own rules do not hold here now, the coding pack does.")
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
    q.add_argument("-p", "--print", action="store_true", help="one request without the screen; prints the answer")
    q.add_argument("-c", "--continue", dest="go_on", action="store_true", help="go on with the last conversation here; with -p from the last request")
    q.add_argument("--resume", nargs="?", const="", metavar="ID", help="go on with another conversation; with -p with a request that broke off")
    q.add_argument("--more", action="store_true", help="go on from the last request")
    q.add_argument("--undo", action="store_true", help="take the last change back")
    q.add_argument("--force", action="store_true", help="with --undo: also files that were changed since")
    q.add_argument("--list", action="store_true", help="what has been asked here")
    q.add_argument("--good", action="store_true", help="the last one turned out well")
    q.add_argument("--bad", metavar="WHY", help="the last one did not. This goes along with every further request")
    q.add_argument("--kind", choices=("question", "change", "job"), default="", help="what the request is. Otherwise HX finds out")
    q.add_argument("--full", action="store_true", help="print the whole answer to a question")
    q.add_argument("--show", action="store_true", help="show every command")
    q.add_argument("--alone", action="store_true", help="without the reviewer")
    q.add_argument("--hours", type=float, help="end after this time")
    q.add_argument("--note", default="", help="something the models should know")
    q.add_argument("--file", help="read the request from a file, - for the standard input")
    q = command("setup", cmd_setup, "which model does the work, and which one reviews it")
    for part, text in (("small", "the model that does the work"), ("reviewer", "the model that reviews it, or none")):
        q.add_argument(f"--{part}", metavar="WHICH", help=f"{text}: {', '.join(OFFERS)}, or ENGINE/MODEL:EFFORT")
        q.add_argument(f"--{part}-provider", metavar="NAME", help="with FreeHand: openai-chat, openai-responses or anthropic")
        q.add_argument(f"--{part}-base", metavar="URL", help="with FreeHand: the address of the service")
        q.add_argument(f"--{part}-key-env", metavar="NAME", help="with FreeHand: the environment variable that holds the key")
    q.add_argument("--allow", action="append", metavar="RULE", help="a question of the safety pack that is answered with yes from now on, for example push")
    q.add_argument("--ask", action="append", metavar="RULE", help="ask it again")
    q.add_argument("--hours", type=float, help="a request ends after this time")
    q.add_argument("--note", help="something that goes along with every request")
    q = command("rules", cmd_rules, "show, check FILE, edit, add \"SENTENCE\", from AGENTS.md, push FILE, sync", "WHAT")
    q.add_argument("--yes", action="store_true", help="do not ask")
    command("guard", cmd_guard, "on, off or status: the same rules in FreeHand, Claude Code, Codex and Antigravity", "WHAT")
    command("check", cmd_check, "do the changes of this branch keep to the rules?").add_argument("--base", help="the branch to compare with (origin/main)")
    q = command("trial", cmd_trial, "does a small model with HX do as well as what you use today? On past changes of this project")
    q.add_argument("--changes", type=int, metavar="N", help="so many past changes (10)")
    q.add_argument("--since", metavar="DATE", help="only changes from this day on, like 2026-01-31")
    q.add_argument("--test", metavar="COMMAND", help="what runs the tests, for example \"npm test\". {files} stands for the test files of a change. Otherwise HX finds out")
    q.add_argument("--prepare", metavar="COMMAND", help="what a fresh copy of the project needs before that, for example \"npm ci\". Otherwise node_modules and .venv are copied")
    q.add_argument("--with", dest="with_", action="append", metavar="WHAT", help="also what you use today: claude, codex or strong (the reviewer of your setup, alone)")
    q.add_argument("--most-dollars", type=float, default=10, metavar="N", help="this call ends once so much is spent, at list prices (10)")
    q.add_argument("--minutes", type=float, metavar="N", help="the time for one run (45)")
    q.add_argument("--list", action="store_true", help="only show which changes could be used. No model is asked")
    q.add_argument("--again", action="store_true", help="begin a new trial. The old one is kept beside it")
    q.add_argument("--yes", action="store_true", help="do not ask")
    command("learn", cmd_learn, "rules from what became of earlier changes in this project")
    command("login", cmd_login, "connect this machine to your account; or sign in to a model service: chatgpt, openai, anthropic", "SERVICE").add_argument("--no-browser", action="store_true")
    command("logout", cmd_logout, "disconnect this machine", "SERVICE")
    command("account", cmd_account, "who is connected")
    return p


def words_of(argv: list[str]) -> list[str]:
    """`hx fix the import` and `hx --undo` are requests, `hx setup` is a command. A sentence that begins with such a word is a request."""
    if argv[:1] in (["--version"], ["-h"], ["--help"]):
        return argv
    if argv and argv[0] in COMMANDS and not (argv[0] not in ("rules", "login", "logout", "guard") and len(argv) > 1 and not argv[1].startswith("-")):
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
    if argv in (["help"], ["help", "all"], ["-h"], ["--help"]):
        print(__doc__.strip() + (f"\n{ALL.rstrip()}" if argv[-1] == "all" else ""))
        return 0
    if shutil.which("bash") is None:
        tell("HX needs bash. On Windows use it in WSL.")
        return 2
    a = parser().parse_args(words_of(argv))
    try:
        return a.func(a)
    except (Wrong, SetupError, account.AccountError) as exc:
        tell(str(exc))
        return 2
    except BrokenPipeError:  # hx rules | head
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (OSError, UnicodeDecodeError) as exc:
        tell(f"HX cannot go on: {exc}")
        return 2
    except (KeyboardInterrupt, EOFError):
        tell("\nStopped.")
        return 130
