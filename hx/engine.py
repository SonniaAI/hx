"""Applies compiled rules to facts, on this machine and without asking anybody.

A program is plain data that the rule compiler has written (see docs/rules.md): rules in groups, each with a head and a list of steps. A fact
is a tuple, its name first: ("remark.sure", 2, 4). The engine applies a group until nothing new follows and goes on to the next one. For
everything that follows it remembers the rule and the facts behind it, so every decision can say why.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import functools
import operator
import re
from typing import Any, Iterator

Fact = tuple[Any, ...]
COMPARE = {"=": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
COUNT = {"+": operator.add, "-": operator.sub, "*": operator.mul}
MOST_ROUNDS = 10_000


@functools.lru_cache(maxsize=4096)
def pattern(text: str) -> re.Pattern:
    """* stands for anything, also for nothing, ? for one character"""
    return re.compile("".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in text), re.S)


@dataclass
class Fired:
    """a lock or a reminder that speaks"""

    rule: str
    kind: str
    say: str
    because: list[Fact] = field(default_factory=list)
    swap: dict[str, Any] | None = None  # {"old": ["npm *"], "new": "pnpm *"}: what runs in place of what


@dataclass
class Answer:
    facts: dict[str, set[tuple]]
    why: dict[Fact, tuple[str, list[Fact]]]  # what follows -> (rule, the facts behind it)
    fired: list[Fired] = field(default_factory=list)

    def all(self, name: str) -> list[tuple]:
        return sorted(self.facts.get(name, ()), key=str)

    def has(self, name: str, *args: Any) -> bool:
        return args in self.facts.get(name, ())

    def one(self, name: str, default: Any = None) -> Any:
        """the value of a fact that has only one"""
        got = self.all(name)
        return got[0][-1] if got and got[0] else default

    def reason(self, fact: Fact, depth: int = 4) -> list[str]:
        """the names of the rules that led to a fact, the last one first"""
        if fact not in self.why or depth == 0:
            return []
        rule, behind = self.why[fact]
        return list(dict.fromkeys([rule, *(r for b in behind for r in self.reason(b, depth - 1))]))


def term(x: Any, env: dict[str, Any]) -> Any:
    if isinstance(x, str):
        return env[x] if x[:1] == "?" else x
    if isinstance(x, list):
        return x[1] if x[0] == "text" else COUNT[x[0]](term(x[1], env), term(x[2], env))
    return x


def match(args: list[Any], row: tuple, env: dict[str, Any]) -> dict[str, Any] | None:
    if len(args) != len(row):
        return None
    new = env
    for a, v in zip(args, row):
        if isinstance(a, str) and a[:1] == "?":
            if a in new:
                if new[a] != v or type(new[a]) is not type(v):
                    return None
            else:
                if new is env:
                    new = dict(env)
                new[a] = v
        elif a == "_":
            continue
        else:
            w = a[1] if isinstance(a, list) else a
            if w != v or type(w) is not type(v):
                return None
    return new


def solutions(steps: list[Any], at: int, env: dict[str, Any], facts: dict[str, set[tuple]], behind: list[Fact]) -> Iterator[tuple[dict[str, Any], list[Fact]]]:
    if at == len(steps):
        yield env, behind
        return
    s = steps[at]
    kind = s[0]
    if kind == "is":
        rows = facts.get(s[1], ())
        for row in rows if len(rows) < 2 else sorted(rows, key=str):
            new = match(s[2], row, env)
            if new is not None:
                yield from solutions(steps, at + 1, new, facts, [*behind, (s[1], *row)])
        return
    if kind in ("agg", "set"):
        value = gathered(s, env, facts) if kind == "agg" else term(s[2], env)
        if value is not None and (s[1] not in env or env[s[1]] == value and type(env[s[1]]) is type(value)):  # a value that is known already is compared
            yield from solutions(steps, at + 1, {**env, s[1]: value}, facts, behind)
        return
    if kind == "not":
        ok = not any(match(s[2], row, env) is not None for row in facts.get(s[1], ()))
    elif kind == "none":
        ok = next(solutions(s[1], 0, env, facts, []), None) is None
    elif kind == "cmp":
        a, b = term(s[2], env), term(s[3], env)
        ok = (type(a) is type(b)) and COMPARE[s[1]](a, b) or s[1] == "!=" and type(a) is not type(b)
    elif kind == "in":
        a = term(s[1], env)
        ok = any(a == v and type(a) is type(v) for v in s[2])
    elif kind == "like":
        a = term(s[1], env)
        ok = isinstance(a, str) and any(pattern(p).fullmatch(a) for p in ([s[2]] if isinstance(s[2], str) else s[2]))
    else:
        raise ValueError(f"this version of HX does not know the step {kind!r}")
    if ok:
        yield from solutions(steps, at + 1, env, facts, behind)


def gathered(s: list[Any], env: dict[str, Any], facts: dict[str, set[tuple]]) -> int | None:
    """count, sum, max or min over the different things that fulfil one of the bodies"""
    _, _, op, value, keys, bodies = s
    found = {(tuple(term(k, e) for k in keys), term(value, e)) for b in bodies for e, _ in solutions(b, 0, env, facts, [])}
    if op == "count":
        return len({k for k, _ in found})
    values = [v for _, v in found]
    if op == "sum":
        return sum(values)
    return (max(values) if op == "max" else min(values)) if values else None


def apply(program: dict[str, Any], given: list[Fact], action: str = "") -> Answer:
    """What follows from the facts. action: what the agent is about to do; locks and reminders that are about it speak if their conditions hold."""
    if program.get("language") != 1:
        raise ValueError("these rules need a newer version of HX")
    if program.get("plan"):
        raise ValueError("these rules make a plan, and this version of HX applies only rules that decide")
    facts: dict[str, set[tuple]] = {}
    for name, args in program["things"]:
        facts.setdefault(name, set()).add(tuple(args))
    for name, *args in given:
        facts.setdefault(name, set()).add(tuple(args))
    why: dict[Fact, tuple[str, list[Fact]]] = {}
    for group in program["strata"]:
        for _ in range(MOST_ROUNDS):
            new = []
            for r in group:
                name, args = r["then"]
                for env, behind in solutions(r["when"], 0, {}, facts, []):
                    row = tuple(term(a, env) for a in args)
                    if row not in facts.get(name, ()):
                        new.append((name, row, r["rule"], behind))
            if not new:
                break
            for name, row, rule, behind in new:
                facts.setdefault(name, set()).add(row)
                why.setdefault((name, *row), (rule, behind))
        else:
            raise ValueError("these rules have no end")
    out = Answer(facts, why)
    if action:
        spoken = set()
        for r in program["locks"]:
            if action in r["on"] and r["rule"] not in spoken:
                got = next(solutions(r["when"], 0, {}, facts, []), None)
                if got is not None:
                    spoken.add(r["rule"])
                    out.fired.append(Fired(r["rule"], r["kind"], r["say"], got[1], r.get("swap")))
    return out
