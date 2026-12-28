"""`hx engine`: the command line of the library behind the built-in engine, for what HX has no command for (MCP servers, skills, sessions, traces).
It runs in this process, and what it prints goes through voice.py. Its own interface is not offered here: `hx` is the interface."""
from __future__ import annotations

import contextlib
import os
import sys
from typing import Any, TextIO

from .voice import ours

WHAT = ("login", "logout", "mcp", "skills", "sessions", "models", "trace", "stats", "gc", "doctor", "check")
HELP = """hx engine COMMAND ...    the built-in engine: what HX has no command of its own for

    mcp add|remove|list|tools|call   MCP servers for the built-in engine
    skills                           skills that it finds, and where they belong
    models                           models of the service in use
    sessions, trace ID               its sessions, and every request of one as it was sent
    stats, gc                        token use; free the disk space of old sessions
    doctor, check                    is the installation in order, does the service answer

hx engine COMMAND --help shows the options of a command."""


class Said:
    """a stream that puts what the library writes into the words of HX"""

    def __init__(self, inner: TextIO) -> None:
        self.inner = inner

    def write(self, text: str) -> int:
        self.inner.write(ours(text))
        return len(text)

    def writelines(self, lines: Any) -> None:
        for line in lines:
            self.write(line)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def variables() -> None:
    """HX_ENGINE_HOME and the like, as messages name them, reach the library"""
    for name, value in list(os.environ.items()):
        if name.startswith("HX_ENGINE_"):
            os.environ.setdefault("FREEHAND_" + name.removeprefix("HX_ENGINE_"), value)
    os.environ.setdefault("FREEHAND_NO_UPDATE_CHECK", "1")  # it is updated together with HX


def main(words: list[str]) -> int:
    variables()
    if not words or words[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if words[0] not in WHAT:
        print(f"hx engine has no command {words[0]!r}. There are: {', '.join(WHAT)}. A conversation is opened with: hx", file=sys.stderr)
        return 2
    from freehand import cli
    import getpass

    asks = getpass.getpass
    getpass.getpass = lambda prompt="Password: ", stream=None: asks(ours(prompt), stream)  # type: ignore[assignment]
    try:
        with contextlib.redirect_stdout(Said(sys.stdout)), contextlib.redirect_stderr(Said(sys.stderr)):  # type: ignore[type-var]
            return int(cli.main(words) or 0)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 0 if exc.code is None else 1
    finally:
        getpass.getpass = asks
