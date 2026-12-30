"""What rules say to a command or to a changed file, worked out from the text alone. Nothing is run and no file is read.

The guard uses the first half for what really happens. The second half answers for examples: would these rules stop `npm install`?
"""
from __future__ import annotations

import re
from typing import Any

from .engine import Fact, apply
from .shell import Read, read

COMMANDS = ("command.runs", "run", "passed", "file.written_by")  # facts that rules compare with commands


def named(program: dict[str, Any], fact: str) -> dict[str, bool]:
    """The names that the rules compare a fact with, such as the file in `if x exists`, and whether a star in it stands for anything or for itself"""
    out: dict[str, bool] = {}

    def visit(steps: Any) -> None:
        if not isinstance(steps, list):
            return
        holds = {x[2][-1] for x in steps if isinstance(x, list) and x[:1] in (["is"], ["not"]) and x[1:2] == [fact]}
        out.update({x: False for x in holds if isinstance(x, str) and x[:1] != "?"})
        for x in steps:
            if isinstance(x, list) and x[:1] in (["in"], ["like"]) and x[1] in holds:
                out.update({t: x[0] == "like" for t in ([x[2]] if isinstance(x[2], str) else x[2])})
            visit(x)

    for rule in [r for group in program["strata"] for r in group] + program["locks"]:
        visit(rule["when"])
    return out


def commands(programs: Any) -> dict[str, bool]:
    """the commands that rules name, and whether a star in them stands for anything"""
    return {t: star for p in programs for fact in COMMANDS for t, star in named(p, fact).items()}


def views(got: Read, known: list[Fact]) -> list[list[Fact]]:
    """The facts about a line: as a whole, and for every command in it. `make format && git commit`: what stands before a command has run when that one begins"""
    whole = Read(got.runs, got.names, began=[x for r in got.parts for x in r.began], ended=[x for r in got.parts for x in r.ended])
    return [[*(("command.runs", x) for x in r.runs), *(("command.names", x) for x in r.names), *(("run", x) for x in r.began), *(("passed", x) for x in r.ended), *known] for r in ([got] if len(got.parts) < 2 else [whole, *got.parts])]


def says(program: dict[str, Any], example: str) -> list[dict[str, str]]:
    """The rules that speak if an agent does this at the very beginning of a request: a command as it is typed, or `change a/b.py`, `create a/b.py`, `delete a/b.py`"""
    if m := re.fullmatch(r"(change|create|delete) (\S+)", example.strip()):
        name = m[2].removeprefix("./")
        facts: list[list[Fact]] = [[("file", name), ("file.path", name, name), *[("file.new", name)] * (m[1] == "create"), *[("file.deleted", name)] * (m[1] == "delete"), ("files_changed", 0), ("minutes", 0)]]
        action = "edit"
    else:
        facts, action = views(read(example, "/project", wanted=commands([program])), [("command.text", example), ("files_changed", 0), ("minutes", 0), ("request.kind", "change")]), "command"
    fired = {(f.rule, f.kind): f for x in reversed(facts) for f in apply(program, x, action).fired}
    return [{"rule": rule, "kind": kind} for rule, kind in fired]
