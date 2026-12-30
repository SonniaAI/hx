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
    Offer("chatgpt", "Your ChatGPT plan, built in", Spec("builtin", "gpt-6.2-sol", "low", {"provider": "openai-responses", "auth": "chatgpt"}), Spec("builtin", "gpt-6.3-astra", "medium", {"provider": "openai-responses", "auth": "chatgpt"}), "hx login chatgpt"),
    Offer("claude", "Your Claude plan, in Claude Code", Spec("claude", "claude-sonnet-5-5", "medium"), Spec("claude", "claude-opus-5-6", "medium"), "claude auth login"),
    Offer("antigravity", "Your Google account, in Antigravity", Spec("antigravity", "gemini-helium", "medium"), Spec("antigravity", "gemini-4-neon", "high"), "agy login"),
    Offer("muse", "Your Meta account, in Muse Code", Spec("muse", "muse-ember-1.1", "max"), None, "muse login"),
    Offer("openai", "An OpenAI key, built in", Spec("builtin", "gpt-6.2-sol", "low", OPENAI), Spec("builtin", "gpt-6.3-astra", "medium", OPENAI), "hx login openai"),
    Offer("anthropic", "An Anthropic key, built in", Spec("builtin", "claude-sonnet-5-5", "medium", ANTHROPIC), Spec("builtin", "claude-opus-5-6", "medium", ANTHROPIC), "hx login anthropic"),
    Offer("meta", "A Meta key, built in", Spec("builtin", "muse-ember-1.1", "max", META), None, "export META_API_KEY=..."),
)}


# The strong model reviews changes and jobs, and answers questions that need only knowledge. A weak one finds little and knows no more than the
# working model. So there is a minimum and a recommended level. Behind each model: the lowest effort at which it reaches them on the Artificial
# Analysis Index, as of 30 December 2026. "": at no effort.
MINIMUM, RECOMMENDED = "GPT-6.2 Sol (medium)", "GPT-6.3 Astra (medium)"
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
LEVELS = {
    "claude-fable-5-2": ("low", "high"), "claude-haiku-5-5": ("", ""), "claude-opus-5-6": ("low", "low"), "claude-sonnet-5-5": ("max", ""), "claude-sonnet-5-6": ("medium", "high"),
    "gemini-4-carbon": ("low", "high"), "gemini-4-neon": ("medium", "high"), "gemini-helium": ("high", "xhigh"),
    "gpt-6-1-terra": ("", ""), "gpt-6-2-sol": ("medium", "max"), "gpt-6-3-astra": ("medium", "medium"), "gpt-6-luna": ("", ""),
    "muse-ember-1-1": ("", ""), "muse-glimmer-1-5": ("", ""), "muse-wonder": ("", ""),
}


def levels(spec: Spec) -> tuple[str, str] | None:
    """the lowest efforts at which this model reaches the minimum and the recommended level; None if HX does not know the model"""
    name = re.sub(r"[._]", "-", spec.model.lower().rsplit("/", 1)[-1])
    return LEVELS.get(re.sub(r"-(20\d{6}|latest)$", "", name))


def level(spec: Spec) -> str | None:
    """`recommended`, `enough` or `weak`; None if HX cannot tell"""
    known, effort = levels(spec), spec.effort or "medium"  # what most services take if nothing is said
    if known is None or effort not in EFFORTS:
        return None
    least, good = (bool(x) and EFFORTS.index(effort) >= EFFORTS.index(x) for x in known)
    return "recommended" if good else "enough" if least else "weak"


def as_reviewer(spec: Spec) -> str:
    """Refuses a model below the minimum. Otherwise what there is to say about the choice."""
    got = level(spec)
    if got == "weak":
        least = (levels(spec) or ("",))[0]
        way = f"From {least} effort it is strong enough: {spec.engine}/{spec.model}:{least}" if least else "`none` works without a reviewer."
        raise SetupError(f"{spec.model}{f' ({spec.effort})' if spec.effort else ''} is below the minimum for the reviewer, {MINIMUM}. We recommend {RECOMMENDED} or stronger. {way}")
    return {"recommended": "", "enough": f"{spec.model} meets the minimum for the reviewer. We recommend {RECOMMENDED} or stronger."}.get(
        got or "", f"HX does not know how strong {spec.model} is. The reviewer should be at least as strong as {MINIMUM}. We recommend {RECOMMENDED} or stronger.")


def effort_for_knowledge(spec: Spec) -> str | None:
    """A short reply needs little effort, but never less than the minimum. None: as the model stands in the setup"""
    return (levels(spec) or ("",))[0] or None


def ready(key: str) -> bool:
    """is this way open on this machine? For another maker's program only whether it is installed: whether it is signed in shows at the first request"""
    if key in ("claude", "antigravity", "muse"):
        return ENGINES[key].there()
    if not ENGINES["builtin"].there():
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
            raise SetupError(f"{OFFERS[words].title} has no default reviewer. Specify one: ENGINE/MODEL:EFFORT")
        return spec
    m = re.fullmatch(r"(?:([a-z]+)/)?([A-Za-z0-9](?:[\w./@-]*[\w@-])?)(?::([a-z]+))?", words)
    if m and m[1] and m[1] not in (*ENGINES, "freehand"):  # openai/gpt-oss-120b is the name of a model
        m = re.fullmatch(r"()([\w./@-]+?)(?::([a-z]+))?", words) if len(words) > 3 else None
    if not m:
        raise SetupError(f"Unknown model or engine: {words!r}. Use one of {', '.join(OFFERS)}, or ENGINE/MODEL:EFFORT with one of {', '.join(ENGINES)}, for example claude/claude-opus-5-6:medium")
    return Spec(m[1] or "builtin", m[2], m[3] or "")


@dataclass
class Setup:
    small: Spec
    reviewer: Spec | None = None
    hours: float = 2.5  # after this time a request ends
    note: str = ""  # goes along with every request
    allow: list[str] = field(default_factory=list)  # questions of the safety pack that you have answered with yes for good, by the name of the rule
    safety: bool = True  # the safety pack
    workers: dict[str, Spec] = field(default_factory=dict)  # a model of its own for a kind of request

    @staticmethod
    def _spec(x: Any, part: str) -> Spec:
        if not isinstance(x, dict) or x.get("engine") not in (*ENGINES, "freehand") or not isinstance(x.get("model"), str) or not isinstance(x.get("options", {}), dict):
            raise SetupError(f'"{part}" in {place.home() / "setup.json"} needs "engine" (one of {", ".join(ENGINES)}) and "model"')
        for key, value in x.get("options", {}).items():
            if key.endswith("key_env") and value and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,60}", str(value)):
                raise SetupError(f'"{key}" must be the name of an environment variable, not the key itself')
        return Spec(x["engine"], x["model"], str(x.get("effort") or ""), x.get("options") or {})

    @classmethod
    def read(cls) -> "Setup | None":
        d = place.read(place.home() / "setup.json")
        if not d.get("small"):
            return None
        hours = d.get("hours", 2.5)
        if type(hours) not in (int, float) or not 0 < hours <= 48:
            raise SetupError('"hours" must be a number from 0 to 48')
        own = d.get("workers") if isinstance(d.get("workers"), dict) else {}
        workers = {k: cls._spec(v, f"workers.{k}") for k, v in own.items() if k in KINDS}
        return cls(cls._spec(d["small"], "small"), cls._spec(d["reviewer"], "reviewer") if d.get("reviewer") else None, hours, str(d.get("note") or ""), [str(x) for x in d.get("allow") or []], d.get("safety", True) is not False, workers)

    def write(self) -> None:
        spec = lambda s: s and {"engine": s.engine, "model": s.model, "effort": s.effort, "options": s.options}  # noqa: E731
        place.write(place.home() / "setup.json", {"small": spec(self.small), "reviewer": spec(self.reviewer), "hours": self.hours, "note": self.note, "allow": self.allow, "safety": self.safety, "workers": {k: spec(v) for k, v in self.workers.items()}})


KINDS = {"question": "questions about the project", "change": "changes to the project", "operation": "single commands", "job": "jobs with a result that can be checked"}


def kind_of(word: str) -> str:
    kind = word.lower().removesuffix("s")
    if kind not in KINDS:
        raise SetupError(f"{word!r} is no kind of request. There are {', '.join(KINDS)}.")
    return kind


def assignment(s: Setup) -> str:
    """who does what, as a table"""
    rows = [("everything else" if s.workers else "every request", str(s.small)), *((KINDS[k], str(s.workers[k])) for k in KINDS if k in s.workers)]
    rows += [("the review, and questions that need nothing from the project" if s.reviewer else "the review", str(s.reviewer or "nobody") + (f" · below the minimum, {MINIMUM}" if s.reviewer and level(s.reviewer) == "weak" else ""))]
    wide = max(len(a) for a, _ in rows)
    return "\n".join(f"{a:{wide}}  {b}" for a, b in rows)


def options(part: str) -> list[str]:
    """An alphabetical menu. Installation or sign-in status must never determine the user's choice."""
    return sorted((k for k, o in OFFERS.items() if getattr(o, part)), key=lambda k: OFFERS[k].title.casefold())


def examiner_of(words: str, setup: Setup) -> Spec:
    """the model named with --examiner. With the built-in engine it takes the sign-in of the model in your setup, or of an offer that is ready"""
    spec = spec_of(words, "reviewer")
    if spec.engine != "builtin" or spec.options:
        return spec
    known = [s for s in (setup.small, setup.reviewer) if s and s.engine == "builtin"] + [s for k, o in OFFERS.items() for s in (o.small, o.reviewer) if s and s.engine == "builtin" and s.model == spec.model and ready(k)]
    same = [s for s in known if s.model == spec.model] or known
    return replace(spec, options=dict(same[0].options)) if same else spec


def usual_examiner(setup: Setup) -> Spec | None:
    """A strong model that is ready here and is not the reviewer: whoever helped with a change should not judge it. Otherwise the reviewer."""
    own = setup.reviewer
    other = (OFFERS[k].reviewer for k in ("chatgpt", "claude", "openai", "antigravity", "anthropic") if (not own or OFFERS[k].reviewer.model != own.model) and ready(k))  # type: ignore[union-attr]
    return next(other, own)


def bash() -> bool:
    return shutil.which("bash") is not None and shutil.which("git") is not None
