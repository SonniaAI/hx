"""Lets the rules speak in other agents as well. FreeHand, Claude Code and Antigravity can call a program before a command runs or a file is
written; `hx guard on` makes that program HX, so the same rules hold whichever agent you work with.

    hx hook freehand | claude | antigravity       is what they call: an event as JSON comes in, the decision goes out

If HX itself fails here, the command does not run and the reason says so. `hx guard off` takes the calls out again.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import time
from typing import Any, Callable

from . import place
from .guard import Guard


class AskUser(Exception):
    """The program that called has a question of its own for the user."""


def line(agent: str) -> str:
    return shlex.join([sys.executable, "-I", "-m", "hx", "hook", agent])


# --------------------------------------------------------------------------------------------------------------------------------- the decision
def defer(what: str, question: str) -> bool:
    raise AskUser(question)


def over_there(home: Path) -> Callable[[str, str], bool]:
    """asks through the HX that started this program: it sits at the terminal"""
    def ask(what: str, question: str) -> bool:
        name = f"question-{os.getpid()}"
        (home / f"{name}.new").write_text(json.dumps([what, question]), encoding="utf-8")
        os.replace(home / f"{name}.new", home / f"{name}.json")
        until = time.time() + 900
        while time.time() < until:
            try:
                yes = (home / f"{name}.answer").read_text(encoding="utf-8") == "yes"
                (home / f"{name}.answer").unlink()
                return yes
            except OSError:
                time.sleep(0.2)
        return False

    return ask


def answer_questions(home: Path, ask: Callable[[str, str], bool], over: Callable[[], bool]) -> None:
    """the other end of over_there"""
    while not over():
        for path in home.glob("question-*.json"):
            try:
                what, question = json.loads(path.read_text(encoding="utf-8"))
                path.unlink()
                yes = ask(what, question)
                (home / f"{path.stem}.part").write_text("yes" if yes else "no", encoding="utf-8")
                os.replace(home / f"{path.stem}.part", home / f"{path.stem}.answer")
            except (OSError, ValueError):
                continue
        time.sleep(0.2)


def guard_of(agent: str, session: str, folder: str) -> Guard:
    from .account import packs

    home = os.environ.get("HX_REQUEST", "")
    if home:  # HX itself has started this agent
        return Guard(os.environ.get("HX_FOLDER") or folder, packs(), Path(home), kind=os.environ.get("HX_REQUEST_KIND", ""), ask=over_there(Path(home)) if os.environ.get("HX_ASKS") else None)
    at = place.home() / "guard" / f"{agent}-{re.sub(r'[^A-Za-z0-9_-]', '', session)[:80] or 'session'}"
    return Guard(folder, packs(), at, ask=None if agent == "freehand" else defer)


def inside(path: str, folder: Path) -> str:
    """a path as rules write it"""
    from .shell import _name
    return _name(path, folder)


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
    why, _ = g.before(command)
    if why:
        print(why.replace("and nobody is here to answer: ", "so tell him what you want to run and why, and let him run it: "), file=sys.stderr)
        return 1
    return 0


def claude(e: dict[str, Any]) -> dict[str, Any]:
    event, tool, given = str(e.get("hook_event_name")), str(e.get("tool_name")), e.get("tool_input") or {}
    g = guard_of("claude", str(e.get("session_id") or ""), str(e.get("cwd") or "."))
    say = lambda decision, why: {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": why}}  # noqa: E731
    if event == "PreToolUse":
        g.begin()
        try:
            why, note = g.before(str(given.get("command") or "")) if tool == "Bash" else g.edit(inside(str(given.get("file_path") or given.get("notebook_path") or ""), g.folder))
        except AskUser as exc:
            return say("ask", str(exc))
        if why:
            return say("deny", why)
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": note}} if note else {}
    told = g.after(str(given.get("command") or ""), 0 if event == "PostToolUse" else 1) if tool == "Bash" else g.whole_run()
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
        why, _ = g.before(command) if name == "run_command" else g.edit(inside(str(given.get("Path") or ""), g.folder))
    except AskUser as exc:
        return {"decision": "force_ask", "reason": str(exc)}
    return {"decision": "deny", "reason": why} if why else {}


def main(agent: str) -> int:
    try:
        event = json.load(sys.stdin)
        if agent == "freehand":
            return freehand(event)
        print(json.dumps({"claude": claude, "antigravity": antigravity}[agent](event)))
        return 0
    except Exception as exc:  # noqa: BLE001  a guard that breaks must not open the door
        why = f"HX could not check this against the rules ({type(exc).__name__}: {str(exc)[:200]}). The user can switch the guard off with: hx guard off"
        if agent == "freehand":
            print(why, file=sys.stderr)
            return 1
        print(json.dumps({"decision": "deny", "reason": why} if agent == "antigravity" else {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}}))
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
    hooks = d.setdefault("hooks", {})
    for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        hooks[event] = [x for x in hooks.get(event) or [] if not _mine(x)] + [{"matcher": "Bash|Edit|Write|NotebookEdit", "hooks": [{"type": "command", "command": line("claude"), "timeout": 60}]}] * on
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
        "freehand": ("FreeHand", Path(os.environ.get("FREEHAND_HOME") or home / ".freehand") / "config.json", _freehand),
        "claude": ("Claude Code", Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "settings.json", _claude),
        "antigravity": ("Antigravity", home / ".gemini" / "config" / "hooks.json", _antigravity),
    }


def used(agent: str) -> bool:
    """is this agent on this machine?"""
    return places()[agent][1].parent.is_dir() or shutil.which({"antigravity": "agy"}.get(agent, agent)) is not None


def switch(agent: str, on: bool) -> str:
    """Puts the call into the settings of an agent or takes it out. Everything else in the file stays as it is."""
    title, path, change = places()[agent]
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        data = json.loads(old) if old.strip() else {}
        if not isinstance(data, dict):
            raise ValueError("no object")
    except ValueError as exc:
        return f"{title}: {path} is not valid JSON ({exc}), so HX leaves it alone"
    before = json.dumps(data, sort_keys=True)
    change(data, on)
    if json.dumps(data, sort_keys=True) != before:
        path.parent.mkdir(parents=True, exist_ok=True)
        if old:
            path.with_name(path.name + ".before-hx").write_text(old, encoding="utf-8")
        new = path.with_name(path.name + ".new")
        new.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(new, path)
    return f"{title}: {'guarded' if on else 'not guarded'}  ({path})"


def guarded(agent: str) -> bool:
    try:
        return _mine(json.loads(places()[agent][1].read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return False
