"""Recognize a narrow, direct request to make a commit. The safety rules decide what to do.

Only the user's current instructions are evidence. A model's classification, a branch name,
prior messages recalled as context, or a mention of a commit do not authorize a repository write.
"""
from __future__ import annotations

import re


# A prohibition survives later work on the same request. It also takes precedence over
# a standing answer to the ordinary confirmation question. A new request starts afresh.
_STOP = re.compile(
    r"\b(?:(?:do not|don'?t|never|must not|mustn'?t|should not|shouldn'?t|without|avoid|stop|skip|not to|no) "
    r"(?:(?:ever|actually|yet|please|also|run|running|make|making|create|creating|a|the|any|new|local|git|want|you|to) ){0,6}"
    r"(?:(?:add|stage|push),? (?:or |and )?)?"
    r"(?:commits?|committing|check(?:ing)? (?:(?:it|this|them|the changes) )?in)"
    r"|(?:leave|keep) (?:[\w-]+ ){0,5}uncommitted|(?:i'll|i will|let me|for me to) (?:handle the |git )?commit"
    r"|commits? (?:are |is )?(?:forbidden|prohibited|not allowed))\b"
)
# A small grammar of whole requests, not a search for the verb somewhere in the text.
# In particular 'commit message', path lists, conditions and instructions about a command
# are not the command. Quoted messages are allowed only in a direct command or at the end.
_OBJECT = r"(?:this|that|it|them|everything|(?:all (?:the )?|the |my |your |these |those |this )?(?:staged |local |pending )?(?:changes?|edits?|work|fix|result|patch))"
_MESSAGE = r'''(?:"[^"\n]+"|'[^'\n]+')'''
_COMMIT = re.compile(
    rf"(?:please,? )?(?:"
    rf"(?:(?:git )?commit|check in)(?: {_OBJECT})?(?: (?:now|locally))?"
    rf"(?:(?:,? (?:and |but )?(?:do not |don't )?push)|(?: with (?:the )?message:? {_MESSAGE}))?"
    rf"|(?:create|make) (?:a|an initial|the initial) commit(?: for (?:this|the) (?:change|fix|patch))?"
    rf"|(?:run )?git commit(?: -m {_MESSAGE})?)"
    rf"(?:,? please)?[.!]?"
)
# A short, imperative first step, e.g. 'Run the tests, then commit.' Never promote a
# quoted example, condition or approval constraint into permission for the second step.
_TWO_STEPS = re.compile(
    r"(?:please )?(?:fix|update|make|set|edit|run|format|test|build|rename|change|correct|implement|add|remove) "
    r"([\w /-]{1,100}?)(?:,? (?:and |and then |then )|[.;,] (?:then )?)(.+)"
)
_QUALIFIED = re.compile(r"\b(?:if|when|after|unless|until|only|once|before|wait|ask|approve|approval|provided|"
                        r"not|never|without|how|why|whether|say|says|called|named|label|example|instructions?|text|"
                        r"phrase|words?|commands?|message|explaining|button|commit)\b")


def commit_request(messages: list[str], kind: str) -> str:
    """Return 'no', 'ask' or 'yes'. Never turn a truncated instruction into a yes."""
    if not messages:
        return 'ask'
    normalized = [' '.join(s.casefold().replace('’', "'").split()) for s in messages]
    if any(_STOP.search(s.replace("`", "")) for s in normalized):
        return 'no'
    # A question is read-only. Earlier instructions do not authorize a later addition.
    if kind not in ('change', 'operation', 'job') or any(len(s) > 20_000 for s in messages):
        return 'ask'
    last = normalized[-1]
    if q := re.fullmatch(r'(?:can|could|would|will) you (.+?)\??', last):
        last = q[1]
    if pair := _TWO_STEPS.fullmatch(last):
        if _QUALIFIED.search(pair[1]):
            return 'ask'
        last = pair[2]
    return 'yes' if _COMMIT.fullmatch(last) else 'ask'
