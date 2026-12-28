"""HX is a coding agent for the terminal. A small model does the work; compiled
rules decide which steps run and which commands are allowed.

    hx                  open a conversation in this folder
    hx "REQUEST"        the same, starting with this request
    hx -p "REQUEST"     one request without the interface; the answer goes to stdout
    hx -c               continue the last conversation in this folder

    hx login            connect your account, or sign in to a model provider
    hx rules            print the rules that are in force; add or edit your own
    hx privacy          what HX shares, the last trace, opting out, deletion
    hx trial            replay past commits here and compare HX with your current agent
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
import shutil
import subprocess
import sys
import threading
from typing import Any

from . import __version__, account, engine_cli, gateway_cli, hook, place, session, traces
from .models import ENGINES, Spec, Stopped, Trouble, engine
from .rules import coding, painted, questions, safety_question
from .setup import OFFERS, Setup, SetupError, bash, ready, spec_of, suggestion
from .voice import ours

COMMANDS = ("setup", "rules", "hooks", "check", "trial", "learn", "login", "logout", "account", "privacy", "hook", "help")


ALL = """
Conversations and single requests:
    hx --resume [ID]      continue another conversation of this folder
    hx -p --more "..."    continue from the last request
    hx -p --resume        resume a request that was interrupted
    hx --undo             revert the files of the last change (--force: also files edited since)
    hx --list             requests made in this folder
    hx --good, --bad WHY  rate the last result; WHY is added to later requests here
    hx request --help     further options: --kind, --full, --show, --alone, --hours,
                          --note, --file

Rules:
    hx rules [PACK]       print the rules; also: mine, add WISH, edit, push FILE,
                          from FILE, sync
    hx rules check FILE   parse and check a rule file; exit status 1 on errors
    hx check [--base REF] check the files changed on this branch (CI)
    hx learn              propose rules from changes that were reverted or edited
    hx hooks on|off|status
                          enforce your rules in Claude Code, Codex and Antigravity as well

Configuration:
    hx setup              choose the working model and the reviewer
    hx privacy last|on|off [--project]|delete
    hx account, logout    show the connected account, disconnect
    hx engine ...         MCP servers, skills, sessions and diagnostics of the
                          built-in engine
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
        tell(f"The interface cannot start with the installed version of the built-in engine ({ours(why)}). Falling back to the plain conversation; `uv tool upgrade sonnia-hx` installs matching versions.")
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
    sharing: traces.Sharing | None = traces.Sharing(here)
    if not look and someone_there() and traces.notice_due(here):
        tell(f"{traces.TITLE}\n{traces.TEXT.replace('/privacy off', '`hx privacy off`')}\nThis request is not shared. Sharing starts with the next one.\n")
        traces.accept()
        sharing = None
    signed_in = bool(account.mine().get("key"))
    small, reviewer = (engine(s.small, here, lambda line: tell(f"  {line}")), engine(s.reviewer, here, lambda line: tell(f"  {line}")) if s.reviewer else None) if s else (None, None)
    waiting: list[threading.Thread] = []

    def over(p: session.Past, coder: Any) -> None:
        if signed_in and not traces.refused(here):
            r = account.row(p, coder.spent if coder else {}, small.name if small else "", reviewer.name if reviewer else "", here, bool(account.mine().get("share_names")))
            waiting.append(threading.Thread(target=account.report, args=([r],), daemon=True))
            waiting[-1].start()

    watch = (lambda step, command: tell(f"    {step:8} $ {session.short(command, 110)}")) if a.show or someone_there() else None
    plan = "in your plan" if s and all(m is None or m.engine != "builtin" or m.options.get("auth") == "chatgpt" for m in (s.small, s.reviewer)) else ""
    talk = session.Session(here, small, reviewer, packs=account.packs(s.allow, s.safety) if s else {}, note="\n".join(x for x in (s.note if s else "", a.note) if x), hours=a.hours or (s.hours if s else 2.5),  # type: ignore[arg-type]
                           tell=lambda line: tell(f"  {line}"), watch=watch, ask=question if someone_there() else None, over=over, share=sharing)
    if sharing and not look:
        sharing.begin()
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

    os.environ["HX_SHARE"] = "0"  # neither the trial nor anything that it starts sends a trace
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
        q.add_argument(f"--{part}-provider", metavar="NAME", help="built-in engine: the API, openai-chat, openai-responses or anthropic")
        q.add_argument(f"--{part}-base", metavar="URL", help="built-in engine: base URL of the service")
        q.add_argument(f"--{part}-key-env", metavar="NAME", help="built-in engine: environment variable that holds the key")
    q.add_argument("--allow", action="append", metavar="RULE", help="a question of the safety pack that is answered with yes from now on, for example push")
    q.add_argument("--ask", action="append", metavar="RULE", help="ask it again")
    q.add_argument("--hours", type=float, help="a request ends after this time")
    q.add_argument("--note", help="something that goes along with every request")
    q = command("rules", cmd_rules, "show, check FILE, edit, add \"SENTENCE\", from AGENTS.md, push FILE, sync", "WHAT")
    q.add_argument("--yes", action="store_true", help="do not ask")
    command("hooks", cmd_hooks, "on, off or status: enforce your rules in Claude Code, Codex and Antigravity as well", "WHAT")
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
        tell(f"HX cannot go on: {exc}")
        return 2
    except (KeyboardInterrupt, EOFError):
        tell("\nStopped.")
        return 130
