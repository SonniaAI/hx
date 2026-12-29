"""Turns a call of a tool into the facts that rules speak about.

    refund_order(order_id="A-7", amount=500.01)   ->   ("call.tool", "refund_order"), ("arg.order_id", "a-7"), ("arg.amount", 50001)

The rules come with a map that says for every tool which argument becomes which fact. What the map does not know, or what is of another type than
the tool's own description promises, is not guessed at: the call is refused. A list is looked at one element at a time, so one call can give
several sets of facts, and the rules are applied to each of them. One forbidden recipient among three is enough. The same holds for several
addresses in one text, if a rule compares it with an address.
"""
from __future__ import annotations

from collections.abc import Collection
from decimal import Decimal
import itertools
import math
import re
from typing import Any
import unicodedata

from .engine import Fact

ADDRESS = re.compile(r"""[^\s,;:<>()\[\]"'\\\x00-\x1f]+@[^\s,;:<>()\[\]"'\\\x00-\x1f]+""")
MOST = 1000  # so many combinations of list elements are looked at; a call with more is refused
KINDS = {"text": "a text", "number": "a number", "word": "one of the values in its description", "list": "a list", "object": "an object"}


class Unfit(Exception):
    """the call cannot be checked, so it is refused; the message says why"""


def folded(text: str) -> str:
    """A text as rules compare it: capital letters, wide letters and signs that nobody sees make no difference. The rule compiler does the same with the texts in the rules."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if unicodedata.category(c) != "Cf").strip()


def addresses(text: str) -> list[str]:
    """`x@evil.example,a@example.com` is one text, but a mail server reads two recipients in it, and each of them has to be allowed"""
    return ADDRESS.findall(text)


def compared_with_addresses(program: dict[str, Any]) -> set[str]:
    """the facts that some rule compares with an e-mail address or with the end of one"""
    found: set[str] = set()
    for rule in [r for group in program["strata"] for r in group] + program["locks"]:
        of: dict[str, str] = {}  # variable -> the fact that it is a value of
        said: set[str] = set()

        def visit(x: Any) -> None:
            if not isinstance(x, list):
                return
            texts = [y for part in x[1:] for y in (part if isinstance(part, list) else [part]) if isinstance(y, str)]
            if x and x[0] in ("is", "not") and texts:
                of.update({v: texts[0] for v in texts[1:] if v.startswith("?")})
                found.update([texts[0]] * any("@" in v for v in texts[1:]))
            elif x and x[0] in ("in", "like", "cmp") and any("@" in v for v in texts):
                said.update(v for v in texts if v.startswith("?"))
            for y in x:
                visit(y)

        visit(rule["when"])
        found |= {of[v] for v in said if v in of}
    return found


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


def views(n: dict[str, Any], x: Any, used: set[str], name: str = "", apart: Collection[str] = ()) -> list[list[Fact]]:
    """the facts of one argument: one set of them, or one for every element of a list. apart: the facts of which every address in a text is looked at by itself too"""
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
        return together([views(n["of"][k], v, used, at + k, apart) for k, v in x.items()])
    if kind == "list":
        if not isinstance(x, list):
            raise Unfit(f"`{name}` has to be {KINDS[kind]}.")
        count: list[Fact] = [(n["count"], len(x))] if n.get("count") else []
        if len(x) > MOST:
            raise Unfit(f"`{name}` has {len(x)} elements, and HX looks at {MOST} at most.")
        found = [v for i, e in enumerate(x) for v in views(n["of"], e, used, f"{name}[{i}]", apart)] or [[]]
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
    if not fact:
        return [[]]
    return [[(fact, v)] for v in dict.fromkeys([x] if kind == "word" else [folded(x), *map(folded, addresses(x) if fact in apart else [])])]


def together(parts: list[list[list[Fact]]]) -> list[list[Fact]]:
    """every element of one list with every element of the others"""
    if math.prod(len(p) for p in parts) > MOST:
        raise Unfit(f"The lists in this call give more than {MOST} combinations, and HX has to look at every one. Make several calls.")
    return [[f for part in choice for f in part] for choice in itertools.product(*parts)]


def facts(entry: dict[str, Any], arguments: Any, used: set[str], apart: Collection[str] = ()) -> list[list[Fact]]:
    """entry: what the map says about the tool. used: the facts that the rules look at. apart: those that they compare with addresses"""
    about: list[Fact] = [("call.tool", entry["called"]), ("call.server", entry["server"]), *[("call.reads",)] * bool(entry["reads"]), *[("call.destroys",)] * bool(entry["destroys"])]
    return [[*about, *v] for v in views(entry["args"], {} if arguments is None else arguments, used, apart=apart)]
