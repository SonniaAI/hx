"""Questions that wait for you. If a rule asks and the agent's program cannot put the question to you, the call is refused and gets a number.
`hx gateway allow 3` lets the same call with the same arguments through, once, within a day.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import time
from typing import Any

from . import place

DAY_S = 86400


def key_of(server: str, tool: str, mark: str, arguments: Any) -> str:
    """the same tool, the same description, the same arguments"""
    return hashlib.sha256(json.dumps([server, tool, mark, arguments], sort_keys=True).encode()).hexdigest()


class Waiting:
    def __init__(self, folder: Path | None = None) -> None:
        self.path = (folder or place.home() / "gateway") / "waiting.json"

    @contextmanager
    def _all(self) -> Iterator[dict[str, Any]]:
        """the questions, while nobody else changes them. A file that cannot be read allows nothing"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w") as f:
            try:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX)
            except ImportError:
                pass
            d = place.read(self.path)
            old = json.dumps(d)
            d = {"last": int(d.get("last") or 0), "calls": [c for c in d.get("calls") or [] if time.time() - c["time"] < DAY_S]}
            yield d
            if json.dumps(d) != old:
                place.write(self.path, d, private=True)

    def ask(self, key: str, call: str, rules: list[list[str]]) -> dict[str, Any]:
        """rules: [name of the rules, rule, what it says]. The same call keeps its number"""
        with self._all() as d:
            for c in d["calls"]:
                if c["key"] == key and c["rules"] == rules and c["state"] != "allowed":
                    return dict(c)
            d["last"] += 1
            d["calls"] = [c for c in d["calls"] if c["key"] != key] + [{"number": d["last"], "time": time.time(), "state": "waiting", "key": key, "call": call, "rules": rules}]
            return dict(d["calls"][-1])

    def take(self, key: str, rules: list[list[str]]) -> bool:
        """Whether you have allowed this call for all of these rules. That is used up with it"""
        with self._all() as d:
            for c in d["calls"]:
                if c["key"] == key and c["state"] == "allowed" and all(r in c["rules"] for r in rules):
                    d["calls"].remove(c)
                    return True
        return False

    def give_back(self, key: str, call: str, rules: list[list[str]]) -> None:
        """the call has not reached the server, so what you have allowed still holds"""
        number = self.ask(key, call, rules)["number"]
        self.answer(number, True)

    def answer(self, number: int, yes: bool) -> dict[str, Any] | None:
        with self._all() as d:
            for c in d["calls"]:
                if c["number"] == number:
                    c.update(state="allowed" if yes else "refused", time=time.time())
                    return dict(c)
        return None

    def list(self) -> list[dict[str, Any]]:
        with self._all() as d:
            return [dict(c) for c in d["calls"]]
