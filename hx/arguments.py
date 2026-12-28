"""Turns a call of a tool into the facts that rules speak about.

    refund_order(order_id="A-7", amount=500.01)   ->   ("call.tool", "refund_order"), ("arg.order_id", "a-7"), ("arg.amount", 50001)

The rules come with a map that says for every tool which argument becomes which fact. What the map does not know, or what is of another type than
the tool's own description promises, is not guessed at: the call is refused. A list is looked at one element at a time, so one call can give
several sets of facts, and the rules are applied to each of them. One forbidden recipient among three is enough.
"""
from __future__ import annotations

from decimal import Decimal
import itertools
import math
from typing import Any
import unicodedata

from .engine import Fact

MOST = 1000  # so many combinations of list elements are looked at; a call with more is refused
KINDS = {"text": "a text", "number": "a number", "word": "one of the values in its description", "list": "a list", "object": "an object"}


class Unfit(Exception):
    """the call cannot be checked, so it is refused; the message says why"""


def folded(text: str) -> str:
    """A text as rules compare it: capital letters, wide letters and signs that nobody sees make no difference. The rule compiler does the same with the texts in the rules."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if unicodedata.category(c) != "Cf").strip()


def number(x: Any, unit: str, name: str, used: bool) -> int | None:
    """A whole number, or hundredths. Nothing if it has more decimals than rules can see and no rule looks at it"""
    if isinstance(x, bool) or not isinstance(x, (int, float)) or isinstance(x, float) and not math.isfinite(x):
        raise Unfit(f"`{name}` has to be a number.")
    if isinstance(x, int):
        return x * 100 if unit == "hundredths" else x
    exact = Decimal(repr(x)).scaleb(2 if unit == "hundredths" else 0)  # 500.01 is meant as it is written, not as the machine keeps it
    if exact == int(exact):
        return int(exact)
    if unit != "hundredths":
        raise Unfit(f"`{name}` has to be a whole number.")
    if used:
        raise Unfit(f"`{name}` has more than two decimals, and a rule looks at it.")
    return None


def views(n: dict[str, Any], x: Any, used: set[str], name: str = "") -> list[list[Fact]]:
    """the facts of one argument: one set of them, or one for every element of a list"""
    if x is None and n.get("null"):
        return [[]]
    kind, fact = n["kind"], n.get("fact", "")
    if kind == "any":
        return [[]]
    if kind == "object":
        if not isinstance(x, dict):
            raise Unfit(f"`{name}` has to be {KINDS[kind]}." if name else "The arguments have to be an object.")
        at = f"{name}." if name else ""
        for k in x:
            if k not in n["of"]:
                raise Unfit(f"The description of the tool knows no argument `{at}{k}`.")
        for k in n["need"]:
            if k not in x:
                raise Unfit(f"`{at}{k}` is missing.")
        return together([views(n["of"][k], v, used, at + k) for k, v in x.items()])
    if kind == "list":
        if not isinstance(x, list):
            raise Unfit(f"`{name}` has to be {KINDS[kind]}.")
        count: list[Fact] = [(n["count"], len(x))] if n.get("count") else []
        if len(x) > MOST:
            raise Unfit(f"`{name}` has {len(x)} elements, and HX looks at {MOST} at most.")
        found = [v for i, e in enumerate(x) for v in views(n["of"], e, used, f"{name}[{i}]")] or [[]]
        return [[*count, *v] for v in dict.fromkeys(map(tuple, found))]
    if kind == "number":
        value = number(x, n.get("unit", ""), name, fact in used)
        return [[(fact, value)] if fact and value is not None else []]
    if n.get("bool"):
        if not isinstance(x, bool):
            raise Unfit(f"`{name}` has to be true or false.")
        return [[(fact, "true" if x else "false")] if fact else []]
    if not isinstance(x, str) or kind == "word" and x not in n["values"]:
        raise Unfit(f"`{name}` has to be {KINDS[kind]}.")
    return [[(fact, x if kind == "word" else folded(x))] if fact else []]


def together(parts: list[list[list[Fact]]]) -> list[list[Fact]]:
    """every element of one list with every element of the others"""
    if math.prod(len(p) for p in parts) > MOST:
        raise Unfit(f"The lists in this call give more than {MOST} combinations, and HX has to look at every one. Make several calls.")
    return [[f for part in choice for f in part] for choice in itertools.product(*parts)]


def facts(entry: dict[str, Any], arguments: Any, used: set[str]) -> list[list[Fact]]:
    """entry: what the map says about the tool. used: the facts that the rules look at"""
    about: list[Fact] = [("call.tool", entry["called"]), ("call.server", entry["server"]), *[("call.reads",)] * bool(entry["reads"]), *[("call.destroys",)] * bool(entry["destroys"])]
    return [[*about, *v] for v in views(entry["args"], {} if arguments is None else arguments, used)]
