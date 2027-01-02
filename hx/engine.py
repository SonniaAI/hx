"""Applies compiled rules to facts, on this machine and without asking anybody.

A program is plain data that the rule compiler has written (see docs/rules.md): rules in groups, each with a head and a list of steps. A fact
is a tuple, its name first: ("remark.sure", 2, 4). The engine applies a group until nothing new follows and goes on to the next one. For
everything that follows it remembers the rule and the facts behind it, so every decision can say why.

What builds up along a network, such as the load of a panel with the panels behind it, is worked out from its ends: a panel waits for those
behind it. Nothing can be worked out for things that wait for each other in a circle, and the engine says which they are.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field
import decimal
from fractions import Fraction
import functools
import math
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


class Facts(dict):
    """name -> rows. Remembers which rows have which value in which place, so that a rule with several conditions does not read everything again for each of them."""

    def __init__(self) -> None:
        super().__init__()
        self.known: dict[tuple[str, int], tuple[int, dict[Any, list[tuple]]]] = {}

    def rows(self, name: str, args: list[Any], env: dict[str, Any]) -> list[tuple]:
        """the rows that can fit, in a fixed order"""
        every = self.get(name, ())
        if len(every) < 2:
            return list(every)
        at, value = -1, None
        for n, a in enumerate(args):
            if isinstance(a, str) and (a[:1] == "?" and a not in env or a == "_"):
                continue
            at, value = n, env[a] if isinstance(a, str) and a[:1] == "?" else a[1] if isinstance(a, list) else a
            break
        size, index = self.known.get((name, at), (0, {}))
        if size != len(every):  # facts are only added, so the number tells whether the index is still right
            index = {}
            for row in sorted(every, key=str):
                if at < len(row):
                    index.setdefault(row[at] if at >= 0 else None, []).append(row)
            self.known[name, at] = (len(every), index)
        return index.get(value, [])

    def put(self, name: str, row: tuple) -> None:
        """one more row; what is remembered about the others stays right"""
        every = self.setdefault(name, set())
        if row in every:
            return
        every.add(row)
        for (n, at), (size, index) in self.known.items():
            if n == name and size == len(every) - 1:
                if at < len(row):
                    bisect.insort(index.setdefault(row[at] if at >= 0 else None, []), row, key=str)
                self.known[n, at] = (len(every), index)


class Undefined(ArithmeticError):
    """a calculation without a result, such as a division by nothing: no condition about it holds"""


def exact(x: Any) -> int | Fraction:
    """A measured number as the rules calculate with it: 0.1 is one tenth, and what is whole is a whole number"""
    f = Fraction(str(x)) if isinstance(x, float) else Fraction(x)
    return f.numerator if f.denominator == 1 else f


PRECISE = decimal.Context(prec=60)
PI = decimal.Decimal("3.14159265358979323846264338327950288419716939937510582097494459230781640628620899")


def decimals(x: int | Fraction) -> decimal.Decimal:
    return PRECISE.divide(decimal.Decimal(x.numerator), decimal.Decimal(x.denominator))


def root(x: int | Fraction) -> int | Fraction:
    if x < 0:
        raise Undefined
    a, b = math.isqrt(x.numerator), math.isqrt(x.denominator)
    return Fraction(a, b) if a * a == x.numerator and b * b == x.denominator else Fraction(PRECISE.sqrt(decimals(x)))


def power(x: int | Fraction, n: int | Fraction) -> int | Fraction:
    if x == 0 and n < 0 or x < 0 and n.denominator != 1:
        raise Undefined
    if n.denominator == 1 and abs(n) <= 64:
        return Fraction(x) ** int(n)
    return 0 if x == 0 else Fraction(PRECISE.power(decimals(x), decimals(n)))


def wave(x: int | Fraction, odd: bool) -> Fraction:
    """the sine (odd) or the cosine of an angle in degrees"""
    x = x % 360
    for at, value in ((0, 0), (30, Fraction(1, 2)), (90, 1), (150, Fraction(1, 2)), (180, 0), (210, Fraction(-1, 2)), (270, -1), (330, Fraction(-1, 2))):
        if (x if odd else (x + 90) % 360) == at:
            return Fraction(value)
    a = PRECISE.divide(PRECISE.multiply(decimals(Fraction(x)), PI), decimal.Decimal(180))
    n, part, total = (1, a, a) if odd else (0, decimal.Decimal(1), decimal.Decimal(1))
    while abs(part) > decimal.Decimal(10) ** -58:
        n += 2
        part = PRECISE.divide(PRECISE.multiply(part, -a * a), decimal.Decimal(n * (n - 1)))
        total = PRECISE.add(total, part)
    return Fraction(total)


def divided(a: int | Fraction, b: int | Fraction) -> Fraction:
    if b == 0:
        raise Undefined
    return Fraction(a) / b


def logarithm(x: int | Fraction, tens: bool) -> Fraction:
    if x <= 0:
        raise Undefined
    return Fraction(PRECISE.log10(decimals(x)) if tens else PRECISE.ln(decimals(x)))


CALCULATE: dict[str, Any] = {  # only programs of language 2 have these
    "/": divided, "root": root, "pow": power, "abs": abs, "max": max, "min": min, "exp": lambda x: Fraction(PRECISE.exp(decimals(x))), "ln": lambda x: logarithm(x, False), "log": lambda x: logarithm(x, True),
    "up": lambda x, by: math.ceil(divided(x, by)) * by, "down": lambda x, by: math.floor(divided(x, by)) * by, "near": lambda x, by: math.floor(divided(x, by) + Fraction(1, 2)) * by,
    "sin": lambda x: wave(x, True), "cos": lambda x: wave(x, False), "tan": lambda x: divided(wave(x, True), wave(x, False))}


def term(x: Any, env: dict[str, Any]) -> Any:
    if isinstance(x, str):
        return env[x] if x[:1] == "?" else x
    if isinstance(x, list):
        if x[0] in ("text", "exact"):
            return x[1] if x[0] == "text" else exact(x[1])
        if x[0] == "pair":  # a new thing out of two: this beam under that load case
            return f"({', '.join(str(term(y, env)) for y in x[1:])})"
        out = (COUNT.get(x[0]) or CALCULATE[x[0]])(*(term(y, env) for y in x[1:]))
        return out.numerator if isinstance(out, Fraction) and out.denominator == 1 else out
    return x


def alike(a: Any, b: Any) -> bool:
    """can the two be compared? 1 is no text, and no True; a fraction and a whole number are both numbers"""
    return type(a) is type(b) or {type(a), type(b)} == {int, Fraction}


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


def solutions(steps: list[Any], at: int, env: dict[str, Any], facts: Facts, behind: list[Fact]) -> Iterator[tuple[dict[str, Any], list[Fact]]]:
    if at == len(steps):
        yield env, behind
        return
    s = steps[at]
    kind = s[0]
    if kind == "is":
        for row in facts.rows(s[1], s[2], env):
            new = match(s[2], row, env)
            if new is not None:
                yield from solutions(steps, at + 1, new, facts, [*behind, (s[1], *row)])
        return
    if kind in ("agg", "set"):
        try:
            value = gathered(s, env, facts) if kind == "agg" else term(s[2], env)
        except Undefined:
            return
        if value is not None and (s[1] not in env or env[s[1]] == value and type(env[s[1]]) is type(value)):  # a value that is known already is compared
            yield from solutions(steps, at + 1, {**env, s[1]: value}, facts, behind)
        return
    if kind == "not":
        ok = not any(match(s[2], row, env) is not None for row in facts.rows(s[1], s[2], env))
    elif kind == "none":
        ok = next(solutions(s[1], 0, env, facts, []), None) is None
    elif kind == "cmp":
        try:
            a, b = term(s[2], env), term(s[3], env)
        except Undefined:
            return
        ok = COMPARE[s[1]](a, b) if alike(a, b) else s[1] == "!="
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


def gathered(s: list[Any], env: dict[str, Any], facts: Facts) -> int | None:
    """count, sum, max or min over the different things that fulfil one of the bodies"""
    _, _, op, value, keys, bodies = s
    found = {(tuple(term(k, e) for k in keys), term(value, e)) for b in bodies for e, _ in solutions(b, 0, env, facts, [])}
    if op == "count":
        return len({k for k, _ in found})
    values = [v for _, v in found]
    if op == "sum":
        return exact(sum(values))
    return (max(values) if op == "max" else min(values)) if values else None


class Circle(ValueError):
    """things that wait for each other: a panel that feeds itself through another one"""

    def __init__(self, way: list[tuple[str, Any]]) -> None:
        self.way = way  # [(what has to be known, of which thing)], the last one the same as the first
        things = list(dict.fromkeys(str(k) for _, k in way))
        what = way[0][0].split("=")[0].split(".")[-1].replace("_", " ")
        super().__init__(f"{' -> '.join([*things, things[0]])} is a circle, so the {what} of these cannot be worked out: what builds up along a network needs a beginning")


def ranked(waits: dict[tuple[str, Any], set[tuple[str, Any]]]) -> dict[tuple[str, Any], int]:
    """how many steps what has to be known is away from the ends of the network. What waits for nothing has 0"""
    rank: dict[tuple[str, Any], int] = {}
    for start in waits:
        if start in rank:
            continue
        way, open_ = {start: None}, [(start, iter(sorted(waits[start], key=str)))]
        while open_:
            x, others = open_[-1]
            for y in others:
                if y in way:
                    here = list(way)
                    raise Circle([*here[here.index(y):], y])
                if y not in rank:
                    way[y] = None
                    open_.append((y, iter(sorted(waits.get(y, ()), key=str))))
                    break
            else:
                rank[x] = max((rank[y] + 1 for y in waits.get(x, ())), default=0)
                del way[x]
                open_.pop()
    return rank


def along(group: list[dict[str, Any]], facts: Facts, why: dict[Fact, tuple[str, list[Fact]]]) -> None:
    """Rules whose result depends on the same result of other things. Each thing is worked out once, after all those that it waits for"""
    waits: dict[tuple[str, Any], set[tuple[str, Any]]] = {}
    for r in group:
        key, mine, needs = r["along"]
        for name, other, steps in needs:
            for env, _ in solutions(steps, 0, {}, facts, []):
                for m in mine:
                    waits.setdefault((m, term(key, env)), set()).add((name, term(other, env)))
    rank = ranked(waits)
    turns: list[dict[str, list[Any]]] = [{} for _ in range(max(rank.values(), default=0) + 1)]
    for (name, key), n in rank.items():
        turns[n].setdefault(name, []).append(key)
    for turn, now in enumerate(turns):
        new = []
        for r in group:
            (name, args), (key, mine, _) = r["then"], r["along"]
            # at first everything that waits for nothing, then only the things whose turn it is
            begin = [{key: k} for k in dict.fromkeys(k for m in mine for k in now.get(m, ()))] if turn and isinstance(key, str) and key[:1] == "?" else [{}]
            for env_ in begin:
                for env, behind in solutions(r["when"], 0, env_, facts, []):
                    try:
                        row = tuple(term(a, env) for a in args)
                    except Undefined:
                        continue
                    if rank.get((name if name in mine else f"{name}={row[-1]}", row[0]), 0) == turn:
                        new.append((name, row, r["rule"], behind))
        for name, row, rule, behind in new:
            facts.put(name, row)
            why.setdefault((name, *row), (rule, behind))


def apply(program: dict[str, Any], given: list[Fact], action: str = "") -> Answer:
    """What follows from the facts. action: what the agent is about to do; locks and reminders that are about it speak if their conditions hold."""
    if program.get("language") not in (1, 2, 3):
        raise ValueError("these rules need a newer version of HX")
    if program.get("plan"):
        raise ValueError("these rules make a plan, and this version of HX applies only rules that decide")
    facts = Facts()
    for name, args in program["things"]:
        facts.setdefault(name, set()).add(tuple(args))
    for name, *args in given:
        facts.setdefault(name, set()).add(tuple(args))
    why: dict[Fact, tuple[str, list[Fact]]] = {}
    for group in program["strata"]:
        if group and "along" in group[0]:
            along(group, facts, why)
            continue
        for _ in range(MOST_ROUNDS):
            new = []
            for r in group:
                name, args = r["then"]
                for env, behind in solutions(r["when"], 0, {}, facts, []):
                    try:
                        row = tuple(term(a, env) for a in args)
                    except Undefined:
                        continue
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
