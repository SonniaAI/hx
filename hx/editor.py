"""One editor for the command line and the terminal. Never pass a failed edit to the rule checker."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess

MISSING = "No editor was found. Set EDITOR to the one that you use, for example: export EDITOR=nano"


def command() -> list[str]:
    wanted = os.environ.get("VISUAL") or os.environ.get("EDITOR") or next((e for e in ("vi", "nano", "vim") if shutil.which(e)), "")
    try:
        words = shlex.split(wanted)
    except ValueError:
        return []
    return words if words and shutil.which(words[0]) else []


def edit(path: Path, words: list[str]) -> str:
    """An error to show, or the empty string on success. Arguments may include spaces; no shell is involved."""
    try:
        status = subprocess.call([*words, str(path)])
    except OSError as exc:
        return f"Could not start the editor: {exc}. Nothing was saved."
    if status:
        return f"The editor exited with status {status}. Nothing was saved. Your draft is at {path}."
    if not path.is_file():
        return "The editor removed the rules file. Nothing was saved."
    return ""
