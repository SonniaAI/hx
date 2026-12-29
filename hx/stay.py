"""A long job ends when the pack `ending` says so, not when the agent stops.

To hand in, the agent fills in a form: every requirement of the task, how it stands, and a command that shows it. HX runs these commands
itself. The rules decide from that whether the work is accepted, and if not, how the agent is told to go on: with the open points, on
another way, or afresh.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

from .engine import Fact
from .rules import decide
from .words import text

SAY = {
    "go_on": """Not accepted yet: the task counts only if every requirement holds. Open:

{open}

Work on these now, on all of them, one after the other, before you hand in again. There are {left} left, and the number of steps does not matter. For what nothing shows yet, build the check that a checker would build from the task's text, and run it.""",
    "other_way": """Not accepted yet, and the open points are no fewer than before. Open:

{open}

The way so far does not get there. Before you go on, write down three quite different ways to meet these points (another method, another tool, another reading of the material) with what speaks for each. Take the best one and carry it through. There are {left} left. Then hand in again.""",
    "afresh": """Not accepted yet, twice in a row without progress. Open:

{open}

Keep a copy of what holds. Then read the task again from the top as if somebody else had done the work so far: which assumption was never checked, which part of the material was never opened? Start from there. There are {left} left. Then hand in again.""",
}
WHY = {
    "unmet": "you say it is not met",
    "refused": "refused by a rule or by the user",
    "unproven": "nothing shows it",
    "claimed": "you say it is met, but your command does not show it",
    "rest": "left open",
    "empty": "the form names no requirement",
    "owed": "a remark of the reader. No entry with this number has a command that shows how it stands",
}
NOT_OVER = "The task is not over: hand in as described, with every requirement and a command that shows it. If something is still missing, go on working first."
NO_FORM = "The form could not be read ({why}). Send it again: one JSON object in a code block marked hand-in."
BLOCK = re.compile(r"```[ \t]*(?:hand-in|json)?[ \t]*\n(.*?)```", re.S)


OUTPUT_LIMIT = 400_000
LIMIT_NOTE = "output limit: only the end was checked"


class Tail(str):
    """Truncated command output. The preceding characters are context, never evidence."""
    before: str

    def __new__(cls, text: str, before: str) -> Tail:
        value = super().__new__(cls, text)
        value.before = before
        return value


def retained(data: bytearray) -> str:
    """Keep the visible suffix plus two complete characters for the longest lookbehind."""
    cut = len(data) - OUTPUT_LIMIT
    if cut <= 0:
        return data.decode(errors="replace")
    # A cut through a UTF-8 sequence must not create a punctuation boundary.
    for _ in range(3):
        if data[cut] & 0xc0 != 0x80:
            break
        cut += 1
    before = data[max(0, cut - 12):cut].decode(errors="replace")[-2:]
    return Tail(data[cut:].decode(errors="replace"), before)


def confirms(output: str, expect: str) -> bool:
    """Literal evidence, not a fragment of a word or a different number.

    Match inside a log, keeping punctuation outside the claim (e.g. "OK!").
    A decimal/group separator between digits belongs to the number. A full
    stop after a number at the end of a sentence does not. Look past false
    matches too: a later line may actually contain the requested value.
    """
    if not expect:
        return False
    left = r"(?<!\w)" if expect[0].isalnum() or expect[0] == "_" else ""
    right = r"(?!\w)" if expect[-1].isalnum() or expect[-1] == "_" else ""
    if expect[0].isdecimal():
        left += r"(?<![.+−-])(?<!\d,)"
    elif re.match(r"[.+−-]\d", expect):
        left += r"(?<!\w)"  # .5 inside 1.5, or -3 inside 1e-3
    if expect[-1].isdecimal():
        right += r"(?![.,]\d)"
    pattern = re.compile(left + re.escape(expect.lower()) + right)
    if isinstance(output, Tail):
        # Advance search start, not the beginning of the string: lookbehind
        # must still see a sign, the first part of a word or a digit and comma.
        context = output.before.lower()
        return pattern.search(context + output.lower(), len(context)) is not None
    return pattern.search(output.lower()) is not None


def form_error(rows: Any, rest: Any) -> str:
    if not isinstance(rows, list) or len(rows) > 15 or any(not isinstance(r, dict) or not isinstance(r.get("what"), str) or not r["what"].strip() for r in rows):
        return "requirements must be a list of at most 15 entries, each with a nonempty text field 'what'"
    for i, row in enumerate(rows, 1):
        for field in ("command", "expect"):
            value = row.get(field)
            if value is not None and (not isinstance(value, str) or "\x00" in value):
                return f"requirement {i}: '{field}' must be text without null characters"
    if rest is not None and not isinstance(rest, str):
        return "'left_open' must be text"
    return ""


def _number(x: Any) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def form_of(reply: str) -> tuple[dict[str, Any] | None, str, str]:
    """(the form, what stands around it, what is wrong with it)"""
    for m in reversed(list(BLOCK.finditer(reply))):
        if '"requirements"' in m[1]:
            try:
                form = json.loads(m[1])
            except ValueError as exc:
                return None, reply, str(exc)
            return (form, (reply[: m.start()] + reply[m.end() :]).strip(), "") if isinstance(form, dict) else (None, reply, "it is no object")
    at = reply.find('{"requirements"')
    if at >= 0:
        try:
            form, end = json.JSONDecoder().raw_decode(reply[at:])
            head, tail = re.sub(r"```[ \t]*(?:hand-in|json)?\s*$", "", reply[:at]).strip(), re.sub(r"^\s*```", "", reply[at + end:]).strip()
            return form, "\n\n".join(x for x in (head, tail) if x), ""
        except ValueError as exc:
            return None, reply, str(exc)
    return None, reply, ""


class Keeper:
    """shell(command, seconds) -> (output, exit code); left() -> seconds that remain; review(form as text) -> what a strong model that has
    read the work once still wants to see; harder() makes the agent think harder from here on"""

    def __init__(self, shell: Callable[[str, int], tuple[str, int]], left: Callable[[], float], review: Callable[[str], list[str]] | None = None, harder: Callable[[], Any] | None = None,
                 refused: Callable[[], Any] | None = None) -> None:
        self.shell, self.left, self.review, self.harder, self.refused = shell, left, review, harder, refused or (lambda: False)
        self.was_read = self.accepted = False
        self.remarks: list[str] = []
        self.log: list[dict[str, Any]] = []
        self.said = ""  # what the agent wrote for the user
        self.idle = 0  # rounds in a row without progress
        self.least = 99  # the fewest open points so far
        self.most = 0  # and the most proven ones
        self.best: dict[float, float] = {}  # goal -> smallest distance so far
        self.bare = 0

    def reply(self, reply: str) -> str | None:
        """What the agent hears after a reply. Nothing: the task is over."""
        if self.accepted:
            return None
        form, around, wrong = form_of(reply)
        if form is None:
            self.bare += 1
            self.said = reply
            return None if self.bare > 4 else NO_FORM.replace("{why}", wrong) if wrong else NOT_OVER
        self.said = around
        return self.hand_in(form)

    def hand_in(self, form: dict[str, Any]) -> str | None:
        began = time.time()
        rows = form.get("requirements", [])
        if issue := form_error(rows, form.get("left_open")):
            # Never silently trim an unmet last row or execute part of a malformed form.
            self.bare += 1
            return None if self.bare > 4 else NO_FORM.format(why=issue)
        rest = (form.get("left_open") or "").strip()
        if rest.lower().rstrip(".") in ("none", "nothing", "n/a"):
            rest = ""
        facts: list[Fact] = [("round", len(self.log) + 1), ("idle_before", self.idle), ("fewest_open", self.least), ("most_shown", self.most)]
        shown = 0
        seen: list[tuple[str, int | None]] = []
        checks: list[int | None] = []  # row that actually ran the command, or None if it was not run
        evidence: list[dict[str, bool] | None] = []
        previous = ""
        for i, row in enumerate(rows, 1):
            says = row.get("state") if row.get("state") in ("met", "unproven", "unmet", "refused") else "unproven"
            facts += [("point", i), ("point.says", i, says)]
            command, expect = (row.get("command") or "").strip(), (row.get("expect") or "").strip()
            output, code, check = "", None, None
            if command and says != "refused":
                if command == previous:
                    output, code = seen[-1]
                    check = checks[-1]
                elif time.time() - began < 900:
                    output, code = self.shell(command, 150)
                    check = i
            previous = command if check else ""
            checks.append(check)
            matched = code is not None and confirms(output, expect)
            # The stored sample is shorter than the command output. Never infer
            # the decision from that tail, or save the extra boundary context.
            evidence.append(None if check is None else {"matched": matched, "cut": isinstance(output, Tail), "shortened": len(output) > 300})
            if code is not None:
                facts += [("point.testable", i), ("point.exit", i, code)]
                if matched:
                    facts.append(("point.confirmed", i))
                    shown += says == "met" and code == 0
            if type(row.get("remark")) is int and 0 < row["remark"] <= len(self.remarks):
                facts.append(("point.answers", i, row["remark"]))
            seen.append((output, code))
            now, goal = _number(row.get("now")), _number(row.get("goal"))
            if now is not None and goal is not None:
                if abs(now - goal) < self.best.get(goal, float("-inf")) - 1e-9:
                    facts.append(("closer",))
                self.best[goal] = min(self.best.get(goal, float("inf")), abs(now - goal))
        facts += [("remark", n) for n in range(1, len(self.remarks) + 1)]
        if rest:
            facts.append(("form.incomplete", "form"))
        late = self.left() < 900
        facts += [(name,) for name, true in (("time_short", late), ("reviewer", self.review is not None), ("reviewed", self.was_read), ("refusal", self.refused())) if true]
        a = decide("ending", facts)
        points, owed, whole = dict(a.all("point.open")), [n for n, in a.all("remark.open")], [why for _, why in a.all("form.open")]
        self.idle, self.least, self.most = a.one("idle_rounds", 0), min(self.least, len(points) + len(owed) + bool(whole)), max(self.most, shown)
        self.accepted = a.has("accept")
        self.log.append({"form": rows, "left_open": rest, "checks": checks, "evidence": evidence, "ran": [(c, o[-300:]) for o, c in seen], "open": [[i, why] for i, why in (points | {i: "refused" for i, in a.all("point.barred")}).items()] + [["remark", n] for n in owed] + [["form", w] for w in whole],
                         "accept": self.accepted, "review": a.has("review"), "late": late, "say": a.one("tell"), "rounds": self.idle, "s": round(time.time() - began)})
        if a.has("think_harder") and self.harder:
            self.harder()
        if a.has("review") and self.review:
            self.was_read = True
            self.remarks = self.log[-1]["told"] = self.review(self._form(rows, seen, rest))
            if self.remarks:
                self.idle, self.least = 0, 99  # what is new deserves new patience
                return text("job_told").replace("{points}", "\n".join(f"{n}. {r}" for n, r in enumerate(self.remarks, 1)))
            self.accepted = True
        if self.accepted:
            return None
        lines = [f"- {rest} ({WHY[w]})" if w == "rest" else f"- {WHY[w]}" for w in whole]
        for i, why in sorted(points.items()):
            row, (output, code) = rows[i - 1], seen[i - 1]
            line = f"- {row['what']}: {WHY[why]}"
            if _number(row.get("now")) is not None and _number(row.get("goal")) is not None:
                line += f" ({row['now']} of {row['goal']})"
            if why == "claimed" and code is not None:
                line += f". It gave exit {code} and: {output.strip()[-200:]!r}, expected {str(row.get('expect'))[:80]!r}"
                expect = (row.get("expect") or "").strip()
                if isinstance(output, Tail):
                    line += f". {LIMIT_NOTE.capitalize()}. Narrow the check to the relevant summary."
                if code == 0 and expect and expect.lower() in output.lower():
                    line += ". It matched only part of a word or number. Check the actual result, not a fragment."
            lines.append(line)
        lines += [f"- Remark {n}: {self.remarks[n - 1]}\n  ({WHY['owed']})" for n in owed]
        left = self.left()
        return SAY[a.one("tell")].format(open="\n".join(lines), left=f"{left / 3600:.1f} hours" if left > 5400 else f"{left / 60:.0f} minutes")

    @staticmethod
    def _form(rows: list[dict[str, Any]], seen: list[tuple[str, int | None]], rest: str) -> str:
        lines = []
        for i, (row, (output, code)) in enumerate(zip(rows, seen), 1):
            lines.append(f"{i}. {row['what']} ({row.get('state')})")
            if row.get("command"):
                lines.append(f"   command: {str(row['command'])[:600]}\n   exit {code}, output: {output.strip()[-500:]}")
        return "\n".join(lines + ([f"Left open: {rest}"] if rest else []))

    def proof(self) -> str:
        """the requirements for the user, each with what shows it"""
        if not self.log:
            return ""
        last, out = self.log[-1], []
        open_ = {i: why for i, why in last["open"] if isinstance(i, int)}
        for i, row in enumerate(last["form"], 1):
            check = last["checks"][i - 1]
            shared = f" (same check as {check})" if check and check != i else ""
            if (last["evidence"][i - 1] or {}).get("cut"):
                shared += f" ({LIMIT_NOTE})"
            out.append(f"- [{' ' if i in open_ else 'x'}] {row['what']}" + (f" ({WHY[open_[i]]})" if i in open_ else f"  `{' '.join(str(row.get('command')).split())[:120]}`") + shared)
        owed = range(1, len(self.remarks) + 1) if last.get("told") else [n for i, n in last["open"] if i == "remark"]  # told: nothing was handed in after the review
        out += [f"- [ ] {self.remarks[n - 1].splitlines()[0]} (found by the reviewer, nothing shows how it stands)" for n in owed]
        return "\n".join(out + ([f"Left open: {last['left_open']}"] if last["left_open"] else []))
