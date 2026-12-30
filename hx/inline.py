"""Changes a command before it runs: another one takes its place, because a rule says so or because this machine has no such program.

    Run `pnpm *` instead of `npm *`, if `pnpm-lock.yaml` exists.

The change is made where the command stands in its line. Everything around it stays: pipes, redirections and the commands beside it. The star is what stands
behind the words that are named, exactly as the agent wrote it. What cannot be changed this way is not guessed at.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import functools
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from . import search
from .engine import Fired
from .search import Unlike
from .shell import Spot, spots

TRANSLATED = {("rg", "grep"): search.instead}  # programs with options of their own
MOST = 50  # so many changes in one line


@dataclass(frozen=True)
class Change:
    rule: Fired
    was: str
    now: str  # nothing if it could not be made
    why: str = ""  # then the reason


def put(spot: Spot, old: str, new: str, folder: Path) -> str:
    """what takes the place of a command"""
    named, star = old.split(), old.split()[-1:] == ["*"]
    named = named[: len(named) - star]
    if [os.path.basename(spot.words[0].value), *(w.value for w in spot.words[1 : len(named)])] != named:
        raise Unlike("its words stand in another order")
    if not star and len(spot.words) > len(named):
        raise Unlike("something else stands behind it")
    if star and "*" in new.split() and (translate := TRANSLATED.get((named[0], new.split()[0]))) and len(named) == 1:
        at = None if spot.folder is None else Path(os.path.normpath(folder / spot.folder))
        return " ".join(filter(None, (translate(spot.words[1:], at, spot.piped), spot.between())))
    if "*" not in new.split():
        return " ".join(filter(None, (new, spot.between(len(named)))))
    before, _, after = f" {new} ".partition(" * ")
    return before.strip() + spot.behind(len(named)) + f" {after.strip()}" * bool(after.strip())


def changed(line: str, folder: Path, at: str, fired: Callable[[Spot], list[Fired]]) -> tuple[str, list[Change]]:
    """The line as it is to run, and what was changed or could not be. fired: the rules that want something else in place of a command"""
    made: dict[str, set[str]] = {}  # a command that a rule has put there is not changed by the same rule again
    done: list[Change] = []
    for _ in range(MOST):
        for spot in spots(line, folder, at):
            rule = next((f for f in fired(spot) if f.swap and f.rule not in made.get(spot.text, ())), None)
            if not rule or not rule.swap:
                continue
            made.setdefault(spot.text, set()).add(rule.rule)
            now, why = "", ""
            for old in rule.swap["old"]:
                try:
                    now = put(spot, old, rule.swap["new"], folder)
                    break
                except Unlike as exc:
                    why = str(exc)
            done.append(Change(rule, spot.text, now, "" if now else why))
            if now:
                made.setdefault(now, set()).update(made[spot.text])
                line = line[: spot.begin] + now + line[spot.end :]
                break
        else:
            break
    return line, done


@functools.lru_cache(maxsize=256)
def _there(program: str, path: str, minute: int) -> bool:  # an agent can install something, so nothing is known for longer than a minute
    if shutil.which(program, path=path):
        return True
    shell = shutil.which("bash")
    if sys.platform == "win32" or not shell:
        return False
    try:  # commands run in a login shell, and its profile may add to the PATH or define the program as a function
        return subprocess.run([shell, "-lc", 'PATH=$HX_PATH:$PATH; command -v -- "$1"', "hx", program], env={**os.environ, "HX_PATH": path}, stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return True  # not known, so nothing is changed


def installed(program: str) -> bool:
    """does an agent find this program here?"""
    return _there(program, os.environ.get("PATH", ""), int(time.monotonic() // 60))
