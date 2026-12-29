"""Masks secrets and personal data in a text before it is written to the outbox of traces.py. This is pattern matching: it prefers to mask too much,
and it can still miss a secret that looks like an ordinary word."""
from __future__ import annotations

import functools
import getpass
import math
import os
from pathlib import Path
import re
from typing import Any

SECRET_FILES = re.compile(r"(?i)^(?:\.env.*|.*\.env|.*\.(?:pem|key|p12|pfx|jks|keystore|kdbx|ppk|asc|gpg|tfvars)|id_.*|.*credential.*|.*secret.*|\.npmrc|\.netrc|_netrc|\.pypirc|\.pgpass|\.htpasswd|\.git-credentials|\.dockercfg|\.my\.cnf|kubeconfig.*|(?:.*[._-])?(?:tokens?|passwords?|passwd|api[_-]?keys?)\.txt)$")
SECRET_FOLDERS = re.compile(r"(?i)^(?:\.env.*|.*credential.*|.*secret.*|\.ssh|\.aws|\.gnupg|\.kube|\.docker)$")

STRONG = r"passw(?:or)?d|passwort|passphrase|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key|encryption[_-]?key|signing[_-]?key|account[_-]?key|credentials?"
# DB_PASS, dbPass and pw, but not passed or bypass
STRONG += r"|(?-i:(?<![A-Za-z])pass(?![A-Za-z])|(?<![A-Z])PASS(?![A-Za-z])|(?<=[a-z0-9])Pass(?![a-z]))|(?<![A-Za-z])pw(?![A-Za-z])"
WEAK = STRONG + r"|key|auth|authorization|bearer|cookie|session|salt|signature|dsn|webhook"
# values that are code and no secrets: types, constants, references
PLAIN = re.compile(r"(?i)^(?:str|string|text|bytes|bool|boolean|int|integer|number|float|object|any|unknown|none|null|nil|undefined|true|false|required|optional\S*|varchar\S*|\*+|x+|\.\.\.|…)[,;)}\]]*$")
CODE = re.compile(r"^(?:[$<{%\[(]|(?:process\.env|os\.environ|os\.getenv|import\.meta|self|this|settings|config|req|request|props|args|options)\b[.\[]|(?:new |await |f?\")?[A-Za-z_][\w.:]*\()")

_KEY_BLOCK = re.compile(r"(-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----)(.*?)(-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S)
_TOKENS = [(re.compile(p), name) for p, name in (
    (r"\bsk-ant-[\w-]{10,}", "anthropic key"), (r"\bsk-or-(?:v1-)?[\w-]{16,}", "openrouter key"), (r"\bsk-(?:proj-|svcacct-|admin-)?[\w-]{16,}", "openai key"), (r"\bsess-[A-Za-z0-9]{20,}", "openai key"),
    (r"\b(?:AKIA|ASIA|ABIA|ACCA|AROA|AIDA)[0-9A-Z]{16}\b", "aws key"),
    (r"\bgh[pousr]_[A-Za-z0-9_]{20,}", "github token"), (r"\bgithub_pat_[A-Za-z0-9_]{20,}", "github token"), (r"\bgl(?:pat|dt|rt|cbt|ptt|ft|oas|soat|agent|imt)-[\w.-]{16,}", "gitlab token"),
    (r"\bxox[a-z]-[\w-]{8,}", "slack token"), (r"\bxapp-[\w-]{10,}", "slack token"), (r"hooks\.slack\.com/(?:services|workflows|triggers)/[\w/-]+", "slack webhook"),
    (r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{10,}", "stripe key"), (r"\bwhsec_[A-Za-z0-9+/=]{16,}", "stripe secret"),
    (r"\bAIza[\w-]{30,}", "google key"), (r"\bya29\.[\w.-]{20,}", "google token"), (r"\bGOCSPX-[\w-]{20,}", "google secret"), (r"\b1//0[\w-]{30,}", "google token"),
    (r"\bnpm_[A-Za-z0-9]{30,}", "npm token"), (r"\bpypi-[\w-]{16,}", "pypi token"), (r"\bhf_[A-Za-z0-9]{20,}", "huggingface token"), (r"\bhxk_[\w-]{6,}", "hx key"),
    (r"\bdo[opr]_v1_[0-9a-f]{40,}", "digitalocean token"), (r"\bSG\.[\w-]{16,}\.[\w-]{16,}", "sendgrid key"), (r"\bshp(?:at|ca|pa|ss)_[0-9a-fA-F]{24,}", "shopify token"),
    (r"\bAGE-SECRET-KEY-1[0-9A-Z]{40,}", "age key"), (r"\b\d{8,10}:AA[\w-]{30,}", "telegram token"), (r"\bdapi[0-9a-f]{32}\b", "databricks token"), (r"\bvault:v\d+:[\w+/=]+|\bhv[sb]\.[\w-]{20,}", "vault token"),
    (r"\bxai-[A-Za-z0-9]{30,}", "xai key"), (r"\bgsk_[A-Za-z0-9]{30,}", "groq key"), (r"\bpplx-[A-Za-z0-9]{30,}", "perplexity key"), (r"\br8_[A-Za-z0-9]{30,}", "replicate token"), (r"\bsbp_[0-9a-f]{40}", "supabase token"),
    (r"\blin_api_[A-Za-z0-9]{30,}", "linear key"), (r"\b(?:ntn_|secret_)[A-Za-z0-9]{40,}", "notion token"), (r"\bPMAK-[0-9a-f]{24}-[0-9a-f]{34}", "postman key"), (r"\bkey-[0-9a-f]{32}\b", "mailgun key"),
    (r"\bcf(?:ut|at|k)_[A-Za-z0-9]{30,}", "cloudflare token"), (r"\bAT(?:ATT|CTT)3x[\w=-]{20,}", "atlassian token"), (r"\bEAA[A-Za-z0-9]{40,}", "facebook token"), (r"\bfm[12][a-z]?_[\w+/=]{20,}|\bfly_[A-Za-z0-9]{30,}", "fly token"), (r"discord(?:app)?\.com/api/webhooks/\d+/[\w-]+", "discord webhook"),
    (r"\beyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*){0,3}", "jwt"))]
_URL = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{1,20}://)[^\s/:@\"'`<>]{0,200}:[^\s/\"'`<>]{1,300}@")
_URL_TOKEN = re.compile(r"(?i)\b(https?://)[^\s/:@\"'`<>]{12,300}@")
_HEADER = re.compile(r"(?i)\b((?:proxy-)?authorization[\"']?\s*[:=]\s*[\"']?(?:basic|bearer|token|digest)\s+|\bbearer\s+)(?![<${])([\w.~+/=-]{8,})")
# Check for the separator before trying every split of a long identifier into
# prefix, key name and suffix. A potential name is at most 60 + 14 + 40
# characters; the lookahead is deliberately a superset of the real grammar.
_ASSIGN = r"(?=[\w.-]{1,120}[\"']?\]?\s{0,8}[:=])"
_DELIMITED = r"(?=[\w.-]{1,120}[\"']?\]?[\s:=>(,])"
_QUOTED = re.compile(rf"(?i)((?<![A-Za-z0-9]){_ASSIGN}[\w.-]{{0,60}}?(?:{STRONG})[\w-]{{0,40}}[\"']?\]?\s{{0,8}}(?:=>|:=|[:=])\s{{0,8}}[a-zA-Z]{{0,2}})([\"'`])((?:\\.|(?!\2)[^\\\n]){{1,4000}})(\2|$)", re.M)
_TIGHT = re.compile(rf"(?i)((?<![A-Za-z0-9]){_ASSIGN}[\w.-]{{0,60}}?(?:{STRONG})[\w-]{{0,40}}=)([^\s\"'`&;=][^\s\"'`&;]{{0,4000}})")
_LOOSE = re.compile(rf"(?i)^([+\- ]?\s*(?:export\s+|set\s+|-\s+)?[\w.-]{{0,60}}?(?:{STRONG})[\w-]{{0,40}}\s{{0,40}}[:=]\s{{0,40}})([^\s\"'`]\S{{0,4000}})(\s*(?:#.*)?)$", re.M)
_FLAG = re.compile(rf"(?i)(--?(?=[\w-]{{1,70}}\s)[\w-]{{0,30}}(?:{STRONG})[\w-]{{0,20}}\s+)(?!-)(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'`|&;]+)")
_USER = re.compile(r"(\bcurl\b[^\n]{0,2000}?\s(?:-u|--user)[ =]?[\"']?[^\s:\"']{1,100}:)([^\s\"']+)")
_MYSQL = re.compile(r"(\b(?:mysql|mysqldump|mysqladmin|mariadb|sshpass)\b[^\n|;&]{0,500}?\s-p)([^\s\"']+|\"[^\"\n]*\"|'[^'\n]*')")
_COUNT = re.compile(r"(?i)(?:tokens|token[_-]?(?:count|limit|budget|usage)|(?<![a-z])pass)[\"']?\s*[:=\s]\s*$")  # max_tokens=4096
_WORDS = [re.compile(p) for p in (  # (what stays)(the secret)
    r"(?i)((?:-H|--header)[ =]?[\"'][\w-]{0,40}(?:key|token|auth|secret|cookie|session)[\w-]{0,40}:\s*)(?!\s|[<$]|(?:basic|bearer|token|digest)\s)([^\"'\n]+)",
    r"(?i)([?&](?:sig|signature|code|key)=)([\w%+/=.~-]{12,})",
    r"(\b(?:docker|podman)\s+login\b[^\n|;&]{0,300}?\s-p[ =]?|\bsshpass\s+-p\s*|\bredis-cli\b[^\n|;&]{0,300}?\s-a\s+)(?![$<-])(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'|;&]+)",
    r"(\b(?:echo|printf)\s+(?:-n\s+)?)(?![$<]|\"[$<])(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'|;&]+)(?=\s*\|[^\n]{0,300}?(?:--password-stdin|--with-token|\bsudo\s+(?:-\w+\s+){0,3}-S\b))",
    r"(?i)(\blogin\s+\S{1,100}\s+password\s+)(\S+)",
    r"(?i)(<(?:[\w-]{0,30}(?:password|passwd|secret|token|apikey))>)(?![<$\s])([^<\n]+)(?=</)",
    r"(?i)(\b(?:key|name)=[\"'][\w.:-]{0,40}(?:password|secret|token|apikey)[\w.:-]{0,40}[\"']\s+value=[\"'])(?![$<])([^\"'\n]+)",
    rf"(?i)(\b(?:setx|set\s+-\w+)\s+[\w-]{{0,40}}(?:{STRONG})[\w-]{{0,40}}\s+)(?![$(-])(\S+)")]
_PROSE = re.compile(r"(?i)(\b(?:password|passwort|passphrase|pin|passcode|(?:api|access|secret)[ -]?key|token|secret)\s+(?:is|ist|lautet|was|to)\s+[\"'`]?)(?=\S*[\d!@#$%^&*])([^\s\"'`]{4,})")
_ENTROPY = re.compile(rf"(?i)((?<![A-Za-z0-9]){_DELIMITED}[\w.-]{{0,60}}?(?:{WEAK})[\w-]{{0,40}}[\"']?\]?[\s:=>(,]{{1,8}}[\"'`]?)([\w+/=.~-]{{16,4000}})")
_BASE64 = re.compile(r"^([+\- ]?\s*[\"']?)([A-Za-z0-9+/]{60,}={0,2})(?=[\"'\\,;]*\s*$)", re.M)
_EMAIL = re.compile(r"(?<![\w.+-])(?!git@)[\w.+%-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}\b(?![(/])")
_HOMES = re.compile(r"(/home/|/Users/|[A-Za-z]:\\{1,2}Users\\{1,2})(?!Shared\b|<)([^\s/\\\"'`:<>|]+)")
COMMON = {"root", "user", "users", "admin", "ubuntu", "debian", "node", "runner", "dev", "test", "app", "git", "home", "main", "data", "code", "work", "web", "www", "nobody", "vscode", "coder", "python", "default", "guest", "local", "build"}


def entropy(s: str) -> float:
    """bits per character"""
    return -sum(n / len(s) * math.log2(n / len(s)) for n in map(s.count, set(s))) if s else 0.0


def secret_file(path: str) -> bool:
    """Does the name of a file, or of a folder above it, say that its contents are secret?"""
    *folders, name = path.replace("\\", "/").rstrip("/").split("/")
    return bool(SECRET_FILES.match(name)) or any(SECRET_FOLDERS.match(f) for f in folders)


@functools.lru_cache(maxsize=4)
def _personal(home: str, user: str) -> list[tuple[re.Pattern[str], str]]:
    out = []
    for h in {home, os.path.realpath(home) if home else ""}:
        if len(h) > 2:
            out.append((re.compile(re.escape(h) + r"(?![\w-])"), "~"))
    if len(user) > 2 and user.lower() not in COMMON:
        out.append((re.compile(rf"(?i)(?<![A-Za-z0-9]){re.escape(user)}(?![A-Za-z0-9])"), "<user>"))
    return out


def _user() -> str:
    try:
        return getpass.getuser()
    except (KeyError, OSError, ImportError):
        return ""


def known_values() -> list[str]:
    """secrets that this process can see: they are masked wherever they stand, whatever they look like"""
    from .account import mine

    name = re.compile(rf"(?i)(?:{STRONG}|_KEY$|_AUTH$|_DSN$)")
    values = {v for k, v in os.environ.items() if name.search(k) and len(v) >= 8 and not v.startswith("/")} | {str(mine().get("key") or "")}
    return sorted((v for v in values if len(v) >= 8), key=len, reverse=True)


def _block(m: re.Match[str]) -> str:
    """a private key keeps its number of lines, so that a diff stays a diff"""
    lines = m[2].split("\n")
    middle = [f"{line[:1] if line[:1] in '+- ' else ''}<masked>" for line in lines[1:-1]]
    return m[1] + ("\n".join(["", *middle, lines[-1] if m[3] and len(lines[-1]) < 3 else ""]) if len(lines) > 1 else "<masked>") + m[3]


def counted(m: re.Match[str]) -> bool:
    return bool(re.match(r"\d{1,7}\b(?!\S*[A-Za-z])", m[2]) and _COUNT.search(m[1]))


def _value(m: re.Match[str]) -> str:
    return m[0] if PLAIN.match(m[2]) or CODE.match(m[2]) or counted(m) else m[1] + "<masked>" + (m[3] if m.re is _LOOSE else "")


def _quoted(m: re.Match[str]) -> str:
    v = m[3]
    return m[0] if re.match(r"^(?:\$\{?\w+\}?|\{\{?[^}]*\}?\}|<[^>]*>|%\(?\w+\)?s?)$", v) else f"{m[1]}{m[2]}<masked>{m[4]}"


def _dense(m: re.Match[str]) -> str:
    v = m[2]
    mixed = sum(bool(re.search(p, v)) for p in ("[a-z]", "[A-Z]", "[0-9]"))
    hexed = len(v) >= 32 and re.fullmatch(r"[0-9a-fA-F-]+", v)
    return m[1] + "<masked>" if hexed or mixed >= 2 and re.search(r"\d", v) and entropy(v) > 3.3 and not re.fullmatch(r"[\w-]*(?:\.[\w-]+)+\(?", v) else m[0]


def mask(text: str, known: list[str] | None = None) -> str:
    """the same text without secrets, e-mail addresses, the home folder and the user name"""
    if not text:
        return text
    for v in known_values() if known is None else known:
        text = text.replace(v, "<masked>")
    text = _KEY_BLOCK.sub(_block, text)
    for pattern, name in _TOKENS:
        text = pattern.sub(f"<{name}>", text)
    text = _URL.sub(r"\1<user>:<password>@", text)
    text = _URL_TOKEN.sub(r"\1<masked>@", text)
    text = _HEADER.sub(r"\1<masked>", text)
    text = _QUOTED.sub(_quoted, text)
    text = _FLAG.sub(lambda m: m[0] if CODE.match(m[2]) or counted(m) else m[1] + "<masked>", text)
    for pattern in _WORDS:
        text = pattern.sub(r"\1<masked>", text)
    text = _TIGHT.sub(_value, text)
    text = _LOOSE.sub(_value, text)
    text = _USER.sub(r"\1<masked>", text)
    text = _MYSQL.sub(r"\1<masked>", text)
    text = _PROSE.sub(r"\1<masked>", text)
    text = _ENTROPY.sub(_dense, text)
    text = _BASE64.sub(lambda m: m[1] + "<masked>" if entropy(m[2]) > 4 else m[0], text)
    text = _EMAIL.sub("<email>", text)
    for pattern, to in _personal(str(Path.home()), _user()):
        text = pattern.sub(to, text)
    return _HOMES.sub(r"\1<user>", text)


_WORD = re.compile(r"[^\s\"'`<>|&;()=]+")
_HEREDOC = re.compile(r"(<<-?\s*[\"']?(\w+)[\"']?[^\n]*\n)(.*?)(^\s*\2\s*$|\Z)", re.S | re.M)


def command(text: str) -> str:
    """A command that names a secret file may carry its contents: here-documents, quoted texts and assignments are taken out of it."""
    if not any(secret_file(w) for w in _WORD.findall(text)):
        return text
    text = _HEREDOC.sub(r"\1<not sent>\n\4", text)
    text = re.sub(r"\"(?:\\.|[^\"\\])*\"|'[^']*'", lambda m: m[0] if secret_file(m[0][1:-1]) and " " not in m[0] and "=" not in m[0] else m[0][0] + "<not sent>" + m[0][0], text)
    text = re.sub(r"(?m)\b([A-Za-z_]\w*)=(?!<|\"<|'<)[^\s\"';&|]+", r"\1=<not sent>", text)
    return re.sub(r"(?m)(\b(?:echo|printf)\s+(?:-\w+\s+)?)([^\n|&;<>]*?)(\s*>)", r"\1<not sent>\3", text)


def masked(x: Any, known: list[str] | None = None) -> Any:
    """every text in a JSON value"""
    known = known_values() if known is None else known
    if isinstance(x, str):
        return mask(x, known)
    if isinstance(x, dict):
        return {k: masked(v, known) for k, v in x.items()}
    return [masked(v, known) for v in x] if isinstance(x, list) else x
