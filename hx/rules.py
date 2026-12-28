"""The rule packs that decide in HX. The coding pack comes with HX and lies in this folder. Rules of your own and of
your team come from your account (account.py). All of them are applied on this machine (engine.py)."""
from __future__ import annotations

import functools
import json
from importlib.resources import files
from typing import Any

from .engine import Answer, Fact, apply


COLOURS = {"head": "1", "note": "2", "lock": "1;31", "ask": "1;33", "remind": "1;34", "key": "35", "act": "36", "thing": "36", "value": "32", "say": "3"}


def painted(text: str, marks: list[Any], colours: bool = True) -> str:
    """a text of rules with its words in colours. marks: [from, to, what it is]"""
    if not colours:
        return text
    out, at = [], 0
    for a, b, c in marks:
        if a < at or c not in COLOURS:
            continue
        out += [text[at:a], f"\x1b[{COLOURS[c]}m{text[a:b]}\x1b[0m"]
        at = b
    return "".join(out) + text[at:]


@functools.lru_cache(maxsize=None)
def coding() -> dict[str, Any]:
    """{"name", "version", "packs": {"steps": {"about", "text", "marks", "rules": [{"name", "kind", "reads"}], "program"}}}"""
    return json.loads((files(__package__) / "packs" / "coding.json").read_text(encoding="utf-8"))


def questions() -> list[str]:
    """the rules of the safety pack that ask, which you can answer for good"""
    return sorted({k["rule"] for k in coding()["packs"]["safety"]["program"]["locks"] if k["kind"] == "ask"})


def safety_question(name: str) -> str:
    """the whole name of one: push is Pushing, cloud is Cloud accounts. Nothing if it is none, or could be several"""
    said = name.strip().lower().replace("_", " ")
    said = {"lose work": "losing work", "local history": "changing history"}.get(said, said)  # as they were called in 0.3
    fits = [q for q in questions() if q.lower() == said] or [q for q in questions() if said and any(w.startswith(said) for w in (q.lower(), *q.lower().split()))]
    return fits[0] if len(fits) == 1 else ""


def decide(pack: str, facts: list[Fact]) -> Answer:
    return apply(coding()["packs"][pack]["program"], facts)
