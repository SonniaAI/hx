"""The rule packs that decide in HX. The coding pack comes with HX and lies in this folder. Rules of your own and of
your team come from your account (account.py). All of them are applied on this machine (engine.py)."""
from __future__ import annotations

import functools
import json
from importlib.resources import files
from typing import Any

from .engine import Answer, Fact, apply


@functools.lru_cache(maxsize=None)
def coding() -> dict[str, Any]:
    """{"name", "version", "packs": {"steps": {"about", "text", "rules": [{"name", "kind", "reads"}], "program"}}}"""
    return json.loads((files(__package__) / "packs" / "coding.json").read_text(encoding="utf-8"))


def decide(pack: str, facts: list[Fact]) -> Answer:
    return apply(coding()["packs"][pack]["program"], facts)
