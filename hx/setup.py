"""The setup: which model does the work, which one reviews it. It belongs to you and not to a project (~/.hx/setup.json), so that a
repository cannot send your code or your key to another place. Keys do not stand in it, only the names of the variables that hold them.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import os
import re
import shutil
from typing import Any

from . import place
from .models import ENGINES, Spec


class SetupError(ValueError):
    """Something in the setup that cannot be used."""


@dataclass(frozen=True)
class Offer:
    """a way to run models, with a model for each of the two parts"""

    key: str
    title: str
    small: Spec | None
    reviewer: Spec | None
    sign_in: str  # how one signs in


META = {"provider": "openai-chat", "api_base": "https://api.meta.ai/v1", "api_key_env": "META_API_KEY"}
OPENAI = {"provider": "openai-responses", "auth": "api_key", "api_key_env": "OPENAI_API_KEY"}
ANTHROPIC = {"provider": "anthropic", "api_key_env": "ANTHROPIC_API_KEY"}
OFFERS = {o.key: o for o in (
    Offer("chatgpt", "Your ChatGPT plan, in FreeHand", Spec("freehand", "gpt-6.2-sol", "low", {"provider": "openai-responses", "auth": "chatgpt"}), Spec("freehand", "gpt-6.3-astra", "medium", {"provider": "openai-responses", "auth": "chatgpt"}), "hx login chatgpt"),
    Offer("claude", "Your Claude plan, in Claude Code", Spec("claude", "claude-sonnet-5-5", "medium"), Spec("claude", "claude-opus-5-6", "medium"), "claude auth login"),
    Offer("antigravity", "Your Google account, in Antigravity", Spec("antigravity", "gemini-helium", "medium"), Spec("antigravity", "gemini-4-neon", "high"), "agy login"),
    Offer("muse", "Your Meta account, in Muse Code", Spec("muse", "muse-ember-1.1", "max"), None, "muse login"),
    Offer("openai", "An OpenAI key, in FreeHand", Spec("freehand", "gpt-6.2-sol", "low", OPENAI), Spec("freehand", "gpt-6.3-astra", "medium", OPENAI), "hx login openai"),
    Offer("anthropic", "An Anthropic key, in FreeHand", Spec("freehand", "claude-sonnet-5-5", "medium", ANTHROPIC), Spec("freehand", "claude-opus-5-6", "medium", ANTHROPIC), "hx login anthropic"),
    Offer("meta", "A Meta key, in FreeHand", Spec("freehand", "muse-ember-1.1", "max", META), None, "export META_API_KEY=..."),
)}


def ready(key: str) -> bool:
    """is this way open on this machine? For another maker's program only whether it is installed: whether it is signed in shows at the first request"""
    if key in ("claude", "antigravity", "muse"):
        return ENGINES[key].there()
    if not ENGINES["freehand"].there():
        return False
    from freehand.runtime import auth, providers

    if key == "chatgpt":
        return auth.Store().has_login()
    name = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "meta": "META_API_KEY"}[key]
    return bool(os.environ.get(name) or providers.api_key(name))


def spec_of(words: str, part: str) -> Spec:
    """`claude`, or ENGINE/MODEL, or ENGINE/MODEL:EFFORT"""
    if words in OFFERS:
        spec = getattr(OFFERS[words], part)
        if spec is None:
            raise SetupError(f"{OFFERS[words].title} has no model that HX would take as a reviewer. Name one: ENGINE/MODEL:EFFORT")
        return spec
    m = re.fullmatch(r"(?:([a-z]+)/)?([A-Za-z0-9](?:[\w./@-]*[\w@-])?)(?::([a-z]+))?", words)
    if m and m[1] and m[1] not in ENGINES:  # openai/gpt-oss-120b is the name of a model
        m = re.fullmatch(r"()([\w./@-]+?)(?::([a-z]+))?", words) if len(words) > 3 else None
    if not m:
        raise SetupError(f"HX does not know {words!r}. Write one of {', '.join(OFFERS)}, or ENGINE/MODEL:EFFORT with one of {', '.join(ENGINES)}, for example claude/claude-opus-5-6:medium")
    return Spec(m[1] or "freehand", m[2], m[3] or "")


@dataclass
class Setup:
    small: Spec
    reviewer: Spec | None = None
    hours: float = 2.5  # after this time a request ends
    note: str = ""  # goes along with every request
    allow: list[str] = field(default_factory=list)  # questions of the safety pack that you have answered with yes for good, by the name of the rule
    safety: bool = True  # the safety pack

    @staticmethod
    def _spec(x: Any, part: str) -> Spec:
        if not isinstance(x, dict) or x.get("engine") not in ENGINES or not isinstance(x.get("model"), str) or not isinstance(x.get("options", {}), dict):
            raise SetupError(f'"{part}" in {place.home() / "setup.json"} needs "engine" (one of {", ".join(ENGINES)}) and "model"')
        for key, value in x.get("options", {}).items():
            if key.endswith("key_env") and value and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,60}", str(value)):
                raise SetupError(f'"{key}" has to be the name of an environment variable, and not the key itself')
        return Spec(x["engine"], x["model"], str(x.get("effort") or ""), x.get("options") or {})

    @classmethod
    def read(cls) -> "Setup | None":
        d = place.read(place.home() / "setup.json")
        if not d.get("small"):
            return None
        hours = d.get("hours", 2.5)
        if type(hours) not in (int, float) or not 0 < hours <= 48:
            raise SetupError('"hours" has to be a number from 0 to 48')
        return cls(cls._spec(d["small"], "small"), cls._spec(d["reviewer"], "reviewer") if d.get("reviewer") else None, hours, str(d.get("note") or ""), [str(x) for x in d.get("allow") or []], d.get("safety", True) is not False)

    def write(self) -> None:
        spec = lambda s: s and {"engine": s.engine, "model": s.model, "effort": s.effort, "options": s.options}  # noqa: E731
        place.write(place.home() / "setup.json", {"small": spec(self.small), "reviewer": spec(self.reviewer), "hours": self.hours, "note": self.note, "allow": self.allow, "safety": self.safety})


def suggestion() -> tuple[str, str]:
    """what HX would take of what is there: (for the work, for the review). The pairs that were measured go first."""
    there = [k for k in OFFERS if ready(k)]
    small = next((k for k in ("chatgpt", "muse", "openai", "meta", "antigravity", "claude", "anthropic") if k in there), "")
    reviewer = next((k for k in ("claude", "anthropic", "chatgpt", "openai", "antigravity") if k in there), "")
    return small, reviewer


def examiner_of(words: str, setup: Setup) -> Spec:
    """the model named with --examiner. In FreeHand it takes the sign-in of the model in your setup, or of an offer that is ready"""
    spec = spec_of(words, "reviewer")
    if spec.engine != "freehand" or spec.options:
        return spec
    known = [s for s in (setup.small, setup.reviewer) if s and s.engine == "freehand"] + [s for k, o in OFFERS.items() for s in (o.small, o.reviewer) if s and s.engine == "freehand" and s.model == spec.model and ready(k)]
    same = [s for s in known if s.model == spec.model] or known
    return replace(spec, options=dict(same[0].options)) if same else spec


def usual_examiner(setup: Setup) -> Spec | None:
    """A strong model that is ready here and is not the reviewer: whoever helped with a change should not judge it. Otherwise the reviewer."""
    own = setup.reviewer
    other = (OFFERS[k].reviewer for k in ("chatgpt", "claude", "openai", "antigravity", "anthropic") if (not own or OFFERS[k].reviewer.model != own.model) and ready(k))  # type: ignore[union-attr]
    return next(other, own)


def bash() -> bool:
    return shutil.which("bash") is not None and shutil.which("git") is not None
