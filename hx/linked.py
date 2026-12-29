"""Changes next to a snapshot. Only inspect metadata for links a command names.

Git records the link itself, not what it points to. The target and its metadata
live only for the duration of one command. Never open, back up or restore it.
"""
from __future__ import annotations

import re
import stat
from pathlib import Path

from .shell import read

Stamp = tuple[int, ...]
Observation = dict[str, tuple[Path, Stamp]]


def _stamp(path: Path) -> Stamp | None:
    try:
        s = path.lstat()
    except FileNotFoundError:
        return ()  # a write through a dangling link may create a file
    except OSError:
        return None
    if not stat.S_ISREG(s.st_mode):
        return None
    # A read alone can update atime.
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def before(folder: Path, links: set[str], command: str) -> Observation:
    if not links or not command:
        return {}
    out: Observation = {}
    try:
        names = set(read(command, folder).names)
        # A script may name a link as a quoted string, not as a shell argument.
        # Scan the two quote styles separately, so a script in double quotes can
        # include a single-quoted filename under a linked directory (and vice versa).
        for quote in ("'", '"'):
            names.update(re.findall(rf"{quote}([^{quote}\n\x00]{{1,4096}}){quote}", command))
    except (OSError, ValueError, RecursionError):
        return out
    for name in names:
        if not name or len(name) > 4096:
            continue
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts or not any(str(p) in links for p in (rel, *rel.parents)):
            continue
        try:
            path = (folder / rel).resolve()
        except (OSError, ValueError, RuntimeError):  # missing access or a link loop
            continue
        if not path.is_relative_to(folder) and (stamp := _stamp(path)) is not None:
            out[str(rel)] = (path, stamp)
    return out


def changed(seen: Observation) -> set[str]:
    # Compare the same target even if the command replaced or removed the link itself.
    return {name for name, (path, was) in seen.items() if (now := _stamp(path)) is not None and now != was}
