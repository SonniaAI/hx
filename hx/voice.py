"""The library that runs the built-in engine has dialogues of its own. Here its texts are put into the words of HX: the commands that they
name become commands of HX, paths of its folder are shortened to the file, and its address becomes the address of our documentation.

Only texts of the library go through here. What you, a model or a command has written is never changed.
"""
from __future__ import annotations

import re
from typing import Any

_LIBRARY = "free" + "hand"
_OWN = "login|logout"  # commands that HX has itself
_CHANGES: list[tuple[re.Pattern[str], str]] = [(re.compile(p, re.I), to) for p, to in (
    (rf"(?:git\+)?https?://(?:www\.)?github\.com/[\w.-]+/{_LIBRARY}[^\s)\]`'\",]*", "https://hx.sonnia.ai/docs/models/"),
    (rf"{_LIBRARY}-ai\[vertex\]", "google-auth"),
    (rf"(?:~|\$HOME|/[^\s`'\":]*)?/?\.{_LIBRARY}/(?:[^\s`'\":/]+/)*([^\s`'\":/]+)", r"\1"),
    (rf"(?:~|\$HOME|/[^\s`'\":]*)?/?\.{_LIBRARY}\b/?", "its folder"),
    (rf"`{_LIBRARY}`", "`hx`"),
    (rf"\b{_LIBRARY}(?= \d+\.\d)", "hx engine"),
    (rf"`{_LIBRARY} update`", "`uv tool upgrade sonnia-hx`"),
    (rf"usage: {_LIBRARY}\b", "usage: hx engine"),
    (rf"\b{_LIBRARY} (?={_OWN})", "hx "),
    (rf"\b{_LIBRARY} (?=-c\b|-p\b|--resume\b)", "hx "),
    (rf"(?<![\w-]){_LIBRARY} (?=(?:mcp|skills|sessions|models|trace|stats|gc|doctor|check|--provider|--key-env)\b|--(?:provider|key-env)\b)", "hx engine "),
    (rf"\b{_LIBRARY.upper()}_(\w+)", r"HX_ENGINE_\1"),
    (rf"\b{_LIBRARY}-(?=[\w{{])", "hx-"),
    (rf"{_LIBRARY}", "HX"))]


def ours(text: str) -> str:
    """a text of the library in the words of HX"""
    if _LIBRARY not in text.lower():
        return text
    for pattern, to in _CHANGES:
        text = pattern.sub(to, text)
    return text


def ours_in(x: Any) -> Any:
    """the same for what the library hands to the screen: text, styled text, tables, groups, lists of rows"""
    from rich.console import Group
    from rich.markdown import Markdown
    from rich.padding import Padding
    from rich.table import Table
    from rich.text import Text

    if isinstance(x, str):
        return ours(x)
    if isinstance(x, Text):
        if _LIBRARY not in x.plain.lower():
            return x
        whole = [s for s in x.spans if s.start == 0 and s.end >= len(x.plain)]  # a style in the middle of a changed sentence has lost its place
        out = Text(ours(x.plain), style=x.style, justify=x.justify, overflow=x.overflow, no_wrap=x.no_wrap)
        for s in whole:
            out.stylize(s.style)
        return out
    if isinstance(x, Table):
        x.title, x.caption = ours_in(x.title), ours_in(x.caption)
        for column in x.columns:
            column.header, column.footer = ours_in(column.header), ours_in(column.footer)
            column._cells = [ours_in(c) for c in column._cells]
        return x
    if isinstance(x, Group):
        return Group(*[ours_in(r) for r in x.renderables], fit=x.fit)
    if isinstance(x, Padding):
        x.renderable = ours_in(x.renderable)
        return x
    if isinstance(x, Markdown):
        return Markdown(ours(x.markup)) if type(x) is Markdown and _LIBRARY in x.markup.lower() else x
    if isinstance(x, (list, tuple)):
        return type(x)(ours_in(y) for y in x)
    return x


def of_library(depth: int = 2) -> bool:
    """Has the library called the function that asks this? `say` is left out: it has a filter of its own, and HX says things through it as well."""
    import sys

    f = sys._getframe(depth)
    return str(f.f_globals.get("__name__") or "").partition(".")[0] == _LIBRARY and f.f_code.co_name != "say"


def dress(module: Any) -> None:
    """What this module of the library prints or asks before the screen is there"""
    import builtins

    if getattr(module, "hx_dressed", False):
        return
    module.hx_dressed = True
    module.print = lambda *a, **k: builtins.print(*map(ours_in, a), **k)
    select = module.startup_select
    module.startup_select = lambda title, rows, *a, **k: select(ours(title), ours_in(rows), *a, **{n: ours(v) if isinstance(v, str) else v for n, v in k.items()})
