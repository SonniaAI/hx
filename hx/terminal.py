"""HX as an agent in the terminal: FreeHand's own interface, with the rules in the conversation.

FreeHand draws the screen, reads the keys, keeps the session and takes files back. HX stands at one place: a message of yours does not go
to the model at once, but to `conduct`, which lets the rules decide about the steps (agent.py). The steps that you should see run in the
open conversation, the others in the background.
"""
from __future__ import annotations

import contextlib
from datetime import datetime
import filecmp
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Iterator

from freehand import session as fh, ui
from freehand.runtime import compaction
from freehand.runtime.agent import Agent, Cancelled
from freehand.snapshots import SnapshotError
from rich.console import Group
from rich.table import Table
from rich.text import Text

from . import __version__, account, editor, hook, place, stay, traces, wishes
from .agent import STEPS, Coder
from .engine import Fact
from .marks import NoMark, link_above
from .models import ENGINES, Engine, FreeHand, Job, Spec, Stopped, Trouble, Used, _worker, engine, known
from .rules import coding, painted
from .session import NOTICED, Past, Session, dollars, price, short, unreviewed
from .setup import MINIMUM, OFFERS, RECOMMENDED, Setup, SetupError, as_reviewer, assignment, level, options, ready, spec_of
from .voice import dress, of_library, ours, ours_in
from .words import an

COMMANDS = {
    "/rules": "the rules in force here (/rules push searches); /rules add WISH, /rules edit",
    "/why": "the latest decisions of the rules and their reasons",
    "/reviewer": "select the reviewer, or disable the review",
    "/review": "have the reviewer read the last change, if the rules took it for a small edit",
    "/all": "the complete findings behind the last answer",
    "/compact": "condense the earlier part of a long conversation into a summary",
    "/good": "rate the last result as good",
    "/bad": "rate it as bad: /bad WHY. The reason is added to the context of later requests",
    "/trial": "compare HX with other agents on past commits of this repository",
    "/privacy": "what HX shares, the last trace, opting out, deletion",
    "/account": "the connected account and its rules",
}
QUIET = {"/hooks", "/guard", "/models"}  # they work, and the menu does not show them
WHILE_BUSY = {"/rules", "/why", "/all", "/account", "/privacy"}
FRONT = ("work", "answer", "explain", "complete", "stay")  # the steps that run in the open conversation
LONG = 25  # words: a message as long as this is a request of its own, also in an open conversation
GO_ON = {"go on", "continue", "go on please", "please go on", "please continue", "carry on"}
CODE = re.compile(r"`[^`]+`|\b[\w/-]+\.[a-z]{1,5}\b|\b\w+\(\)|\b[a-z0-9]+_\w+\b|\b[a-z]+[A-Z]\w+\b")
LAST = 20_000  # tokens: up to this size /compact leaves the last exchange as it is, otherwise only its answer
ADDED = "\n\n# What the user has added while the work was under way. Where it differs from the words above, it counts"
ERRAND = re.compile(r"\s*(please\s+)?(git|commit|push|pull|stage|stash)\b", re.I)
OPEN = ("the request now", "# The request now\n\n")

# What HX relies on in FreeHand: the parameters that it passes or gets, in their order. FreeHand may add others behind them.
NEEDS: list[tuple[Any, str, str]] = [
    (ui.Interactive, "__init__", "session_dir cwd"), (ui.Interactive, "open", "session_dir cwd"), (ui.Interactive, "send", "text images"), (ui.Interactive, "handle", "text"),
    (ui.Interactive, "command", "text"), (ui.Interactive, "menu_commands", "skills"), (ui.Interactive, "observe", "kind data"), (ui.Interactive, "interrupt", ""), (ui.Interactive, "undo", ""),
    (ui.Interactive, "help", ""), (ui.Interactive, "login", ""), (ui.Interactive, "print_banner", "c"), (ui.Interactive, "footer_parts", ""), (ui.Interactive, "replay", "resumed every"), (ui.Interactive, "fork", ""), (ui.Interactive, "goodbye", ""),
    (ui.Interactive, "select", "title rows initial subtitle filterable"), (ui.Interactive, "wait", "label work"), (ui.Interactive, "say", "text style_"), (ui.Interactive, "set_config", "key value"),
    (ui.Interactive, "set_session_config", "key value"), (ui.Interactive, "refresh", ""), (ui.Interactive, "run", ""), (ui.Interactive, "resume", ""), (ui.Interactive, "start_over", ""), (ui.Interactive, "forget_inputs", ""), (ui, "session_rows", "found"), (ui.tui.InputArea, "_open_question", "request"), (ui.tui.InputArea, "_pending_questions", ""), (ui.Renderer, "replay", "entry"), (ui.Renderer, "doing", ""), (ui.Renderer, "notice", "text style_"),
    (ui.Renderer, "close_turn", "text"), (ui.Renderer, "end_group", ""), (ui.export, "timeline", "d"), (ui.tui, "duration", "seconds"),
    (ui.Renderer, "info", "renderable"), (ui.Renderer, "reply", "text"), (ui.Renderer, "command", "text"), (ui.Renderer, "user", "text"), (ui.Renderer, "__call__", "kind data"), (ui.Md, "__init__", "text"),
    (ui.questions.Questions, "__call__", "args check_cancel"), (Agent, "submit", "text images clear_cancel on_cancel"), (Agent, "load_prompt", ""), (Agent, "take_inbox", ""), (Agent, "take_pending", "limit"), (Agent, "steered", "texts"), (Agent, "save_transcript", ""),
    (Agent, "compact_context", "force"), (compaction, "user_start", "item"), (compaction, "estimate", "value"), (compaction, "context_tokens", "agent"), (Agent, "_append_user", "text"), (Agent, "journal", "kind"), (Agent, "_check_cancel", ""), (Agent, "tool_bash", "args k"), (fh, "create", "cwd interactive overrides"), (fh, "for_cwd", "cwd"), (fh, "find", "prefix"),
    (fh, "context_block", "cwd"), (fh, "set_title", "d title"), (ui, "said_item", "provider text"), (ui, "short_path", "p"), (ui.Interactive, "secret", "title subtitle"), (ui.Interactive, "ask", "title subtitle default"), (ui.Interactive, "notify", "elapsed status"), (fh, "export_markdown", "d")]
FIELDS = ("agent", "renderer", "questions", "queued", "queue_lock", "fresh", "busy", "stopping", "cwd", "dir", "overrides", "resumed", "c")


def misfit() -> str:
    """what is missing in the FreeHand that is installed, or nothing"""
    for owner, name, wanted in NEEDS:
        f = getattr(owner, name, None)
        if f is None:
            return f"{owner.__name__}.{name} is gone"
        has = [p for p in inspect.signature(f).parameters if p != "self"]
        if any(w not in has for w in wanted.split()):
            return f"{owner.__name__}.{name} takes {', '.join(has) or 'nothing'}"
    return ""


def straight(text: str, talked: bool) -> bool:
    """Does a message go straight to the model, without the form and the three runs? What can be known without asking a model decides: is there a
    conversation that it can go on from, how long is it, does it ask about code by name. If files change on the way, a reviewer reads them as always."""
    words = text.split()
    if len(words) <= 3 and not CODE.search(text) and "?" not in text:
        return True  # hello, thanks, go on
    if ERRAND.match(text) and len(words) < LONG:
        return True  # nothing to prove and nothing to plan
    if not talked or len(words) >= LONG:
        return False
    # A follow-up that mentions code can still be a question ("Where is it
    # set in a.py?"). Do not silently turn it into permission to edit.
    return not ("?" in text and CODE.search(text))


FACTS = {"request.kind": "the request is {}", "request.given": "you have said that it is {}", "reviewer": "a reviewer is set up", "files.changed": "files have changed", "did": "done so far: {}", "part.done": "the part {} is done",
         "remarks_that_count": "{} remarks count", "folder.versioned": "the folder is under version control", "request.wants": "the form says: it wants {}", "command.runs": "the command runs `{}`", "command.names": "the command names `{}`",
         "file.path": "the file {}", "file": "the file {}", "branch": "the branch is {}", "changed": "{} was changed", "time_short": "the time is nearly up"}


def in_words(f: list[Any]) -> str:
    said, f = FACTS.get(str(f[0])), [f[0], an(str(f[1]))] if f[0] in ("request.kind", "request.given") else f
    return said.format(short(str(f[-1]), 80)) if said else short(" ".join(str(x) for x in f), 90)


class Front(_worker()):  # type: ignore[misc]
    """The agent of the open conversation. A message of yours goes to `conduct`; while a step of HX is under way, its words go to the model."""

    conduct: Callable[..., tuple[str, str]] | None = None
    given: Any = None  # your images, for the first step
    on_cancel: Any = None
    added: Callable[[str], None] | None = None  # hears what you typed meanwhile, once the model has got it

    def steered(self, texts: list[str]) -> None:
        super().steered(texts)
        self._heard(texts)

    def take_pending(self, limit: int | None = None) -> list[tuple[str, list[dict[str, Any]]]]:
        got = super().take_pending(limit)
        self._heard([text for text, _ in got])
        return got

    def _heard(self, texts: list[str]) -> None:
        if self.job is not None and self.added is not None:  # after a step, what is left is the next message and not a part of this one
            for text in texts:
                self.added(text)

    def submit(self, text: Any, images: Any = None, clear_cancel: bool = True, on_cancel: Any = None, *, interactive: bool = True) -> tuple[str, str]:
        if self.job is None and self.conduct is not None:
            return self.conduct(text, images, on_cancel)
        images, self.given = self.given, None
        return super().submit(text, images, clear_cancel=False, on_cancel=self.on_cancel)


class Here(Engine):
    """The small model, as `Coder` sees it: what you should see runs in the open conversation, the rest as always."""

    def __init__(self, screen: "Terminal", inner: Engine) -> None:
        super().__init__(inner.spec, inner.folder, inner.tell)
        self.screen, self.inner, self.sees_commands = screen, inner, inner.sees_commands

    def harder(self) -> None:
        self.inner.harder()

    def stop(self) -> None:
        self.inner.stop()

    def ask(self, system: str, question: str, effort: str | None = None, seconds: int = 1500) -> tuple[str | None, Used]:
        try:
            return self.inner.ask(system, question, effort, seconds)
        finally:
            self.name, self.trouble = self.inner.name, self.inner.trouble

    def work(self, job: Job) -> tuple[str, Used]:
        try:
            return super().work(job) if job.step in FRONT else self.inner.work(job)
        except Cancelled:
            raise KeyboardInterrupt from None
        finally:
            self.name = self.inner.name

    def _begin(self, job: Job) -> Callable[[str], tuple[str, Used]]:
        return self.screen.front(self.inner, job)


def local_file(folder: Path, name: str) -> bool:
    """Back up and compare ordinary project files, never the targets of restored links."""
    path = folder / name
    return not link_above(folder, name) and not path.is_symlink() and path.is_file()


class Talk(Session):
    """The requests of the open conversation."""

    screen: "Terminal"

    def _coder(self, p: Past, before: str = "", created: list[str] | None = None) -> Coder:
        coder = super()._coder(p, before, created)
        self.screen.coder, coder.announce = coder, self.screen.announce  # type: ignore[method-assign]
        self.screen.keep()  # now, so that "go on" finds the request if this process is killed
        return coder


class Form:
    """Keeps the hand-in of a job, which is JSON, off the screen. What stands around it goes through."""

    def __init__(self) -> None:
        self.line, self.held, self.inside = "", "", ""

    def feed(self, text: str) -> str:
        self.line += text
        out = ""
        while "\n" in self.line:
            line, _, self.line = self.line.partition("\n")
            out += self._take(line + "\n")
        return out

    def _take(self, line: str) -> str:
        if self.inside:
            self.held += line
            return self.end(False) if self.inside == "```" and line.strip() == "```" else ""
        if line.lstrip().startswith("```") or line.startswith("{"):
            self.inside, self.held = "```" if "```" in line else "{", line
            return ""
        return line

    def end(self, last: bool = True) -> str:
        held, line = self.held, self.line if last else ""
        self.held = self.inside = ""
        if last:
            self.line = ""
        return line if '"requirements"' in held + line and not held else "" if '"requirements"' in held else held + line


class Terminal(ui.Interactive):
    def __init__(self, session_dir: Path, cwd: Path, setup: Setup | None, **more: Any) -> None:
        self.setup, self.known = setup, account
        self.coder: Coder | None = None
        self.run_there: object | None = None  # the run of another maker's program that is under way
        self.decided = 0  # decisions of hooks that have been shown
        self.small: Engine | None = None
        self.reviewer: Engine | None = None
        self.workers: dict[str, Engine] = {}
        self.block, self.now, self.form = False, "", None
        self.asking_lock, self.later, self.speakers = threading.Lock(), [], set()
        self.alone = False  # in a step in which no model writes to the screen
        self.kept: dict[str, Any] = {}
        self.copied: dict[str, Any] = {}  # what HX knows of the conversation that /fork is copying
        self.offered: set[str] = set()  # rules that were offered in this conversation
        self.said_first = ""  # one line in the banner: the selected models, or why this is a new conversation
        super().__init__(session_dir, cwd, **more)

    # the session

    def open(self, session_dir: Path, *, cwd: Path | None = None) -> None:
        apart(session_dir)
        if self.copied:
            place.write(session_dir / "hx.json", self.copied)
        super().open(session_dir, cwd=cwd)
        a = self.agent
        a.__class__ = Front
        a.job, a.conduct = None, self.conduct
        before, after = a.pre_bash_hook, a.post_bash_hook

        def look(command: str) -> str | None:
            os.environ["HX_HERE"] = "1"  # `hx hooks on freehand` stands in its settings as well, and would ask you a second time
            try:
                return before(command) if before else None
            finally:
                os.environ.pop("HX_HERE", None)

        def heard(command: str, code: int, seconds: float) -> None:
            a.code = code
            if after:
                after(command, code, seconds)

        a.pre_bash_hook, a.post_bash_hook = look, heard
        self.titling = True  # HX names a conversation after its first request, without a model
        self.kept = {"requests": [], "sent": [], "outside": {}} | place.read(self.dir / "hx.json")
        if self.setup and self.kept.get("small"):
            self.setup.small = Setup._spec(self.kept["small"], "small")
        self.talk = Talk(self.cwd, None, tell=self.told, ask=self.may, watch=self.watched, share=traces.Sharing(self.cwd))  # type: ignore[arg-type]
        self.talk.screen = self
        self.talk.here = [self.talk.home / n for n in self.kept["requests"] if (self.talk.home / n).is_dir()]
        self.killed()
        r = self.renderer
        if not hasattr(r, "of_freehand"):
            r.of_freehand = (r.replay, r.doing)
            r.replay = self.replayed
            r.doing = lambda: self.now or r.of_freehand[1]()
            info, notice = r.info, r.notice
            r.info = lambda x, *a, **k: info(ours_in(x) if of_library() else x, *a, **k)
            r.notice = lambda text, *a, **k: notice(ours(text) if of_library() else text, *a, **k)

    def keep(self) -> None:
        s = self.setup
        self.kept["requests"] = [p.name for p in self.talk.here]
        if s:
            self.kept["small"] = {"engine": s.small.engine, "model": s.small.model, "effort": s.small.effort, "options": s.small.options}
        place.write(self.dir / "hx.json", self.kept)

    def killed(self) -> None:
        """A process that was killed has not written that its last request ended. Without that the request looks completed."""
        from .cli import Wrong, only_one

        last = Past(self.talk.here[-1]) if self.talk.here else None
        if last and last["status"] == "running":
            with contextlib.suppress(Wrong), only_one(self.cwd / ".hx"):  # Wrong: another process works on it
                self.agent.journal("interrupt")
                last.put(status="broken off")

    def replayed(self, e: dict[str, Any]) -> None:
        """a step of an earlier conversation, as it looked live: what HX has sent does not stand there as if you had typed it"""
        show = self.renderer.of_freehand[0]
        if e.get("kind") == "user":
            sent = next((s for s in self.kept["sent"] if str(e.get("text", "")).startswith(s["head"])), None)
            if sent and sent["line"]:
                return self.renderer.notice(sent["line"])
            return show(e | {"text": sent["show"]} if sent else e)
        if e.get("kind") == "assistant" and '"requirements"' in str(e.get("text")):
            e = e | {"text": stay.form_of(e["text"])[1] or "Handed in."}
        show(e)

    # a message of yours

    def send(self, text: str, images: Any = None) -> bool:
        self.block, self.fresh = self.block or self.fresh, False  # the first step takes the description of the folder along
        try:
            return super().send(text, images)
        finally:
            self.now, self.form = "", None
            self._wait_snapshot()  # a turn that was stopped has an end as well: without it, no other conversation in this folder could undo anything
            self.finish_snapshot()

    def conduct(self, text: str, images: Any, on_cancel: Any) -> tuple[str, str]:
        from .cli import Busy, Wrong, only_one

        s = self.setup
        if s is None:
            return "error", "No model is configured. /model lists what is available."
        self.speakers = {threading.current_thread()}
        self.small, self.reviewer = Here(self, engine(s.small, self.cwd, self.told)), engine(s.reviewer, self.cwd, self.told) if s.reviewer else None
        t = self.talk
        t.small, t.reviewer, t.note, t.hours, t.packs = self.small, self.reviewer, s.note, s.hours, account.packs(s.allow, s.safety)
        t.workers = self.workers = {k: Here(self, engine(m, self.cwd, self.told)) for k, m in s.workers.items()}
        t.over = self.over
        a = self.agent
        a.added = self.added
        a.given, a.on_cancel, self.front_stopped = images, lambda: (setattr(self, "front_stopped", True), on_cancel and on_cancel()), False
        self.request, self.straight = text, bool(images) or straight(text, bool(t.here))
        if not t.here and text.strip().lower().rstrip(".!") in GO_ON:  # a model that is told only this looks for work of its own
            return "error", "There is nothing to continue: no request has been started in this conversation. Send the request itself, or open an earlier conversation with /resume."
        last = (t.past() or [None])[-1]
        self.listen(text)
        started = time.time()
        try:
            with only_one(self.cwd / ".hx"):
                if text == "/review":
                    if (got := t.review()) is None:
                        return "error", "There is no change without a review in this folder."
                else:
                    got = t.resume() if t.here and last and last.at == t.here[-1] and text.strip().lower().rstrip(".!") in GO_ON else None
                p, done = got or t.ask(text, "" if not self.straight else "operation" if ERRAND.match(text) and not images else "change")
                # Classification, parallel steps and review are absent from the visible model journal.
                # A continuation or /review has its own interval even when it reuses the same request.
                self.kept.setdefault("intervals", []).append([started, time.time()])
        except (KeyboardInterrupt, Stopped, Cancelled):
            if not self.front_stopped and on_cancel:
                on_cancel()
            raise Cancelled() from None
        except Busy as exc:
            return "error", f"{exc} Then send your message again: ↑ brings it back. Nothing of it has been started."
        except (Trouble, Wrong, SetupError, RuntimeError) as exc:
            if self.stopping:
                raise Cancelled() from None
            return "error", f"{str(exc).rstrip('.')}. Enter “go on” to continue from the last completed step."
        finally:
            self.flush()
            if not self.kept.get("titled") and t.here:
                self.kept["titled"] = True
                fh.set_title(self.dir, short(text, 60))
            self.keep()
        if any(s["step"] == "know" and s.get("knew") for s in done.steps):  # no model has written this to the screen
            self.kept["aside"] = True
            self.keep()
            self.flush()
            self.renderer.info(ui.Md(done.text))
        self.closing(p, done)
        return "replied", done.short or done.text

    def added(self, text: str) -> None:
        """What you say while the model works belongs to the request: a reviewer who does not know it takes it back."""
        if self.coder is not None and text.strip():
            self.coder.request += f"{'' if ADDED in self.coder.request else ADDED}\n\n{text.strip()}"
            p = Past(self.coder.home)
            p.put(added="\n\n".join(x for x in (p["added"], text.strip()) if x))

    # a standing preference in a request becomes the offer of a rule

    def listen(self, text: str) -> None:
        """beside the request; the offer waits for the answer"""
        s = self.setup
        if s is not None and wishes.maybe(text):
            threading.Thread(target=self.offering, args=(text, engine(s.small, self.cwd, lambda _: None)), daemon=True, name="hx-wishes").start()

    def offering(self, text: str, model: Engine) -> None:
        try:
            o = wishes.find(text, lambda: model, self.cwd)
            while self.busy:
                time.sleep(0.1)
            if o is not None and (o.rule or o.said) not in self.offered:
                self.offered.add(o.rule or o.said)
                self.offer(o)
        except Exception:  # noqa: BLE001  an offer is not worth an error
            pass

    def offer(self, o: wishes.Offer) -> None:
        if not o.rule or not wishes.pro():
            self.talk.note_down(" ".join(x for x in o.rule.splitlines() if not x.startswith("#")) or o.said)
            return self.say("Noted for later requests in this project: " + short(o.said, 200) + ("\nThe model is told; nothing enforces it. On the Pro plan HX compiles this into a rule and enforces it." if o.rule else
                            "\nThe grammar of rules cannot express it, so the model is told and nothing enforces it." if o.why == "no rule" else "\nThe model is told; nothing enforces it. /rules add checks it on the server and makes it a rule (Pro)."), "dim")
        self.show_rule(o.rule, o.got)
        keep, edit, later = "Keep as a rule", "Edit", "Not now"

        def check() -> None:
            if self.busy:  # a new request: its own questions must not find this one in their place
                raise Cancelled()

        with self.asking_lock:
            threading.Thread(target=self.unfold, daemon=True).start()
            title = "Keep this preference as a rule for every later request?"
            try:
                got = json.loads(self.questions({"questions": [{"title": title, "options": [keep, edit, later]}], "wait": True}, check))
            except Cancelled:
                with self.questions.lock:
                    for key in [k for k, q in self.questions.pending.items() if q["questions"][0]["title"] == title]:
                        del self.questions.pending[key]
                    self.questions.changed()
                return
        answer = (got.get("answers") or [{}])[0].get("answer", "")
        if answer == keep:
            self.keep_rule(o.rule)
        elif answer == edit:
            self.into_input(f"/rules add {o.rule}")
        elif answer and answer != later:
            self.handle(answer)

    def show_rule(self, rule: str, got: dict[str, Any]) -> None:
        """the rule in colours, and how HX has understood it"""
        out = Text.from_ansi(painted(rule.strip(), got.get("marks") or []))
        for r in got.get("rules") or []:
            out.append(f"\n\nHX understands: {r.get('reads', '')}", "dim")
            if r.get("example") and r.get("kind") in ("lock", "ask", "remind", "swap"):
                out.append(f"\nApplies for example to: {' '.join(r['example'])}", "dim")
        self.renderer.info(out)

    def keep_rule(self, rule: str) -> None:
        try:
            text = wishes.joined(wishes.own(), rule)
            got = wishes.check(text)  # together with the others
            if not got.get("ok"):
                return self.say(f"The rule does not fit your other rules, so nothing was saved.\n{wishes.mistakes(got)}", "err")
            wishes.save(text)
        except account.AccountError as exc:
            return self.say(f"The rule was not saved. {exc}", "err")
        self.say("Saved. The rule is in force from the next request on. /rules shows it, /rules edit changes it.", "dim")

    def into_input(self, text: str) -> None:
        if self.prompt is not None and self.prompt.app.is_running:
            self.prompt.give_back(text)
        else:
            self.prefill = text

    def add_rule(self, wish: str) -> None:
        s = self.setup
        if not wish:
            return self.say("/rules add WISH, for example: /rules add ask me before anything under migrations is changed")
        if s is None:
            return self.say("No model is configured. /model lists what is available.", "err")
        try:
            done, got = self.wait("Writing and checking the rule", lambda: wishes.phrase(wish, lambda: engine(s.reviewer or s.small, self.cwd, lambda _: None)))
        except wishes.NoRule as exc:
            return self.say(str(exc), "err")
        if not done:
            return None
        self.show_rule(*got)
        if not wishes.pro():
            if self.select("Your own rules are part of the Pro plan", [("Keep it as a note", "the model is told in every later request here; nothing enforces it"), ("Leave it", "")], filterable=False) == 0:
                self.talk.note_down(" ".join(x for x in got[0].splitlines() if not x.startswith("#")))
                self.say("Noted.", "dim")
            return None
        n = self.select("Keep it as a rule?", [("Keep as a rule", ""), ("Edit", "back into the input"), ("Not now", "")], filterable=False)
        if n == 0:
            self.keep_rule(got[0])
        elif n == 1:
            self.prefill = f"/rules add {got[0].strip()}"

    def edit_rules(self) -> None:
        """your own rules in $EDITOR. Only what the parser accepts is saved; mistakes are corrected once"""
        if not wishes.pro():
            return self.say("Your own rules are part of the Pro plan. /account shows how to connect an account.")
        if not (words := editor.command()):
            return self.say(editor.MISSING, "err")
        path, old, s = place.home() / "my.rules", wishes.own(), self.setup
        place.write(path, old or wishes.TEMPLATE)
        while True:
            error = editor.edit(path, words)
            if self.log is not None:  # the editor may have left the alternate screen
                sys.stdout.write("\x1b[?1049h")
                sys.stdout.flush()
            if error:
                return self.say(error, "err")
            text = path.read_text(encoding="utf-8")
            if text == old:
                return self.say("The rules are unchanged.", "dim")
            done, got = self.wait("Checking the rules", lambda: wishes.checked(text, engine(s.reviewer or s.small, self.cwd, lambda _: None) if s else None))
            if not done:
                return self.say("Nothing was saved.", "dim")
            better, result = got
            if not result.get("ok"):
                self.say(f"The rules contain errors, so nothing was saved.\n{wishes.mistakes(result)}", "err")
                if self.select("Open the file again?", [("Open it", ""), ("Discard the changes", "")], filterable=False) != 0:
                    return None
                continue
            self.show_rule(better, result)
            n = self.select("Save these rules?" if better == text else "The parser rejected part of this; the text above is the corrected version. Save it?", [("Save", ""), ("Edit again", ""), ("Discard the changes", "")], filterable=False)
            if n == 1:
                place.write(path, better)
                continue
            if n != 0:
                return self.say("Nothing was saved.", "dim")
            wishes.save(better)
            return self.say("Saved. The rules are in force from the next request on.", "dim")

    def closing(self, p: Past, done: Any) -> None:
        """the lines under an answer"""
        say = self.renderer.notice
        if p["files"]:
            say(f"Changed: {', '.join(p['files'][:8])}{' …' if len(p['files']) > 8 else ''}. " + ("Committed during this request." if p["committed"] else "Not committed. /undo reverts it."))
        if notice := p.outside_notice():
            say(notice, "warn")
        if done.unread:
            say(f"{done.unread} /review asks again.", "warn")
        if done.unseen:
            say(done.unseen, "warn")
        if done.unresolved:
            say(f"{done.unresolved} Enter “go on” to continue with that.", "warn")
        if why := unreviewed(p, done, self.reviewer):
            say(why + (f" /review has {self.setup.reviewer.model} read it." if done.kind == "change" and self.setup and self.setup.reviewer else ""))
        if done.noticed:
            say(NOTICED + "".join(f"\n  • {short(x, 240)}" for x in done.noticed[:4]))
        if done.unproven:
            say(done.unproven, "warn")
        if len(done.text) > len(done.short or done.text) + 200:
            say("/all shows the complete findings, including names, values and experiments.")
            self.agent.notes.append(f"[harness] Two other runs have collected names and values and tried things out for this question. All of it stands in {p.at / 'answer.md'}.")

    def over(self, p: Past, coder: Any) -> None:
        """tells your account, if there is one, in the background"""
        if account.mine().get("key") and traces.permitted(p, self.cwd):
            row = account.row(p, coder.spent if coder else {}, self.small.name if self.small else "", self.reviewer.name if self.reviewer else "", self.cwd, bool(account.mine().get("share_names")))
            threading.Thread(target=account.report, args=(row, self.cwd, p["consent"]), daemon=True).start()

        # A turn can have an external effect but no project diff. Tie its warning
        # to the exact checkpoint, not the most recent request with local files.
        if coder and (coder.outside_links or coder.kind == "question"):
            self._wait_snapshot()
            if not self.snaps.disabled and (entries := self.snaps.entries()):
                turn = entries[-1]["commit"]
                if coder.outside_links:
                    self.kept.setdefault("link_notices", {})[turn] = p.outside_notice()
                if coder.kind == "question":
                    self.kept.setdefault("question_turns", {})[turn] = True

        if coder and self.straight and not p["files"] and not p["outside_links"] and p["kind"] == "change":
            p.put(kind="talk")

    # the steps of HX

    def announce(self, steps: list[tuple[str, ...]], kind: str) -> None:
        """one line for a step: what it does, and which rule wants it"""
        if self.stopping:
            raise KeyboardInterrupt
        self.flush()
        assert self.coder is not None
        step, rule = steps[0][0], self.coder.rule_of(steps[0])[0]
        self.alone = step in ("classify", "know", "join", "review")
        who = self.reviewer.name if self.reviewer else ""
        line, self.now = {
            "classify": ("", "Reading the request"),
            "know": (f"Question: needs nothing from the project, so {who} gives one reply", f"{who} is answering"),
            "answer": ("Question: one run looks it up", ""),
            "part": ("Question: this run explains, two more collect names and values and run experiments", ""),
            "join": ("", "Joining the three parts"),
            "work": ("" if self.straight else an(kind).capitalize(), ""),
            "review": (f"{who} reads the change once", f"{who} is reading the change"),
            "complete": ("The small model resolves the findings", ""),
            "stay": ("Job: continues until a command has verified every requirement", "")}[step]
        if step == "complete":
            for p in self.coder.kept:
                self.renderer.notice(f"• {short(p['point'], 400)}", "")
        if line:
            self.renderer.notice(f"{line} · rule “{rule}”")
        self.refresh()

    def told(self, line: str) -> None:
        """what HX says on the way. A run in the background waits with it until nobody is writing"""
        if line.strip() == "job: second pair of eyes" and self.reviewer:
            line = f"{self.reviewer.name} checks for missing requirements"
        if line.strip() == "job: completing" and self.coder:
            line = "\n".join([*(f"• {short(p['point'], 400)}" for p in self.coder.counted), "The small model resolves the findings"])
        if self.alone or threading.current_thread() in self.speakers:
            self.renderer.notice(line.strip(), "warn" if line.startswith(("refused", "The ")) else "dim")
        else:
            self.later.append(line)

    def flush(self) -> None:
        while self.later:
            self.renderer.notice(self.later.pop(0).strip())

    def watched(self, step: str, command: str) -> None:
        """a command of another maker's program. FreeHand shows its own"""
        if step in FRONT and not isinstance(self.small.inner, FreeHand):  # type: ignore[union-attr]
            self.renderer("tool_start", {"name": "bash", "args": {"command": command}})
            if not getattr(self.small.inner, "tells_ends", False):  # type: ignore[union-attr]
                self.renderer("tool_end", {"name": "bash", "args": {"command": command}, "result": "[exit 0, no outcome reported]"})

    def ended(self, command: str, out: str, wrong: bool) -> None:
        """how a command of another maker's program ended, and what a rule has said to it over there"""
        code = re.match(r"(?:Error: )?Exit code (\d+)\n?", out) if wrong else None
        self.renderer("tool_end", {"name": "bash", "args": {"command": command}, "result": f"{out[code.end():]}\n[exit {code[1]}]" if code else out.replace("\n[", "\n [") if wrong else f"{out}\n[exit 0]"})
        found = self.coder.guard.decisions() if self.coder and self.coder.guard else []
        for d in found[self.decided:]:
            if d["outcome"] == "refused" or d["outcome"].startswith("refused, nobody"):
                self.told(f"refused by the rule “{d['rule']}”")
            elif d["outcome"] == "reminded":
                self.told(f"reminded by the rule “{d['rule']}”")
            elif d["outcome"].startswith("changed to: "):
                self.told(f"changed by the rule “{d['rule']}”: {' '.join(d['outcome'][12:].split())[:120]}")
        self.decided = len(found)

    def may_there(self, what: str, say: str, pack: str = "", rule: str = "") -> bool:
        """a question from a hook. It comes from a thread that only waits for questions"""
        self.speakers.add(threading.current_thread())
        run = self.run_there

        def check() -> None:  # the next message may begin before this thread has seen that the last one was stopped
            if self.run_there is not run or self.stopping:
                raise Cancelled()

        try:
            return self.may(what, say, pack, rule, check)
        except (KeyboardInterrupt, Stopped, Cancelled):
            return False

    def observe(self, kind: str, data: dict[str, Any]) -> None:
        if self.form is not None and kind == "stream":
            what, delta = data.get("event"), "response.output_text.delta"
            if what == delta:
                data = data | {"data": data["data"] | {"delta": self.form.feed(data["data"].get("delta", ""))}}
            elif what in ("response.output_item.done", "response.completed") and (rest := self.form.end()):
                super().observe("stream", {"event": delta, "data": {"delta": rest}})
        super().observe(kind, data)

    def front(self, inner: Engine, job: Job) -> Callable[[str], tuple[str, Used]]:
        """A step in the open conversation: say(text) -> (reply, what it cost)"""
        self.speakers.add(threading.current_thread())
        a, free = self.agent, isinstance(inner, FreeHand)
        talked = bool(a.items) if free else bool(self.kept["outside"].get(inner.spec.engine))
        said = [0]
        self.form = Form() if job.step == "stay" else None
        if job.on_reply and job.step == "stay":
            job.on_reply = self.table(job.on_reply)
        if free:
            (self.dir / "prompt.md").write_text(job.system, encoding="utf-8")
            a.load_prompt()
            (job.home / "session.txt").write_text(f"{self.dir.name}\nTo inspect or continue it: hx --resume {self.dir.name}\n", encoding="utf-8")
        else:
            job.session, job.ended, job.asks = self.kept["outside"].get(inner.spec.engine, ""), self.ended, self.may_there
            self.decided = len(job.guard.decisions()) if job.guard else 0
            outside = inner._begin(job)

        def say(text: str) -> tuple[str, Used]:
            said[0] += 1
            begins = said[0] == 1
            yours = begins and job.step != "complete"  # your words, and not a message of HX
            if yours and talked and self.coder and self.coder.before and not self.kept.pop("aside", False):  # an answer of the reviewer is not in its conversation
                text = text.replace(f"{self.coder.before}\n\n{OPEN[1]}", "", 1)  # the model has this conversation before it
            if not (yours and text == self.request):
                line = "" if yours else "HX: complete the work" if begins else "HX: go on with the job" if job.step == "stay" else "HX: what is left open"
                self.kept["sent"].append({"head": text[:160], "line": line, "show": self.request})
            if free:
                if inner.effort:
                    inner._think(a, inner.effort)
                text, self.block = (fh.context_block(self.cwd, project=self.trusted()) if self.block else "") + text, False
                a.job = job
                try:
                    return inner._submit(a, text, job.left())
                finally:
                    a.job = None
            with self.queue_lock:  # what you have typed meanwhile
                more = a.take_inbox()
                self.queued.clear()
            for m in more:
                self.renderer.user(m)
                self.added(m)
            a._append_user(text)
            a.journal("user", text=text)
            self.renderer("model_call", {})
            self.run_there = object()
            try:
                reply, used = outside("\n\n".join([text, *more]))
            finally:
                self.run_there = None
            self.kept["outside"][inner.spec.engine] = job.session
            self.renderer.end_group()
            self.renderer.reply(stay.form_of(reply)[1] if job.step == "stay" else reply)
            if item := ui.said_item(a.provider.name, reply):
                a.items.append(item)
            a.journal("assistant", text=reply)
            a.save_transcript()
            return reply, used

        return say

    def table(self, on_reply: Callable[[str], str | None]) -> Callable[[str], str | None]:
        """shows a hand-in as a list of requirements, and why the job goes on"""
        def heard(reply: str) -> str | None:
            keeper = self.coder.keeper  # type: ignore[union-attr]
            count = len(keeper.log)
            said = on_reply(reply)
            if len(keeper.log) > count:
                last = keeper.log[-1]
                why = {i: w for i, w in last["open"] if isinstance(i, int)}
                rows = Table.grid(padding=(0, 1))
                for i, row in enumerate(last["form"], 1):
                    label = str(row["what"]) + (f"  ({stay.WHY[why[i]]})" if i in why else "")
                    if (last["evidence"][i - 1] or {}).get("cut"):
                        label += f"  ({stay.LIMIT_NOTE})"
                    rows.add_row(Text("○" if i in why else "✓", style="warn" if i in why else "ok"), Text(label, style="" if i in why else "dim"))
                self.renderer.info(rows)
                owed = sum(i == "remark" for i, _ in last["open"])
                if said:
                    self.renderer.notice(f"{len(why)} of {len(last['form'])} requirements are open, the job continues · rule “Open points”" if why
                                         else f"The job continues: {owed} finding{'s' * (owed != 1)} of the reviewer still need{'s' * (owed == 1)} evidence · rule “Open remarks”" if owed
                                         else "The job continues: the report is incomplete · rule “Going on”")
            return said

        return heard

    def interrupt(self) -> None:
        super().interrupt()
        if self.coder:
            self.coder.stopped.set()
        for m in (self.small, self.reviewer, *self.workers.values()):
            if m:
                m.stop()

    # a rule asks

    def may(self, what: str, say: str, pack: str = "", rule: str = "", check: Callable[[], None] | None = None) -> bool:
        with self.asking_lock:
            guard = self.coder.guard if self.coder else None
            if not rule and guard and guard.asked:
                pack, rule = guard.asked[0], guard.asked[1].rule
            always = "Always allow this" if pack == "coding.safety" else ""
            title = short("".join(c if c.isprintable() else " " for c in f"Allow `{short(what, 200)}`? {say}"), 480)
            threading.Thread(target=self.unfold, daemon=True).start()
            got = json.loads(self.questions({"questions": [{"title": title, "options": [x for x in ("Allow once", "Not now", always) if x]}], "wait": True}, check or self.agent._check_cancel))
            answer = (got.get("answers") or [{}])[0].get("answer", "")
            yes = answer in ("Allow once", always) and bool(answer)
            if yes and answer == always and rule and self.setup and guard:
                s = Setup.read() or self.setup
                s.allow = self.setup.allow = sorted({*s.allow, rule})
                s.write()
                guard.packs = self.talk.packs = account.packs(s.allow, s.safety)
            if answer and answer not in ("Allow once", "Not now", always):
                self.handle(answer)  # words of your own reach the model at its next step, like every message
            if not yes:  # a small model takes one no for a no for ever
                self.agent.notes.append("[harness] The user has answered “not now” to one command. That holds for that moment. If the user asks for it again, run it again: the rule then asks the user once more.")
            self.told(f"{'Allowed' if yes else 'Not allowed'} by you{', from now on' if yes and answer == always else ''} · rule “{rule}”")
            return yes

    def unfold(self) -> None:
        """opens the question with its choices, so that nobody has to know F2. Not over something that you are writing"""
        for _ in range(100):
            area = self.prompt
            if area is None or not area.app.is_running:
                pass
            elif waiting := area._pending_questions():
                def now() -> None:
                    if area.question is None and not area.buffer.text:
                        area._open_question(waiting[0])
                        area.app.invalidate()

                area.app.loop.call_soon_threadsafe(now)
                return
            time.sleep(0.05)

    # what the library says and asks, in the words of HX. What HX itself passes on (your titles, your rules) stays as it is

    def select(self, title: str, rows: list[tuple[str, str]], initial: int = 0, subtitle: str = "", filterable: bool = True, **more: Any) -> Any:
        if of_library():
            title, rows, subtitle = ours(title), ours_in(rows), ours(subtitle)
        return super().select(title, rows, initial, subtitle, filterable, **more)

    def secret(self, title: str, subtitle: str = "") -> str | None:
        return super().secret(ours(title), ours(subtitle))

    def wait(self, label: str, work: Any, tail: Any = None) -> tuple[bool, Any]:
        return super().wait(ours(label), work, tail and (lambda: ours_in(tail())))

    def ask(self, title: str, subtitle: str = "", default: str = "") -> str | None:
        return super().ask(ours(title), ours(subtitle), default)

    def say(self, text: str, style_: str = "") -> None:
        super().say(ours(text) if of_library() else text, style_)

    def notify(self, elapsed: float, status: str) -> None:
        if sys.platform == "darwin" and str(fh.load_settings().get("notify", "bell")) == "system":
            if elapsed >= 30:
                message = "Turn finished" if status in ("replied", "done") else f"Turn ended: {status}"
                subprocess.run(["osascript", "-e", f'display notification "{message}" with title "HX"'], capture_output=True, timeout=5)
            return
        super().notify(elapsed, status)

    def export(self, arg: str) -> None:
        """/export: the conversation as a page or as Markdown"""
        from freehand import export

        target = Path(arg).expanduser() if arg else self.cwd / f"hx-{self.dir.name}.html"
        markdown = target.suffix.lower() in (".md", ".markdown")
        text = fh.export_markdown(self.dir) if markdown else export.export_html(self.dir)
        lines = text.split("\n")
        for i, line in enumerate(lines):  # the title and the line about the session; the conversation stays word for word
            if f"`{self.dir.name}`" in line or "<title>" in line or "<footer>" in line:
                lines[i] = re.sub(r"<title>.*?</title>|<footer>.*", lambda m: ours(m[0]), line) if "<" in line else ours(line)
        target.write_text("\n".join(lines), encoding="utf-8")
        self.say(f"Saved {ui.short_path(target)}")

    # what stands around the conversation

    def menu_commands(self, skills: list[str] | None = None) -> dict[str, str]:
        return {**COMMANDS, **{name: ours(about) for name, about in super().menu_commands(skills).items()}}

    def cost(self) -> float:
        return estimate(self.talk.here, self.coder if self.busy else None)[0]

    def cost_label(self, detail: bool = False) -> str:
        amount, partial = estimate(self.talk.here, self.coder if self.busy else None)
        if not partial and amount < .005 and not (detail and amount):
            return ""
        shown = price(None if partial else amount, amount)
        return shown + (" at list prices" if detail and amount else "")

    def cost_note(self) -> str:
        shown = self.cost_label(detail=True)
        return f"With the reviewer and the steps beside this conversation: {shown}" if shown else ""

    def _intervals(self) -> list[tuple[float, float]]:
        """Successful turns only. For older conversations we have whole seconds for the start."""
        intervals = [(float(a), float(b)) for a, b in self.kept.get("intervals", []) if b >= a]
        first = intervals[0][0] if intervals else float("inf")
        for p in map(Past, self.talk.here):
            if p["status"] == "done" and p["began"] and p["minutes"]:
                with contextlib.suppress(ValueError, OverflowError, OSError):
                    at = datetime.strptime(p["began"], "%Y-%m-%dT%H:%M:%S%z").timestamp()
                    if at + 1 <= first:
                        intervals.append((at, at + 60 * p["minutes"]))
        return intervals

    def replay(self, resumed: bool = True, every: bool = False) -> None:
        """Show one duration per request, not a short receipt for each visible model step."""
        entries = [e for e in ui.export.timeline(self.dir) if e["kind"] not in ("step", "shared", "refusal")]
        self.hidden_steps = 0 if every else max(0, len(entries) - ui.REPLAY_STEPS)
        r = self.renderer
        if self.hidden_steps:
            while self.hidden_steps < len(entries) and entries[self.hidden_steps]["kind"] != "user":
                self.hidden_steps += 1
            r.notice(f"… {self.hidden_steps} earlier steps · ctrl+o shows them (/export the whole session)")
        intervals = self._intervals()
        current = None
        started = last = 0.0

        def receipt() -> None:
            if r.in_turn:
                seconds = current[1] - current[0] if current else last - started if started else -1
                label = f"Worked for {ui.tui.duration(seconds)}" if seconds >= 0 else "Done"
                r.close_turn(Text.assemble(("✓ ", "ok"), (label, "dim")))

        for e in entries[self.hidden_steps:]:
            if e["kind"] == "user" and not e.get("queued"):
                at = e.get("ts") or 0.0
                window = next((v for v in reversed(intervals) if v[0] - 0.001 <= at <= v[1] + 0.001), None)
                if not window or window != current:
                    receipt()
                    current, started = window, at
            r.replay(e)
            last = e.get("ts") or (e.get("result") or {}).get("ts") or last
        r.end_group()
        receipt()
        if resumed:  # what the library says here leaves out the reviewer and the steps beside the conversation
            n = len(self.talk.here)
            spent = self.cost_label()
            self.renderer.notice(f"Resumed · {n} request{'s' * (n != 1)} so far" + (f" · {spent}" if spent else ""))

    def models_line(self) -> str:
        s = self.setup
        own = "".join(f", {m.model}{f' ({m.effort})' if m.effort else ''} takes {k}s" for k, m in s.workers.items()) if s else ""
        return f"{s.small.model}{f' ({s.small.effort})' if s.small.effort else ''} works{own}, {s.reviewer.model + ' reviews' if s.reviewer else 'nobody reviews'}" + (f", which is below the minimum: {MINIMUM}" if s.reviewer and level(s.reviewer) == "weak" else "") if s else "no model yet"

    def footer_parts(self) -> tuple[str, float | None, str]:
        s, room = self.setup, self.c.width
        count = f"{sum(len(p.get('rules') or []) for p in packs())} rules"
        head = " · ".join(([s.small.model + (f" {s.small.effort}" if s.small.effort and room > 90 else ""), f"reviewer {s.reviewer.model}" if s.reviewer else "no reviewer"] if s else []) + [count])
        spent = self.cost_label()
        if spent and room < 110:  # FreeHand gives up the right side first in a small window
            return f"{head} · {spent}", self.context_level(), ""
        return head, self.context_level(), spent

    def print_banner(self, c: Any) -> None:
        c.print()
        c.print(Text.assemble((" HX ", "accent.bold"), (f"{__version__} · rules decide, a small model works", "dim")), no_wrap=True, overflow="ellipsis")
        for line in (self.models_line(), ui.short_path(self.cwd), "Ask about the code, request a change or describe a job. /rules /why /help"):
            c.print(Text(f" {line}", style="dim"), no_wrap=True, overflow="ellipsis")
        if self.said_first:
            c.print(Text(f" {self.said_first}", style="accent"))

    def goodbye(self) -> str:
        spent = self.cost_label(detail=True)
        return " · ".join(["Conversation kept", *([spent] if spent else []), f"hx -c continues this conversation (or hx --resume {self.dir.name})"])

    # commands

    def handle(self, text: str) -> str | None:
        word, _, rest = text.strip().partition(" ")
        if word not in COMMANDS and word not in QUIET or text[:1].isspace():
            return super().handle(text)
        self.renderer.command(text.strip())
        if self.busy and word not in WHILE_BUSY:
            self.prefill = text.strip()
            self.say(f"{word} is available when the request has finished; it is back in the input (esc interrupts the request)", "dim")
            return None
        try:
            getattr(self, "hx_" + word[1:])(rest.strip())
        except (OSError, NoMark, SetupError, account.AccountError) as exc:
            self.say(str(exc), "err")
        return None

    def command(self, text: str) -> str | None:
        word, _, arg = text.partition(" ")
        if word == "/model":
            self.pick_small(arg.strip())
            return None
        if word == "/usage":
            super().command(text)
            if note := self.cost_note():
                self.say(note, "dim")
            return None
        if word == "/export":
            self.export(arg.strip())
            return None
        if word == "/context":
            if not (words := editor.command()):
                return self.say(editor.MISSING, "err")
            if not (os.environ.get("VISUAL") or os.environ.get("EDITOR")):
                os.environ["EDITOR"] = words[0]  # the engine's only fallback is vi
        got = super().command(text)
        if word == "/status":
            self.say(f"{self.models_line()}. {self.cost_note()}".rstrip(), "dim")
        return got

    def set_config(self, key: str, value: Any) -> None:
        """/model and /effort: the choice belongs to HX, FreeHand's own default stays"""
        self.set_session_config(key, value)
        self.follow()

    def follow(self) -> None:
        cfg, s = self.agent.cfg, self.setup
        if s and s.small.engine == "builtin":
            s.small = Spec("builtin", str(cfg["model"]), str(cfg.get("reasoning_effort") or ""), s.small.options | {k: cfg[k] for k in ("provider", "auth", "api_base", "api_key_env") if cfg.get(k)})
            self.save()

    def save(self) -> None:
        assert self.setup is not None
        self.setup.write()
        self.keep()

    def pick(self, part: str, arg: str, more: list[tuple[str, str]]) -> Any:
        """a way to run models -> its Spec, or the number of one of the further rows"""
        if arg:
            spec = spec_of(arg, part)
            if part == "reviewer" and (note := as_reviewer(spec)):
                self.say(note, "dim")
            return spec
        there = options(part)
        rows = [(getattr(OFFERS[k], part).model + f"  {getattr(OFFERS[k], part).effort}", OFFERS[k].title + ("" if ready(k) else f" · needs: {OFFERS[k].sign_in}")) for k in there]
        used = getattr(self.setup, part, None)
        ways = {i: getattr(OFFERS[k], part) for i, k in enumerate(there)}
        same = [i for i, o in ways.items() if used and (o.engine, o.model) == (used.engine, used.model) and o.options.items() <= used.options.items()]  # the ChatGPT plan and an OpenAI key offer the same model
        at = (same or [i for i, o in ways.items() if used and o.model == used.model] or [len(rows) + len(more) - 1 if part == "reviewer" and not used else 0])[0]
        n = self.select("Working model" if part == "small" else "Reviewer", rows + more, initial=at, subtitle="Or specify one after the command: ENGINE/MODEL:EFFORT" + (f". The minimum is {MINIMUM}" if part == "reviewer" else ""))  # Enter changes nothing
        if n is None or n in same and ways[n].effort == used.effort:
            return None
        return ways[n] if n < len(there) else n - len(there)

    def pick_small(self, arg: str) -> None:
        free = bool(self.setup and self.setup.small.engine == "builtin")
        got = self.pick("small", arg, [("Another model", "of the current provider")] if free else [])
        if got == 0:
            super().command("/model")
            self.follow()
        elif isinstance(got, Spec):
            self.setup = self.setup or Setup(got)
            self.setup.small = got
            here, spent = self.talk.here, self.kept["requests"]
            self.overrides = config(got)
            self.open(fh.create(self.cwd, interactive=True, overrides=self.overrides))
            self.talk.here, self.kept["requests"] = here, spent  # the new model is told what was asked and answered
            self.save()
        self.say(self.models_line() + ".", "dim")

    def hx_reviewer(self, arg: str) -> None:
        got = None if arg in ("none", "nobody") else self.pick("reviewer", arg, [("nobody", "changes are not reviewed")])
        if self.setup and (got is not None or arg):
            self.setup.reviewer = got if isinstance(got, Spec) else None
            self.save()
        self.say(self.models_line() + ".", "dim")

    def hx_models(self, arg: str) -> None:
        from .cli import assign

        if self.setup is None:
            return self.say("No model is configured. /model lists what is available.", "err")
        words = arg.split()
        if len(words) == 2:
            try:
                assign(self.setup, *words)
            except SetupError as exc:
                return self.say(str(exc), "err")
            self.save()
        elif words:
            return self.say("/models KIND MODEL, for example: /models change claude/claude-opus-5-6:low. The kinds are question, change, operation and job; none instead of a model takes it back.", "dim")
        self.say(assignment(self.setup), "dim")

    def resume(self) -> None:
        """the conversations of HX in this folder; FreeHand's own are its own affair"""
        found = [x for x in conversations(self.cwd) if x["path"] != self.dir]
        if not found:
            return self.say("No earlier conversation here.", "dim")
        n = self.select("Go on with a conversation", conversation_rows(found, self.talk.home))
        if n is not None:
            self.open(found[n]["path"], cwd=self.cwd)
            self.forget_inputs()
            self.start_over()

    def fork(self) -> None:
        self.copied = dict(self.kept)
        try:
            super().fork()
        finally:
            self.copied = {}

    def copies(self) -> Path | None:
        """The files as they are before an undo. The library restores all that changed since a message, whoever changed it and when."""
        self._wait_snapshot()
        entries = [] if self.snaps.disabled else self.snaps.entries()
        names = [name for sort, name in self.snaps.changes_since(entries[-1]["commit"]) if sort != "D"] if entries else []
        names = [n for n in names if local_file(self.cwd, n)]
        if not names:
            return None
        home, n = self.talk.here[-1] if self.talk.here else self.dir, 1
        while os.path.lexists(kept := home / ("undone" if n == 1 else f"undone.{n}")):
            n += 1
        try:
            for name in names:
                (kept / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.cwd / name, kept / name)
        except OSError:
            shutil.rmtree(kept, ignore_errors=True)
            raise
        return kept

    def untouched(self, copies: Path) -> bool:
        """Are the files still as they were copied?"""
        names = [str(f.relative_to(copies)) for f in copies.rglob("*") if f.is_symlink() or not f.is_dir()]
        return all(local_file(copies, n) and local_file(self.cwd, n) and filecmp.cmp(copies / n, self.cwd / n, shallow=False) for n in names)

    @contextlib.contextmanager
    def yours_kept(self, copies: Path | None) -> Iterator[None]:
        """/undo restores whole files. What you have changed in them during the request is put back afterwards. NoMark comes only from before the undo."""
        for p in map(Past, reversed(self.talk.here)):
            if p["kind"] == "question":
                continue
            s = p.state()
            names = [*(s.get("theirs") or []), *(s.get("beside") or [])]
            if names and (m := p.marks(self.cwd)):
                break
        else:
            yield
            return
        shown = f"{', '.join(names[:8])}{' …' if len(names) > 8 else ''}"
        self.say(f"You changed files yourself during the request: {shown}. /undo lists them too, but your changes are kept.", "warn")
        marks, start, end = m
        before = marks.take()
        yield
        try:
            after = marks.take()
            gone = [n for _, n in marks.changed(before, after) if n in names]
            if not gone:
                return
            wanted = marks.moved(after, s["first"], start, [n for n in gone if n in s["beside"]]) if s.get("beside") else after
            wanted = marks.moved(wanted, start, end, [n for n in gone if n in s["theirs"]])
            kept = marks.put_back(wanted, marks.changed(wanted, after))
        except (NoMark, OSError) as exc:
            self.say(f"Your own changes could not be put back: {exc} The files from before /undo are in {copies}", "err")
            return
        if kept:
            self.say(f"Your own changes are kept: {', '.join(kept)}")
        if lost := [n for n in gone if n not in kept]:
            self.say(f"Your changes do not fit into the restored files: {', '.join(lost)}. The files from before /undo are in {copies}", "warn")

    def undo(self) -> None:
        self._wait_snapshot()
        if not self.snaps.disabled and (entries := self.snaps.entries()):
            turn = entries[-1]["commit"]
            if notice := self.kept.get("link_notices", {}).get(turn):
                self.say(notice, "warn")
            if turn in self.kept.get("question_turns", {}):
                # A question has already restored its experiments. A whole-turn
                # rewind could only take someone else's files along with it.
                if self.snaps.overwritten and self.put_back():
                    return
                self.snaps.drop(turn)
                self.say("Nothing to undo for this question. Files left alone. Use /undo again for the preceding turn.", "dim")
                return
        nothing = "Nothing was undone, because HX could not keep a copy of your files first:"
        try:
            copies = self.copies()
        except (SnapshotError, OSError) as exc:
            return self.say(f"{nothing} {exc}", "err")
        try:
            with self.yours_kept(copies):
                super().undo()
        except NoMark as exc:
            if copies and self.untouched(copies):
                shutil.rmtree(copies, ignore_errors=True)
            return self.say(f"{nothing} {exc}", "err")
        except (SnapshotError, OSError) as exc:
            return self.say(f"/undo stopped: {exc}" + (f" The files from before it are in {copies}" if copies else ""), "err")
        if copies:
            if self.untouched(copies):
                shutil.rmtree(copies, ignore_errors=True)  # nothing was undone
            else:
                self.say(f"The replaced versions, including anything you saved during that request, are in {copies}", "dim")
        for p in map(Past, reversed(self.talk.here)):
            if p["files"] and not p["undone"]:
                with contextlib.suppress(NoMark):
                    if not (m := p.marks(self.cwd)) or m[0].since(m[1], p["files"]):
                        break
                    p.put(undone=True)
                    if remains := self.talk.still_committed(p):
                        self.say(remains, "warn")
                    self.over(p, None)
                    self.talk.share(p)
                break

    def help(self) -> None:
        rows = Table.grid(padding=(0, 2))
        rows.add_column(no_wrap=True)
        rows.add_column(style="dim")
        for name, about in COMMANDS.items():
            rows.add_row(Text("  " + name, style="accent"), about)
        super().help()  # it is longer than a small window, so what HX adds stands last
        self.renderer.info(Group(Text("HX", style="title"), rows))

    def hx_rules(self, arg: str) -> None:
        word, _, rest = arg.partition(" ")
        if word == "add":
            if self.busy:
                return self.say("/rules add is available when the request has finished", "dim")
            return self.add_rule(rest.strip())
        if arg == "edit":
            if self.busy:
                return self.say("/rules edit is available when the request has finished", "dim")
            return self.edit_rules()
        if arg == "mine":
            own = [p for p in account.kept_rules().get("packs") or [] if isinstance(p, dict) and p.get("text")]
            return self.say("\n\n".join(p["text"].strip() for p in own) or "You have no rules of your own yet. /rules add WISH creates one (Pro plan).")
        all_ = [(p, r) for p in packs() for r in p.get("rules") or []]
        names = list(dict.fromkeys((p["name"], r["name"]) for p, r in all_))
        first = {(p["name"], r["name"]): r for p, r in reversed(all_)}
        tabs = list(dict.fromkeys(n for n, _ in names))
        fits = [n for n in names if arg.lower() in " ".join((*n, first[n]["reads"])).lower()] if arg else names
        if not fits:
            return self.say(f"No rule matches “{arg}”.")
        if self.busy:
            return self.say("\n".join(f"{n[1]}: {short(first[n]['reads'], 90)}" for n in fits[:20]))
        n = self.select(f"{len(all_)} rules in {len(tabs)} packs", [(name, short(first[pack, name]["reads"], 70)) for pack, name in fits], subtitle="Type to search · Enter opens one",
                        **({} if arg else {"tabs": [t.split(".")[-1] for t in tabs], "tab_of": [tabs.index(pack) for pack, _ in fits], "across": "All packs", "keys": "←→ pack"}))
        if n is not None:
            self.renderer.info(Text.from_ansi(section(next(p for p in packs() if p["name"] == fits[n][0]), fits[n][1])))

    def hx_why(self, arg: str) -> None:
        reads = {r["name"]: r["reads"] for p in packs() for r in p.get("rules") or []}
        rows: list[tuple[str, str, list[Any]]] = []
        for p in map(Past, self.talk.here[-3:]):
            for s in p.state().get("log") or []:
                step = STEPS.get(s["step"].split()[-1], s["step"])
                if s.get("rule") and rows and rows[-1][1] == s["rule"] and rows[-1][0].startswith("Step: "):  # the three parts of a question
                    rows[-1] = (f"{rows[-1][0]}, {step}", s["rule"], [f for f in rows[-1][2] if f in s["because"]])
                elif s.get("rule"):
                    rows.append((f"Step: {step}", s["rule"], s["because"]))
            try:
                rows += [(f"{d['outcome'].capitalize()}: {short(d['what'], 80)}", d["rule"], d["because"]) for d in map(json.loads, (p.at / "decisions.jsonl").read_text(encoding="utf-8").splitlines())]
            except OSError:
                pass
        if not rows:
            return self.say("No rule has made a decision in this conversation yet.", "dim")
        out = Text()
        for what, rule, because in rows[-8:]:
            out.append(f"{what}\n", "bold").append(f"  rule “{rule}”: {short(reads.get(rule, ''), 300)}\n")
            if because:
                out.append(f"  because {'; '.join(dict.fromkeys(in_words(f) for f in because[:6]))}\n", "dim")
        self.renderer.info(out)

    def hx_all(self, arg: str) -> None:
        last = next((p for p in reversed(self.talk.here) if (p / "answer.md").is_file()), None)
        self.renderer.info(ui.Md(Past(last).everything()) if last else Text("There is no answer yet.", style="dim"))

    def hx_review(self, arg: str) -> None:
        if not (self.setup and self.setup.reviewer):
            return self.say("No reviewer is set up. /reviewer selects one.")
        self.send("/review")
        return None

    def hx_compact(self, arg: str) -> None:
        """The engine condenses by itself when the window is nearly full. This does it when you want it, for example before a new subject."""
        a, s = self.agent, self.setup
        if s and s.small.engine != "builtin":
            return self.say(f"{s.small.model} runs in the program of its maker, which condenses the conversation by itself.", "dim")
        before, given = compaction.context_tokens(a), a.cfg
        if before < 4000:
            return self.say(f"The conversation is short ({before:,} tokens); there is nothing to condense.", "dim")
        last = max((i for i, item in enumerate(a.items) if compaction.user_start(item)), default=0)
        size = compaction.estimate(a.items[last:])
        a.cfg = given | {"compaction": (given.get("compaction") or {}) | {"keep_recent_tokens": size if last and size <= LAST else 1}}
        a._cancel.clear()
        try:
            done, got = self.wait("Condensing the conversation", lambda: a.compact_context(force=True))
            if not done:
                a.cancel()
                return self.say("The conversation is unchanged.", "dim")
        finally:
            a.cfg = given
        if not got:  # why it failed has been said by the engine
            self.say(f"The conversation is unchanged: {before:,} tokens.", "dim")
        return None

    def judged(self, verdict: str, why: str) -> None:
        p = self.talk.judge(verdict, why)
        self.say(f"Rated {verdict}: “{short(p['request'] or '', 60)}”." + (" Your criticism is added to the context of later requests in this project." if why else "") if p else "There is no completed request to rate.", "dim")

    def hx_good(self, arg: str) -> None:
        self.judged("good", arg)

    def hx_bad(self, arg: str) -> None:
        why = arg or self.ask("What was wrong?", "The answer is added to the context of later requests in this project") or ""
        self.judged("bad", why)

    def hx_trial(self, arg: str) -> None:
        self.say("A trial reimplements past commits of this repository, once with the small model alone and once with HX, and evaluates both with the project's tests. It can take hours and asks for confirmation before it calls a model.")
        if self.select("List the commits that qualify? This calls no model.", [("Yes", ""), ("No", "")], filterable=False) == 0:
            done, got = self.wait("Searching the history", lambda: subprocess.run([sys.executable, "-I", "-m", "hx", "trial", "--list"], cwd=self.cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True))
            if done:
                self.say((got.stdout + "\n" + got.stderr).strip()[-3000:])
        self.say("The trial runs outside this conversation. Start it in a shell in this folder: hx trial", "dim")

    def hx_hooks(self, arg: str) -> None:
        for agent in hook.SHOWN:
            self.say(hook.state(agent))
        n = {"on": 0, "off": 1}.get(arg) if arg else self.select("Enforce your rules in these agents as well?", [("Install the hooks", "each agent calls HX before it runs a command or changes a file"), ("Remove the hooks", ""), ("Leave them as they are", "")], filterable=False)
        for agent in hook.SHOWN if n in (0, 1) else ():
            if n == 1 or hook.used(agent):
                self.say(hook.switch(agent, n == 0))

    hx_guard = hx_hooks

    def hx_privacy(self, arg: str) -> None:
        words = arg.split()
        what, project = words[0] if words else "", words[1:] == ["--project"]
        if what not in ("", *traces.WORDS) or words[1:] and not (project and what in ("on", "off")):
            return self.say("/privacy, or: /privacy on | off [--project], /privacy last, /privacy delete")
        last = next(iter(traces.sent()), None)
        if not what:
            self.say(traces.state(self.cwd))
            if self.busy:
                return None
            rows = [("Show the last trace", "complete, as it was sent", "last")] * bool(last)
            rows += [("Turn sharing off", "nothing is sent from this machine", "off"), ("Turn sharing off for this project", str(ui.short_path(self.cwd)), "off --project")] if not traces.why_not(self.cwd) else [("Turn sharing on", "for requests that begin from now on", "on --project" if any(str(self.cwd).startswith(str(f)) for f in traces.settings().get("projects") or []) and traces.settings().get("sharing") is not False else "on")]
            rows += [("Delete what was sent", "every trace of this machine, on the server", "delete"), ("Close", "", "")]
            n = self.select("Privacy", [(a, b) for a, b, _ in rows], subtitle="Documentation: hx.sonnia.ai/docs/privacy", filterable=False)
            return self.hx_privacy(rows[n][2]) if n is not None and rows[n][2] else None
        if what == "last":
            return self.say(f"{last}\n{traces.shown(last, 2000)}" if last else "No trace has been sent from this machine.")
        if what == "delete":
            if self.busy or self.select("Delete every trace that this machine has sent?", [("Keep them", ""), ("Delete them", "the server confirms it")], filterable=False) != 1:
                return self.say("Nothing was deleted.")
            ok, got = self.wait("Deleting", traces.delete)
            return self.say(str(got))
        self.say(traces.switch(what == "on", self.cwd if project else None))

    def hx_account(self, arg: str) -> None:
        if not account.mine().get("key"):
            return self.say("This machine is not connected to an account, and HX does not require one. An account adds your own rules and those of your team. To connect it, run in a shell: hx login")
        me = account.call("GET", "/v1/me")
        self.say(f"{me.get('email', '')}, plan: {me.get('plan', 'free')} · {account.address()}/app/")


def packs() -> list[dict[str, Any]]:
    from .cli import all_packs

    return all_packs()


def section(pack: dict[str, Any], name: str) -> str:
    """the part of a pack under one heading, in colours"""
    text = pack["text"]
    m = re.search(rf"^## {re.escape(name)}[ \t]*$.*?(?=^## |\Z)", text, re.M | re.S)
    a, b = m.span() if m else (0, len(text))
    return painted(text[a:b], [[x - a, y - a, c] for x, y, c in pack.get("marks") or [] if a <= x and y <= b]).rstrip()


def config(spec: Spec) -> dict[str, Any]:
    """what the session of the open conversation is made with: the same as every run of HX"""
    if spec.engine == "builtin":
        return FreeHand(spec, Path("."))._config(spec.effort) | {"request_user_input": False}
    return {"model": spec.model, "provider": "openai-chat", "auth": "none", "api_base": "http://127.0.0.1:9/v1", "request_user_input": False}  # the program of its maker runs it


def first_setup(select: Callable[..., int | None]) -> Setup | None:
    """No default pair. Escape on either screen cancels setup before saving or running anything."""
    selected: list[Spec | None] = []
    for part, title in (("small", "Working model"), ("reviewer", "Strong model for review")):
        keys = options(part)
        rows = [("Choose a model", "↑ ↓ to move · Enter to select · Esc to exit")]
        for k in keys:
            offer, spec = OFFERS[k], getattr(OFFERS[k], part)
            access = "" if ready(k) else f" · {offer.sign_in}"
            rows.append((f"{spec.model}  {spec.effort}", offer.title + access))
        if part == "reviewer":
            rows.append(("No reviewer", "Use the working model alone"))
        about = f"It also answers questions that need only knowledge. Every model here is at least as strong as {RECOMMENDED}." if part == "reviewer" else "Use your own subscription or API key. No provider is selected automatically."
        n, at = 0, 0
        while n == 0:  # Enter on the heading: the marker moves on to the first model
            n, at = select(title, rows, initial=at, subtitle=about), 1
            if n is None:
                return None
        selected.append(getattr(OFFERS[keys[n - 1]], part) if n <= len(keys) else None)
    small, reviewer = selected
    assert small is not None
    return Setup(small, reviewer)


def apart(at: Path) -> None:
    """keeps a conversation of HX out of FreeHand's own list, as models.py does with its runs"""
    told = place.read(at / "session.json")
    if told.get("interactive"):
        place.write(at / "session.json", told | {"interactive": False})


def estimate(requests: list[Path], active: Coder | None = None) -> tuple[float, bool]:
    """Priced portion of a conversation and whether something has no price."""
    amount, partial = 0.0, False
    for at in dict.fromkeys(requests):
        # A resumed coder already includes what the request had spent on disk.
        if active and at == active.home and active.spent:
            with active.lock:
                amount += sum(known(s) for s in active.spent.values())
                partial |= dollars(active.spent) is None
            continue
        p = Past(at)
        if p["dollars"] is not None:
            amount += p["dollars"]
        else:
            amount += p["known_dollars"] or 0
            partial |= not (active and at == active.home and p["status"] == "running")
    return amount, partial


def conversation_rows(found: list[dict[str, Any]], home: Path) -> list[tuple[str, str]]:
    """The engine only sees the visible calls. Show the same estimate as /status."""
    rows = []
    for item in found:
        names = place.read(item["path"] / "hx.json").get("requests")
        if not isinstance(names, list) or not names:
            rows.extend(ui.session_rows([item]))  # legacy conversation without HX receipts
            continue
        paths = [home / n for n in names if isinstance(n, str) and n not in ("", ".", "..") and Path(n).name == n and not (home / n).is_symlink()]
        amount, partial = estimate(paths)
        partial |= len(paths) != len(names)
        # Suppress just the foreground price, without changing the provider's own totals.
        title, details = ui.session_rows([item | {"meta": {}}])[0]
        if partial or amount:
            details += " · " + price(None if partial else amount, amount)
        rows.append((title, details))
    return rows


def conversations(here: Path) -> list[dict[str, Any]]:
    return [x for x in fh.for_cwd(here, interactive_only=False) if (x["path"] / "hx.json").is_file()]


def start(here: Path, first: str = "", go_on: bool = False, which: str | None = None, choose: bool = False) -> int:
    """opens the interface. go_on: with the last conversation here. which: with this one. choose: with one from the list"""
    from freehand import cli as library

    from . import engine_cli

    engine_cli.variables()
    dress(library)
    ask_trust = library.ask_trust

    note, at = "", None
    if which:
        at = fh.find(which)
        if at is None or not (at / "hx.json").is_file():
            print(f"Unknown conversation: {which!r}. `hx --resume` lists those of this folder.", file=sys.stderr)
            return 2
    elif go_on:
        at = next((x["path"] for x in conversations(here)), None)
        note = "" if at else "There is no earlier conversation in this folder; a new one was started."
    if fh.trust(here) is None and ask_trust(here) is None:
        return 0
    if traces.notice_due(here):
        n = library.startup_select(traces.TITLE, [("Allow", ""), ("Don't allow", "")], filterable=False, subtitle=traces.TEXT, initial=0)
        if n is not None:  # Esc: nothing is shared, and the next start asks again
            traces.accept(n == 0)
    s = Setup.read()
    if s is None:
        s = first_setup(library.startup_select)
        if s is None:
            return 0
        s.write()
        note = "Change your choices with /model and /reviewer."
    if at is None:
        at = fh.create(here, interactive=True, overrides=config(s.small))
    app = Terminal(at, here, s, first="/resume" if choose else first or None, overrides=config(s.small))
    app.said_first = note
    app.talk.sharing.begin(app.talk.fates)
    from .cli import terminated

    with terminated(leave=True):
        try:
            return app.run()
        finally:
            if app.busy:  # ended by a signal: the command of the model must not outlive HX
                app.interrupt()
                if app.worker:
                    app.worker.join(10)
