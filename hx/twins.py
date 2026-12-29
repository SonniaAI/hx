"""What a change has replaced in one place and what still stands elsewhere: the old name that somebody else uses, the same wrong word in another message, the same line in a second function.

No model takes part. It is a search for the replaced line, name or phrase in the files as they are now. What stands in many places is too common to mean anything.
"""
from __future__ import annotations

from collections import Counter
import difflib
from pathlib import PurePosixPath
import re
from typing import Any

from .marks import Marks, NoMark

MANY = 20  # places: what stands in more is common
MOST = 40  # so many things are searched for
WORD = re.compile(r"\w+|[^\w\s]")


def _flat(line: str) -> str:
    return " ".join(line.split())


def hunks(diff: str) -> list[tuple[list[str], list[str]]]:
    """(removed lines, added lines) of every place, without the context"""
    out: list[tuple[list[str], list[str]]] = []
    for line in diff.splitlines():
        if line.startswith("@@"):
            out.append(([], []))
        elif out and line[:1] == "-" and not line.startswith("--- "):
            out[-1][0].append(line[1:])
        elif out and line[:1] == "+" and not line.startswith("+++ "):
            out[-1][1].append(line[1:])
    return out


def replaced(diff: str) -> list[tuple[str, str]]:
    """("line", "name" or "phrase", the old text)"""
    out: dict[tuple[str, str], None] = {}
    for removed, added in hunks(diff):
        stays = {_flat(a) for a in added}
        for old in removed:
            text = _flat(old)
            if len(text) >= 10 and re.search(r"[A-Za-z]{3}", text) and text not in stays:
                out["line", old.strip()] = None
            new = max(added, key=lambda a: difflib.SequenceMatcher(None, old, a).ratio(), default="")
            if not new or difflib.SequenceMatcher(None, old, new).ratio() < 0.5:
                continue
            a, b = WORD.findall(old), WORD.findall(new)
            for how, i, j, _, _ in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                words = a[i:j]
                if how not in ("replace", "delete"):
                    continue
                if len(words) == 1 and re.fullmatch(r"[A-Za-z_]\w{4,}", words[0]) and words[0] not in b:
                    out["name", words[0]] = None
                elif len(words) > 1 and sum(w.isalpha() for w in words) > 1 and (m := re.search(r"\s*".join(map(re.escape, words)), old)):
                    out["phrase", m[0]] = None
    return list(out)[:MOST]


def left(marks: Marks, state: str, diff: str) -> list[dict[str, Any]]:
    """[{"kind", "text": what was replaced, "places": [(file, line number, the line)]}] for what still stands somewhere in this state of the files"""
    new = Counter(_flat(a) for _, added in hunks(diff) for a in added)
    out = []
    for kind, text in replaced(diff):
        places = []
        for file, number, line in marks.find(state, text, word=kind == "name"):
            flat = _flat(line)
            if kind == "line" and flat != _flat(text) or new[flat]:
                continue
            places.append((file, number, line.strip()[:200]))
        if 0 < len(places) <= MANY:
            out.append({"kind": kind, "text": text, "places": places})
    return out


def search(marks: Marks, state: str, diff: str) -> list[dict[str, Any]] | None:
    """the same, or None if it cannot be known"""
    try:
        return left(marks, state, diff)
    except NoMark:
        return None


def speaks_for(point: dict[str, Any], found: list[dict[str, Any]]) -> bool:
    """Does the search confirm a remark about the same fault in another place? It names a file in which something of what was replaced still stands."""
    said = f"{point.get('point', '')} {point.get('where', '')}"
    names = set(re.findall(r"[\w.-]+\.\w+", said))
    return any(PurePosixPath(file).name in names for f in found for file, _, _ in f["places"])
