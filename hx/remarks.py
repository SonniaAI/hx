"""Somebody else reads a change once and says what still has to hold. The pack `remarks` decides which of his remarks the agent gets."""
from __future__ import annotations

from pathlib import PurePosixPath
import re
from typing import Any

from . import twins
from .engine import Fact
from .rules import decide

# The words with which a reviewer sorts his remarks. Whatever else he writes there says nothing to the rules.
FIELDS = {
    "about": ("kind", ("asked", "elsewhere", "belongs", "input", "failure", "kept", "together", "convention", "docs", "tests", "speed", "tidy",
                       "requirement", "measurement", "variant", "reading", "method", "format", "forbidden", "robust")),
    "source": ("source", ("said", "follows", "beyond")),
    "gap": ("gap", ("new", "old")),
    "side": ("side", ("none", "changes")),
}
NAME = re.compile(r"[A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)*")


def read(reply: dict[str, Any], most: int) -> tuple[list[dict[str, Any]], int] | None:
    """What a reviewer has said: his remarks, and how many entries could not be read. Nothing: this is no review. Only an empty list says that there is nothing to remark."""
    given = reply.get("points")
    if not isinstance(given, list):
        return None
    points = [{"point": p} if isinstance(p, str) else p for p in given]
    points = [p for p in points if isinstance(p, dict) and isinstance(p.get("point"), str) and p["point"].strip()]
    return (points[:most], len(given) - len(points)) if points or not given else None


def _names(text: str) -> set[str]:
    """the names of code in a text"""
    return {n.split(".")[-1] for n in NAME.findall(text) if len(n) > 4 and re.search(r"[_A-Z]|\.", n[1:])}


def facts_of(points: list[dict[str, Any]], diff: str, found: list[dict[str, Any]] | None = None, lines: int = 0) -> list[Fact]:
    """what is true of each remark. found: what the change has replaced and still stands elsewhere (twins.py). lines: so many have changed; 0 if that is not known"""
    files = {PurePosixPath(f).name for f in re.findall(r"^\+\+\+ b/(.*)$", diff, re.M)}
    near = _names(" ".join(line[1:] for line in diff.splitlines() if line[:1] in "+-@"))
    out: list[Fact] = []
    for i, p in enumerate(points):
        out.append(("remark", i))
        out.append(("remark.sure", i, min(5, int(p["sure"])) if str(p.get("sure", "")).isdigit() else 1))
        for fact, (key, known) in FIELDS.items():
            if (said := re.sub(r"[^a-z]", "", str(p.get(key, "")).lower())) in known:
                out.append((f"remark.{fact}", i, said))
        where = str(p.get("where", ""))
        mine = _names(f"{p.get('point', '')} {where}")
        out.append(("remark.place", i, "in_change" if any(f in where for f in files) or len(mine & near) >= 2 else "outside"))
        if i < 2:
            out.append(("remark.early", i))
        if twins.speaks_for(p, found or []):
            out.append(("remark.backed", i))
    if lines:
        out.append(("lines.changed", lines))
    if len(points) <= 4:
        out.append(("few_remarks",))
    return out


def sort(points: list[dict[str, Any]], diff: str = "", job: bool = False, found: list[dict[str, Any]] | None = None, lines: int = 0) -> list[dict[str, Any]]:
    """the remarks that count"""
    return [points[i] for i, in sorted(decide("remarks", facts_of(points, diff, found, lines) + [("job",)] * job).all("remark.counts"))]


def noticed(points: list[dict[str, Any]], kept: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """what goes beyond the request and was not carried out, although the reviewer is sure of it: the user hears of it"""
    return [p for p in points if p not in kept and str(p.get("source", "")).lower() == "beyond" and str(p.get("sure", "")).isdigit() and int(p["sure"]) >= 3]
