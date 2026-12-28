"""One answer out of several, block by block, without a model. The first one stays as it is. Of every further one the pack `joining` keeps what is not said already."""
from __future__ import annotations

import re

from .engine import Fact
from .rules import decide

KEY = re.compile(
    r"`([^`\n]{2,120})`"
    r"|\b([A-Za-z_$][\w$]*(?:(?:\.|->|::|/)[\w$-]+)+)\b"
    r"|\b([a-z]+_\w+|[a-z]+[A-Z]\w+|[A-Z]{2,}[A-Z_\d]+|[A-Z][a-z]+[A-Z]\w+)\b"
    r"|(?<![\w.])(\d[\d,.]*\s?(?:ms|µs|us|ns|s|sec|seconds|minutes|min|hours|KB|KiB|MB|MiB|GB|bytes|B|px|%|lines|tests?)?)\b"
    r"|[\"“]([^\"”\n]{4,100})[\"”]"
)


def _plain(text: str) -> str:
    return re.sub(r"[\s`*]+", " ", text).strip().lower()


def _sentences(text: str) -> list[str]:
    out = []
    for line in re.split(r"\n\s*\n|\n(?=\s*(?:[-*+]|\d+[.)]|#|\|))", text):
        line = " ".join(line.split())
        if line and not line.startswith("#") and not re.fullmatch(r"[|\s:-]+", line):
            out += [s.strip() for s in re.split(r"(?<=[.!?;])\s+(?=[A-Z`*(\"“])", line) if len(s) > 25]
    return out


def _names(text: str) -> set[str]:
    """what a sentence names exactly: code, paths, values, quoted words"""
    found = (_plain(next(g for g in m.groups() if g)).strip(" .,:;()") for m in KEY.finditer(text))
    return {k for k in found if len(k) > 1}


def _lines(output: str) -> set[str]:
    body = re.sub(r"^```[\w-]*\n|```$", "", output).strip("\n")
    return set([_plain(x) for x in body.splitlines() if len(_plain(x)) > 7][:40])


def _blocks(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for part in re.split(r"(```[\w-]*\n.*?```)", text, flags=re.S):
        if part.startswith("```"):
            out.append(("output", part))
            continue
        for block in re.split(r"\n\s*\n|\n(?=#)|(?<=\n)(?=#)", part):
            block = block.strip("\n")
            if block.lstrip().startswith("#"):
                head, _, rest = block.partition("\n")
                out.append(("heading", head))
                if rest.strip():
                    out.append(("paragraph", rest))
            elif block.strip():
                out.append(("paragraph", block))
    return out


def join(drafts: list[str]) -> str:
    text = drafts[0].rstrip()
    for number, draft in enumerate(drafts[1:], 2):
        low = _plain(text)
        words = set(re.findall(r"[\w$.%/-]+", low))
        said = [set(re.findall(r"\w{3,}", t.lower())) for kind, t in _blocks(text) if kind != "heading"]

        def known(key: str) -> bool:
            if key in low or (len(key) > 30 and (key[:30] in low or key[-30:] in low)):
                return True
            return " " in key and sum(w in words for w in key.split()) >= 0.75 * len(key.split())

        blocks = _blocks(draft)
        facts: list[Fact] = []
        head = None
        for i, (kind, t) in enumerate(blocks):
            facts += [("block", i), ("block.kind", i, kind)]
            if kind == "heading":
                head = i
                continue
            keys = _lines(t) if kind == "output" else set().union(*(_names(s) for s in _sentences(t + "\n") or [t]))
            mine = set(re.findall(r"\w{3,}", t.lower()))
            share = int(100 * max((len(mine & other) for other in said), default=0) / max(1, len(mine)))
            facts += [("block.news", i, sum(not known(k) for k in keys)), ("block.overlap", i, share)]
            if head is not None:
                facts.append(("block.heading", i, head))
        keep = sorted(i for i, in decide("joining", facts).all("block.kept"))
        if any(blocks[i][0] != "heading" for i in keep):
            title = "Second, independent investigation" if number == 2 else "Another independent investigation"
            text += f"\n\n---\n\n# {title}\n\n" + "\n\n".join(blocks[i][1] for i in keep)
    return text
