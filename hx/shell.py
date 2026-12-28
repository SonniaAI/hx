"""Reads a line of shell well enough for rules to speak about it: which programs run, with which options, on which files.

This is not a shell. It follows quotes, lists, pipes, $( ), backticks, here-documents, `bash -c` and the usual wrappers such as sudo or env.
A command that is put together while it runs (from a variable, by a script) stays hidden from it. So rules about commands
stop mistakes and habits; for what must never happen, rules about files and a machine without the rights are the safer way.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re

WRAPPERS = {"env", "nohup", "time", "command", "exec", "xargs", "nice", "timeout", "gtimeout", "stdbuf", "setsid", "sudo", "doas", "builtin", "caffeinate"}
WRAPPER_VALUES = {"sudo": {"-u", "-g", "-h", "-p", "-C", "-T"}, "env": {"-u", "-C", "-S"}, "xargs": {"-n", "-P", "-I", "-L", "-d", "-s", "-E", "-a"}, "nice": {"-n"}, "timeout": {"-k", "-s"}, "gtimeout": {"-k", "-s"}, "stdbuf": {"-i", "-o", "-e"}}
KEYWORDS = {"if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "!", "{", "}", "case", "esac", "function"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# options before the subcommand that take a value, so that `git -C folder push` is a push
VALUES = {
    "git": {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"},
    "kubectl": {"-n", "--namespace", "--context", "--kubeconfig", "-s", "--server", "--user", "--cluster", "-f", "--filename"},
    "helm": {"-n", "--namespace", "--kube-context", "--kubeconfig"},
    "docker": {"-H", "--host", "-c", "--context", "--config", "-l", "--log-level"},
    "npm": {"--prefix", "-w", "--workspace"},
    "pnpm": {"-C", "--dir", "--filter", "-F"},
    "aws": {"--profile", "--region", "--output", "--endpoint-url"},
    "gcloud": {"--project", "--account", "--region", "--zone"},
    "gh": {"-R", "--repo"},
    "cargo": {"--manifest-path", "-C"},
}


@dataclass
class Simple:
    """one program with its words, and the files that its output goes to"""

    words: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    then: str = ""  # what stands behind it: && || | & ; or nothing


def _closing(text: str, i: int) -> int:
    """the end of $( ... ), i stands behind the opening bracket"""
    depth, quote = 1, ""
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return len(text)


def split(text: str) -> tuple[list[Simple], list[tuple[str, Simple | None]]]:
    """the simple commands of a text, and the texts inside it that are commands again, with the shell that reads them, if it is one"""
    out, inner = [Simple()], []
    word, has, target, documents, i = "", False, False, [], 0

    def end_word() -> None:
        nonlocal word, has, target
        if has:
            (out[-1].files if target else out[-1].words).append(word)
            target = False
        word, has = "", False

    def end_command(then: str = "") -> None:
        nonlocal target
        end_word()
        target = False
        if out[-1].words or out[-1].files:
            out[-1].then = then
            out.append(Simple())
        elif len(out) > 1 and out[-2].then in ("", ")") and then != "(":  # behind a bracket
            out[-2].then = then

    while i < len(text):
        c = text[i]
        if c == "\\":
            if text[i + 1 : i + 2] != "\n":
                word, has = word + text[i + 1 : i + 2], True
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            j = len(text) if j < 0 else j
            word, has, i = word + text[i + 1 : j], True, j + 1
        elif c == '"':
            i, has = i + 1, True
            while i < len(text) and text[i] != '"':
                if text[i] == "\\" and text[i + 1 : i + 2] in ('"', "\\", "$", "`", "\n"):
                    word += text[i + 1].replace("\n", "")
                    i += 2
                elif text.startswith("$(", i) and not text.startswith("$((", i):
                    j = _closing(text, i + 2)
                    inner.append((text[i + 2 : j], None))
                    word, i = word + text[i : j + 1], j + 1
                elif text[i] == "`":
                    j = text.find("`", i + 1)
                    j = len(text) if j < 0 else j
                    inner.append((text[i + 1 : j], None))
                    word, i = word + text[i : j + 1], j + 1
                else:
                    word, i = word + text[i], i + 1
            i += 1
        elif text.startswith("$(", i) and not text.startswith("$((", i):
            j = _closing(text, i + 2)
            inner.append((text[i + 2 : j], None))
            word, has, i = word + text[i : j + 1], True, j + 1
        elif c == "`":
            j = text.find("`", i + 1)
            j = len(text) if j < 0 else j
            inner.append((text[i + 1 : j], None))
            word, has, i = word + text[i : j + 1], True, j + 1
        elif c == "#" and not has:
            i = text.find("\n", i)
            i = len(text) if i < 0 else i
        elif c in "<>" or (c == "&" and text[i + 1 : i + 2] == ">"):
            if word.isdigit():
                word, has = "", False
            end_word()
            op = re.match(r"&?>>?\|?|<<<|<<-?|<>|<&|<|>&", text[i:])[0]
            i += len(op)
            if text[i : i + 1] == "&":  # 2>&1
                m = re.match(r"&\d*-?", text[i:])
                i += len(m[0])
            elif op in ("<<", "<<-"):
                m = re.match(r"\s*(['\"]?)([^\s'\";|&<>()]+)\1", text[i:])
                if m:
                    documents.append((m[2], op == "<<-", out[-1]))
                    i += len(m[0])
            else:
                target = True
        elif c == "\n":
            command = out[-1]
            end_command(";")
            i += 1
            for mark, tabs, owner in documents:  # what follows is text for a program, not a command
                lines, start = [], i
                while start < len(text):
                    stop = text.find("\n", start)
                    stop = len(text) if stop < 0 else stop
                    line, start = text[start:stop], stop + 1
                    if (line.lstrip("\t") if tabs else line) == mark:
                        break
                    lines.append(line)
                i = min(start, len(text))
                shell = next((c for c in (owner, command) if c.words and os.path.basename(c.words[0]) in SHELLS), None)
                if shell:
                    inner.append(("\n".join(lines), shell))
            documents = []
        elif c in ";&|()":
            then = next((x for x in ("&&", "||", "|&", ";;") if text.startswith(x, i)), c)
            end_command(then[0] if then in ("|&", ";;") else then)
            i += len(then)
        elif c in " \t\r":
            end_word()
            i += 1
        else:
            word, has, i = word + c, True, i + 1
    end_command()
    return [s for s in out if s.words or s.files], inner


def decide(simple: list[Simple]) -> list[bool]:
    """For every command: has it ended well for sure if the whole line has? In `a && b` both have, in `a; b`, `a | b`, `a || b` and `a & b` one cannot tell about a."""
    out, strict, pipes, depth, statements = [False] * len(simple), False, False, 0, [[]]
    for i, c in enumerate(simple):
        first, inside = c.words[0] if c.words else "", depth > 0
        depth = max(0, depth + (first in ("if", "while", "until", "for", "case")) - (first in ("fi", "done", "esac")))
        statements[-1].append((i, strict, pipes, inside or depth > 0 or first in KEYWORDS))
        if first == "set":
            strict |= any(re.fullmatch(r"-[a-z]*e[a-z]*", w) or w == "errexit" for w in c.words[1:])
            pipes |= "pipefail" in c.words
        if c.then in (";", "&"):
            statements.append([])
    statements = [x for x in statements if x]
    for x in statements:
        last = x is statements[-1]
        if simple[x[-1][0]].then == "&" or not last and (not x[-1][1] or any(simple[i].then in ("&&", "||") for i, *_ in x[:-1])):
            continue  # its result is lost, unless `set -e` ends the line there
        known = True
        for n in range(len(x) - 1, -1, -1):
            i, _, pipes, hidden = x[n]
            then, before = simple[i].then if n < len(x) - 1 else "", simple[x[n - 1][0]].then if n else ""
            if then == "||":
                break
            start = n
            while start and simple[x[start - 1][0]].then == "|":
                start -= 1
            behind = simple[x[start - 1][0]].then if start else ""  # what stands before the whole pipe
            out[i] = known and not hidden and behind != "||" and (then != "|" or pipes)
            if before == "||":
                break
    return out


@dataclass
class Read:
    """what rules can know about a command"""

    runs: list[str] = field(default_factory=list)  # git, git push, git push origin, git push --force, rm -r build
    names: list[str] = field(default_factory=list)  # every word that can be a file
    sure: list[str] = field(default_factory=list)  # those that have ended well for sure if the line has
    last: list[str] = field(default_factory=list)  # those of the last command, if it is one of them
    parts: list["Read"] = field(default_factory=list)  # the same for every command of the line by itself


def _name(word: str, folder: Path) -> str:
    """a path the way rules write it: inside the folder relative to it, otherwise from the home folder with ~"""
    home = str(Path.home())
    word = re.sub(r"^(\$HOME|\$\{HOME\})(?=/|$)", "~", word)
    if word.startswith("/"):
        flat = os.path.normpath(word) + ("/" if word.endswith("/") and len(word) > 1 else "")
        for base in {str(folder), os.path.realpath(folder)}:
            if flat == base or flat.startswith(base + "/"):
                return flat[len(base) + 1 :] or "."
        return "~" + flat[len(home) :] if flat == home or flat.startswith(home + "/") else flat
    return re.sub(r"^(\./)+(?=.)", "", word)


def read(command: str, folder: Path | str = ".", depth: int = 0) -> Read:
    whole, at = Read(), Path(folder)
    simple, inner = split(command)
    for s, sure in zip(simple, decide(simple)):
        r, words, texts = Read(), list(s.words), [t for t, shell in inner if shell is s]
        r.names += [_name(f, at) for f in s.files]
        while words and (words[0] in KEYWORDS or re.match(r"[A-Za-z_]\w*\+?=", words[0])):
            words.pop(0)
        while words and os.path.basename(words[0]) in WRAPPERS:
            wrapper = os.path.basename(words.pop(0))
            r.runs.append(wrapper)
            while words and (words[0].startswith("-") or re.match(r"[A-Za-z_]\w*=", words[0])):
                takes = words.pop(0) in WRAPPER_VALUES.get(wrapper, ())
                if takes and words:
                    words.pop(0)
            if wrapper in ("timeout", "gtimeout") and words:
                words.pop(0)
        if words:
            program = os.path.basename(words[0])
            if program in SHELLS and "-c" in words[1:-1]:
                texts.append(words[words.index("-c") + 1])
            elif program in SHELLS and any(re.fullmatch(r"-[a-z]*c", w) for w in words[1:-1]):
                texts.append(words[next(i for i, w in enumerate(words) if re.fullmatch(r"-[a-z]*c", w)) + 1])
            elif program == "eval":
                texts.append(" ".join(words[1:]))
            plain, options, skip, open_ = [program], [], False, True
            for w in words[1:]:
                if skip:
                    skip = False
                elif w == "--" and open_ and program not in ("npm", "pnpm", "yarn"):  # behind it nothing is an option any more; npm hands on what follows
                    open_ = False
                elif w.startswith("-") and len(w) > 1 and open_:
                    options.append(w.split("=", 1)[0])
                    if re.fullmatch(r"-[A-Za-z]{2,5}", w):  # -rf is -r and -f
                        options += [f"-{x}" for x in w[1:]]
                    skip = "=" not in w and len(plain) == 1 and w in VALUES.get(program, ())
                else:
                    plain.append(w if open_ or not w.startswith("-") else f"-- {w}")
            options = [o for i, o in enumerate(options) if not (o.startswith("--") and "--no-" + o[2:] in options[i + 1 :])]  # --dry-run --no-dry-run
            files = [_name(w, at) for w in plain[1:]]
            r.runs += [" ".join(plain[:n]) for n in range(1, min(len(plain), 8) + 1)]
            r.runs += [f"{' '.join(plain[:n])} {o}" for o in options[:20] for n in range(1, min(len(plain), 3) + 1)]
            r.runs += [f"{program} {o} {f}" for o in options[:6] for f in files[:12]]
            r.names += files
        _add(whole, r, sure)
        for text in texts * (depth < 4):
            _add(whole, read(text, folder, depth + 1), sure)
    for text in [t for t, shell in inner if shell is None] * (depth < 4):
        _add(whole, read(text, folder, depth + 1), False)
    whole.runs, whole.names, whole.sure = _once(whole.runs, 600), _once(whole.names, 300), _once(whole.sure, 600)
    return whole


def _once(items: list[str], most: int) -> list[str]:
    return list(dict.fromkeys(items))[:most]


def _add(whole: Read, r: Read, sure: bool) -> None:
    """one command of a line, or a line inside it"""
    if r.runs or r.names:
        whole.parts += r.parts or [Read(_once(r.runs, 600), _once(r.names, 300))]
        won = (r.sure if r.parts else r.runs) if sure else []
        whole.runs, whole.names, whole.sure, whole.last = whole.runs + r.runs, whole.names + r.names, whole.sure + won, (r.last if r.parts else r.runs) if sure else []
