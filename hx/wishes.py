"""Standing preferences. "Always run the linter before you finish" in a request is meant for later requests as well, so HX offers it as a rule.

A filter by words comes first and costs nothing. Then the small model puts the preference into the grammar of rules, or says that there is none; the
server checks the result, and a rule with mistakes goes back to the model once. `hx rules add|edit|push` and `/rules add|edit` use the same check.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
import re
from typing import Any

from . import account, masks, traces

_SIGNS = re.compile(r"\b(always|never|from now on|from here on|going forward|in (?:the )?future|every time|each time|whenever|do(?: not|n['’]?t) (?:ever|you ever)|at no time|by default|"
                    r"(?:un)?less i (?:say|ask|tell)|i (?:always|never) want|as a (?:general )?rule|for all (?:later|future|further)|remember (?:to|that)|make it a (?:habit|rule)|no longer|stop (?:using|doing|adding|running|creating|committing|pushing))\b", re.I)
MOST = 4000  # characters of a request that the model reads for this

FIND = """A developer has sent the message below to a coding agent. Decide whether it states a standing preference about how the agent has to work: an instruction that is meant to hold for later requests as well, not only for this one.

These are no standing preferences: a description of what the code has to do ("the function must always return a list", "never cache errors"), a bug report ("it never finishes"), a question, quoted or pasted text, and an instruction for this request alone.

If there is none, or you are in doubt, reply with exactly: none
If there is one but the sentences below cannot express it, reply with exactly: none
Otherwise reply with a heading of two to four words and below it the rule, one sentence if possible, built only from the forms described below. No code block, no explanation. Use the names of commands and folders from the message and invent none. Do not make the rule stricter or wider than the message.

"""
ADD = """Put the wish of a developer into the grammar described below. Reply with a heading of two to four words and the sentence or sentences below it, without a code block and without an explanation. Begin with `Never` if it must not happen at all, with `Ask before` if the developer wants to be asked, and with `When ..., remember:` if the agent should only be told. Use only the forms and conditions shown here, word for word. Give the reason behind `because` if the wish contains one or it is plain. If the grammar cannot express the wish, reply with one line that begins with CANNOT: and says why.

"""
REPAIR = """The parser has rejected rules that are written in the grammar described below. Correct only the sentences that it names and keep their meaning. Reply with the complete text, every other line unchanged, without a code block and without an explanation.

"""


class NoRule(Exception):
    """the wish cannot be expressed as a rule, or nobody could put it into words"""


@dataclass
class Offer:
    said: str  # the sentences of the request that sounded like a preference
    rule: str = ""  # the checked rule, or nothing if it does not compile or was not checked
    got: dict[str, Any] = field(default_factory=dict)  # what the check has answered
    why: str = ""  # why there is no checked rule


def signs(text: str) -> str:
    """the sentences that sound like a standing preference, without code blocks and quotations"""
    text = re.sub(r"```.*?(?:```|\Z)", " ", text[:50_000], flags=re.S)
    lines = [x for x in text.splitlines() if not x.lstrip().startswith((">", "+", "|"))]
    return " ".join(s.strip() for line in lines for s in re.split(r"(?<=[.!?;])\s+", line) if _SIGNS.search(s))[:600]


def maybe(text: str) -> bool:
    return bool(signs(text))


def grammar() -> str:
    """the part of the skill that describes the sentences"""
    text = (files(__package__) / "skills" / "hx-rules" / "SKILL.md").read_text(encoding="utf-8")
    return text[text.index("## The parts of a sentence"):]


def pro() -> bool:
    """may this account keep rules of its own?"""
    if not account.mine().get("key"):
        return False
    return str(account.kept_rules().get("plan") or account.mine().get("plan") or "free").lower() != "free"


def check(text: str) -> dict[str, Any]:
    return account.call("POST", "/v1/rules/check", {"text": text})


def own() -> str:
    """your own rules, as the account has them"""
    return next((p["text"] for p in account.call("GET", "/v1/rules").get("packs") or [] if p.get("of") != "team"), "")


def save(text: str) -> None:
    account.call("PUT", "/v1/rules", {"text": text})
    account.sync()


def joined(old: str, rule: str) -> str:
    return f"{old.rstrip()}\n\n{rule.strip()}\n".lstrip()


TEMPLATE = """# My rules
> Every sentence is a rule. Grammar: https://hx.sonnia.ai/docs/rules/

## Migrations
Never change `migrations/*`,
  unless the file is new,
  because old migrations have already run on the server.
"""


def _plain(reply: str | None) -> str:
    text = (reply or "").strip()
    if m := re.fullmatch(r"```[\w-]*\n(.*?)\n?```", text, re.S):
        text = m[1].strip()
    return text


def mistakes(got: dict[str, Any]) -> str:
    return "\n".join((f"line {f['line']}: " if f.get("line") else "") + " ".join(str(x) for x in (f.get("text"), f.get("hint")) if x) for f in got.get("findings") or [] if f.get("kind") != "note")


def checked(text: str, writer: Any = None) -> tuple[str, dict[str, Any]]:
    """(the text, what the check says). With a model a text with mistakes is corrected once; if that does not help, the first text comes back"""
    got = check(text)
    if got.get("ok") or writer is None:
        return text, got
    reply, _ = writer.ask(REPAIR + grammar(), f"# The rules\n\n{text}\n\n# What the parser says\n\n{mistakes(got)}", None, 120)
    better = _plain(reply)
    if better and better != text.strip():
        again = check(better + "\n")
        if again.get("ok"):
            return better + "\n", again
    return text, got


def phrase(wish: str, writer: Any) -> tuple[str, dict[str, Any]]:
    """a wish as a checked rule. writer: a function that gives the model; it is only called if the wish is no rule as it stands"""
    wish = wish.strip()
    as_it_is = wish[:1].upper() + wish[1:] + ("" if wish.endswith(".") else ".")
    got = check(as_it_is)
    if got.get("ok") and got.get("rules"):
        return as_it_is, got
    model = writer()
    reply, _ = model.ask(ADD + grammar(), wish, None, 120)
    rule = _plain(reply)
    if not rule:
        raise NoRule(f"{model.name} does not answer: {str(model.trouble).removeprefix('fatal: ')}")
    if rule.upper().startswith("CANNOT"):
        raise NoRule(f"The grammar cannot express this:{rule[7:] or ' no reason given'}")
    rule, got = checked(rule, model)
    if not got.get("ok") or not got.get("rules"):
        raise NoRule(f"No valid rule came out of this, also after one correction:\n{rule}\n{mistakes(got)}".rstrip())
    return rule, got


def find(request: str, writer: Callable[[], Any], folder: Path) -> Offer | None:
    """the standing preference in a request, as a rule. Runs beside the request"""
    said = signs(request)
    if not said:
        return None
    model = writer()
    reply, _ = model.ask(FIND + grammar(), f"# The message\n\n{request if len(request) <= MOST else said}", None, 120)
    rule = _plain(reply)
    if not rule or re.match(r"\W*none\b", rule, re.I):
        return None
    if traces.why_not(folder) or masks.mask(rule) != rule:  # the check runs on the server, and nobody has asked for it
        return Offer(said, why="not checked")
    try:
        rule, got = checked(rule, model)
    except account.AccountError:
        return Offer(said, why="not checked")
    if not got.get("ok") or not got.get("rules"):
        return Offer(said, why="no rule")
    known = " ".join(" ".join(str(p.get("text") or "") for p in account.kept_rules().get("packs") or [] if isinstance(p, dict)).split())
    if all(" ".join(str(r.get("text") or "?").split()).rstrip(".") in known for r in got["rules"]):
        return None  # it is a rule already
    return Offer(said, rule.strip(), got)
