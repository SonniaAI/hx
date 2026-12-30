"""Enforces the rules in other agents. Claude Code, Codex and Antigravity (and the command line of the library behind the built-in engine) can call a
program before a command runs or a file is written, Claude Code and Codex also before the work ends; `hx hooks on` makes that program HX.

    hx hook freehand | claude | codex | antigravity       is what they call: an event as JSON comes in, the decision goes out

If HX itself fails here, the command does not run and the reason says so. `hx hooks off` takes the calls out again.
"""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import time
from typing import Any, Callable
import uuid

from . import place
from .guard import Guard


class AskUser(Exception):
    """The program that called has a question of its own for the user."""


def line(agent: str) -> str:
    return shlex.join([sys.executable, "-I", "-m", "hx", "hook", agent])


# --------------------------------------------------------------------------------------------------------------------------------- the decision
def defer(what: str, question: str) -> bool:
    raise AskUser(question)


def over_there(home: Path, asked: Callable[[], Any] = lambda: None) -> Callable[[str, str], bool]:
    """asks through the HX that started this program: it sits at the terminal. asked: the pack and the rule that ask"""
    def ask(what: str, question: str) -> bool:
        by = asked()
        name = f"question-{os.getpid()}"
        (home / f"{name}.new").write_text(json.dumps([what, question, *([by[0], by[1].rule] if by else [])]), encoding="utf-8")
        os.replace(home / f"{name}.new", home / f"{name}.json")
        until, there = time.time() + 900, ""
        while time.time() < until:
            now = listening(home)
            if there and now != there:  # the HX that listened has been stopped, and it does not end this process: other programs start their hooks apart from themselves
                (home / f"{name}.json").unlink(missing_ok=True)
                return False
            there = now
            try:
                yes = (home / f"{name}.answer").read_text(encoding="utf-8") == "yes"
                (home / f"{name}.answer").unlink()
                return yes
            except OSError:
                time.sleep(0.2)
        return False

    return ask


def listening(home: Path) -> str:
    """the mark of the HX that answers questions right now, or nothing"""
    try:
        return (home / "listening").read_text(encoding="utf-8")
    except OSError:
        return ""


def answer_questions(home: Path, ask: Callable[..., bool], over: Callable[[], bool]) -> None:
    """the other end of over_there"""
    mark = uuid.uuid4().hex
    home.mkdir(parents=True, exist_ok=True)
    (home / "listening").write_text(mark, encoding="utf-8")
    try:
        _answer(home, ask, over)
    finally:
        if listening(home) == mark:
            (home / "listening").unlink(missing_ok=True)


def _answer(home: Path, ask: Callable[..., bool], over: Callable[[], bool]) -> None:
    while not over():
        for path in home.glob("question-*.json"):
            try:
                asked = json.loads(path.read_text(encoding="utf-8"))
                path.unlink()
                yes = ask(*asked)
                (home / f"{path.stem}.part").write_text("yes" if yes else "no", encoding="utf-8")
                os.replace(home / f"{path.stem}.part", home / f"{path.stem}.answer")
            except (OSError, ValueError):
                continue
        time.sleep(0.2)


def guard_of(agent: str, session: str, folder: str) -> Guard:
    from .account import packs

    home = os.environ.get("HX_REQUEST", "")
    if home:  # HX itself has started this agent
        g = Guard(os.environ.get("HX_FOLDER") or folder, packs(), Path(home), kind=os.environ.get("HX_REQUEST_KIND", ""))
        g.at = str(Path(folder).resolve())
        g.ask = over_there(Path(home), lambda: g.asked) if os.environ.get("HX_ASKS") else None
        return g
    at = place.home() / "guard" / f"{agent}-{re.sub(r'[^A-Za-z0-9_-]', '', session)[:80] or 'session'}"
    try:
        began = (at / "folder").read_text(encoding="utf-8")  # an agent can go to another folder, the rules and the kept files are about the first one
    except OSError:
        began = os.environ.get("CLAUDE_PROJECT_DIR", "") if agent == "claude" else ""
        began = str(Path(began or folder).resolve())
        at.mkdir(parents=True, exist_ok=True)
        (at / "folder").write_text(began, encoding="utf-8")
    g = Guard(began, packs(), at, ask=None if agent in ("freehand", "codex") else defer)
    g.at = str(Path(folder).resolve())
    return g


def to_user(why: str) -> str:
    """for agents that cannot put a question of ours to their user"""
    return why.replace("and nobody is here to answer: ", "so tell him what you want to run and why, and let him run it: ")


def inside(path: str, g: Guard) -> str:
    """a path as rules write it"""
    from .shell import _names
    return _names(path, g.folder, g.at)[0]


def freehand(e: dict[str, Any]) -> int:
    g = guard_of("freehand", str(e.get("session") or ""), str(e.get("cwd") or "."))
    command, late = str(e.get("command") or ""), g.home / "untold.txt"
    if e.get("event") == "post_bash":  # FreeHand does not pass on what is said here, so it waits for the next command
        told = g.after(command, int(e.get("exit_code") or 0))
        if told:
            late.write_text(told, encoding="utf-8")
        return 0
    g.begin()
    if late.is_file():
        told = late.read_text(encoding="utf-8")
        late.unlink()
        print(f"{told}\nThis command has not run yet. Send it again if it still makes sense.", file=sys.stderr)
        return 1
    why, _ = before(g, command)
    if why:
        print(to_user(why), file=sys.stderr)
        return 1
    return 0


def before(g: Guard, command: str) -> tuple[str, str]:
    """(why the command does not run, or nothing; what the agent hears). For agents that run only what they have written themselves: they are told what to run instead"""
    now, _, why = g.changed(command)
    if now != command and not why:
        why = f"A rule wants another command here. Run this one: {now}"
    return (why, "") if why else g.before(command)


def decided(decision: str, why: str) -> dict[str, Any]:
    """before a tool runs: deny or ask with a reason, or only something to hear"""
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **({"permissionDecision": decision, "permissionDecisionReason": why} if decision else {"additionalContext": why})}}


def other(given: dict[str, Any], command: str, told: str, ask: str = "") -> dict[str, Any]:
    """Claude Code runs another command than the one that the model has written. Your own permissions decide about that one as about any other"""
    decision = {"permissionDecision": "ask", "permissionDecisionReason": ask} if ask else {}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **decision, "updatedInput": {**given, "command": command}, "additionalContext": told}}


def claude(e: dict[str, Any]) -> dict[str, Any]:
    event, tool, given = str(e.get("hook_event_name")), str(e.get("tool_name")), e.get("tool_input") or {}
    g = guard_of("claude", str(e.get("session_id") or ""), str(e.get("cwd") or "."))
    if event == "Stop":
        why = g.ending()
        return {"decision": "block", "reason": why} if why else {}
    if event == "PreToolUse":
        g.begin()
        command = str(given.get("command") or "")
        now, told, why = g.changed(command) if tool == "Bash" else (command, "", "")
        try:
            why, note = (why, "") if why else g.before(now) if tool == "Bash" else g.edit(inside(str(given.get("file_path") or given.get("notebook_path") or ""), g))
        except AskUser as exc:
            return decided("ask", str(exc)) if now == command else other(given, now, told, str(exc))
        if now != command and not why:
            return other(given, now, "\n".join(x for x in (told, note) if x))
        return decided("deny", why) if why else decided("", note) if note else {}
    told = g.after(str(given.get("command") or ""), 0 if event == "PostToolUse" else 1) if tool == "Bash" else g.whole_run()
    return {"decision": "block", "reason": told} if told else {}


def exit_codes(path: str, keys: set[str]) -> dict[str, int]:
    """Codex does not tell a hook how a command ended, but it writes that into its record of the session"""
    out: dict[str, int] = {}
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 8_000_000))
            for row in f.read().splitlines():
                if b'"exit_code"' in row and b'"CommandExecution"' in row:
                    try:
                        item = json.loads(row)["payload"]["item"]
                        if item["id"] in keys and isinstance(item["exit_code"], int):
                            out[item["id"]] = item["exit_code"]
                    except (ValueError, KeyError, TypeError):
                        continue
    except OSError:
        pass
    return out


def patched(patch: str) -> list[tuple[str, bool, bool]]:
    """the files that a patch of Codex is about: (path, is it new, is it deleted)"""
    out = [(m[2].strip(), m[1] == "Add", m[1] == "Delete") for m in re.finditer(r"^\*\*\* (Add|Update|Delete) File: (.+)$", patch, re.M)]
    return out + [(m[1].strip(), True, False) for m in re.finditer(r"^\*\*\* Move to: (.+)$", patch, re.M)]


def codex(e: dict[str, Any]) -> dict[str, Any]:
    event, tool, given = str(e.get("hook_event_name")), str(e.get("tool_name")), e.get("tool_input") or {}
    command = str(given.get("command") or "") if isinstance(given, dict) else str(given)
    g, record = guard_of("codex", str(e.get("session_id") or ""), str(e.get("cwd") or ".")), str(e.get("transcript_path") or "")
    g.settle(lambda keys: exit_codes(record, keys))
    if event == "Stop":
        why = g.ending()
        return {"decision": "block", "reason": why} if why else {}
    if event == "PreToolUse":
        g.begin()
        why, note = before(g, command) if tool == "Bash" else g.edits([(inside(p, g), new, gone) for p, new, gone in patched(command)]) if tool == "apply_patch" else ("", "")
        return decided("deny", to_user(why)) if why else decided("", note) if note else {}
    key = str(e.get("tool_use_id") or "")
    told = g.after(command, exit_codes(record, {key}).get(key), key) if tool == "Bash" else g.whole_run()
    return {"decision": "block", "reason": told} if told else {}


def antigravity(e: dict[str, Any]) -> dict[str, Any]:
    call = e.get("toolCall") or {}
    name, given = str(call.get("name")), call.get("args") or {}
    folder = str(e.get("cwd") or next(iter(e.get("workspacePaths") or []), "."))
    g = guard_of("antigravity", str(e.get("rootConversationId") or e.get("conversationId") or ""), folder)
    command = str(given.get("CommandLine") or "")
    if e.get("hookEventName") == "PostToolUse":
        code = re.search(r"exited with code (\d+)", str(e.get("result") or ""))
        told = g.after(command, int(code[1]) if code else int(bool(e.get("error")))) if name == "run_command" else g.whole_run()
        return {"overwriteResult": f"{e.get('result') or ''}\n[{told}]"} if told else {}
    g.begin()
    try:
        why, _ = before(g, command) if name == "run_command" else g.edit(inside(str(given.get("Path") or ""), g))
    except AskUser as exc:
        return {"decision": "force_ask", "reason": str(exc)}
    return {"decision": "deny", "reason": why} if why else {}


def main(agent: str) -> int:
    if agent == "freehand" and os.environ.get("HX_HERE"):  # a conversation of HX: its own guard has looked at the command already
        return 0
    event: dict[str, Any] = {}
    try:
        event = json.load(sys.stdin)
        if agent == "freehand":
            return freehand(event)
        print(json.dumps({"claude": claude, "codex": codex, "antigravity": antigravity}[agent](event)))
        return 0
    except Exception as exc:  # noqa: BLE001  a guard that breaks must not open the door
        why = f"HX could not check this against the rules ({type(exc).__name__}: {str(exc)[:200]}). The user can remove the hooks with: hx hooks off"
        if agent == "freehand":
            print(why, file=sys.stderr)
            return 1
        ends = agent != "antigravity" and isinstance(event, dict) and event.get("hook_event_name") == "Stop"  # the end cannot open a door; blocking it without need would never end
        print(json.dumps({"systemMessage": why} if ends else {"decision": "deny", "reason": why} if agent == "antigravity" else decided("deny", why)))
        return 0


# ------------------------------------------------------------------------------------------------------------------------------- on, off, status
def _mine(x: Any) -> bool:
    return " hx hook " in json.dumps(x)


def _freehand(d: dict[str, Any], on: bool) -> None:
    hooks = d.setdefault("hooks", {})
    for event in ("pre_bash", "post_bash"):
        old = hooks.get(event) or []
        hooks[event] = [x for x in (old if isinstance(old, list) else [old]) if not _mine(x)] + [{"command": line("freehand"), "timeout_s": 120}] * on
        if not hooks[event]:
            del hooks[event]
    if not hooks:
        del d["hooks"]


def _claude(d: dict[str, Any], on: bool) -> None:
    _events(d, on, "claude", {"PreToolUse": "Bash|Edit|Write|NotebookEdit", "PostToolUse": "Bash|Edit|Write|NotebookEdit", "PostToolUseFailure": "Bash|Edit|Write|NotebookEdit", "Stop": ""})


def _codex(d: dict[str, Any], on: bool) -> None:
    _events(d, on, "codex", {"PreToolUse": "Bash|apply_patch", "PostToolUse": "Bash|apply_patch", "Stop": ""})


def _events(d: dict[str, Any], on: bool, agent: str, events: dict[str, str]) -> None:
    hooks = d.setdefault("hooks", {})
    for event, tools in events.items():
        hooks[event] = [x for x in hooks.get(event) or [] if not _mine(x)] + [{**({"matcher": tools} if tools else {}), "hooks": [{"type": "command", "command": line(agent), "timeout": 60}]}] * on
        if not hooks[event]:
            del hooks[event]
    if not hooks:
        del d["hooks"]


def _antigravity(d: dict[str, Any], on: bool) -> None:
    d.pop("hx", None)
    if on:
        group = [{"matcher": "run_command|write_file|edit_file", "hooks": [{"type": "command", "command": line("antigravity"), "timeout": 60}]}]
        d["hx"] = {"PreToolUse": group, "PostToolUse": group}


def places() -> dict[str, tuple[str, Path, Callable[[dict[str, Any], bool], None]]]:
    home = Path.home()
    return {
        "freehand": ("Built in", Path(os.environ.get("FREEHAND_HOME") or home / ".freehand") / "config.json", _freehand),
        "claude": ("Claude Code", Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "settings.json", _claude),
        "codex": ("Codex", Path(os.environ.get("CODEX_HOME") or home / ".codex") / "hooks.json", _codex),
        "antigravity": ("Antigravity", home / ".gemini" / "config" / "hooks.json", _antigravity),
    }


SHOWN = ("claude", "codex", "antigravity")  # the fourth one still works by its name, and `off` takes it out as well


def state(agent: str) -> str:
    return f"{places()[agent][0]:12} " + ("hooks installed" if guarded(agent) else "no hooks" if used(agent) else "not found on this machine")


def used(agent: str) -> bool:
    """is this agent on this machine?"""
    return places()[agent][1].parent.is_dir() or shutil.which({"antigravity": "agy"}.get(agent, agent)) is not None


SKILL = "hx-rules"


def without_skill(agent: str) -> None:
    """HX 0.6 put its skill for writing rules into other agents. It is taken out again. A folder of the same name that is not ours stays as it is."""
    at = places()[agent][1].parent / "skills" / SKILL
    old = (at / "SKILL.md").read_text(encoding="utf-8", errors="replace") if (at / "SKILL.md").is_file() else ""
    if at.exists() and not old.startswith(f"---\nname: {SKILL}\n"):
        return
    if old:
        (at / "SKILL.md").unlink()
        if not any(at.iterdir()):
            at.rmdir()


def switch(agent: str, on: bool) -> str:
    """Puts the call into the settings of an agent or takes it out. Everything else in the file stays as it is."""
    title, path, change = places()[agent]
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        data = json.loads(old) if old.strip() else {}
        if not isinstance(data, dict):
            raise ValueError("no object")
    except ValueError as exc:
        return f"{title}: {path} is not valid JSON ({exc}), so HX did not modify it"
    before = json.dumps(data, sort_keys=True)
    if not on and not _mine(data):
        with contextlib.suppress(OSError):
            without_skill(agent)
        return f"{title}: no hooks of HX, nothing to remove"
    change(data, on)
    if json.dumps(data, sort_keys=True) != before:
        path.parent.mkdir(parents=True, exist_ok=True)
        if old:
            path.with_name(path.name + ".before-hx").write_text(old, encoding="utf-8")
        new = path.with_name(path.name + ".new")
        new.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(new, path)
    with contextlib.suppress(OSError):
        without_skill(agent)
    return f"{title}: hooks {'installed' if on else 'removed'} ({path})" + ("\n  Codex runs new hooks only after you have approved them: start codex, enter /hooks and trust the entries of HX." if on and agent == "codex" else "")


def guarded(agent: str) -> bool:
    try:
        return _mine(json.loads(places()[agent][1].read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return False
