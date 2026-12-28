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


def split(text: str) -> tuple[list[Simple], list[str]]:
    """the simple commands of a text, and the texts inside it that are commands again"""
    out, inner = [Simple()], []
    word, has, target, documents, i = "", False, False, [], 0

    def end_word() -> None:
        nonlocal word, has, target
        if has:
            (out[-1].files if target else out[-1].words).append(word)
            target = False
        word, has = "", False

    def end_command() -> None:
        nonlocal target
        end_word()
        target = False
        if out[-1].words or out[-1].files:
            out.append(Simple())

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
                    inner.append(text[i + 2 : j])
                    word, i = word + text[i : j + 1], j + 1
                elif text[i] == "`":
                    j = text.find("`", i + 1)
                    j = len(text) if j < 0 else j
                    inner.append(text[i + 1 : j])
                    word, i = word + text[i : j + 1], j + 1
                else:
                    word, i = word + text[i], i + 1
            i += 1
        elif text.startswith("$(", i) and not text.startswith("$((", i):
            j = _closing(text, i + 2)
            inner.append(text[i + 2 : j])
            word, has, i = word + text[i : j + 1], True, j + 1
        elif c == "`":
            j = text.find("`", i + 1)
            j = len(text) if j < 0 else j
            inner.append(text[i + 1 : j])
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
            end_command()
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
                if owner.words and os.path.basename(owner.words[0]) in SHELLS or command.words and os.path.basename(command.words[0]) in SHELLS:
                    inner.append("\n".join(lines))
            documents = []
        elif c in ";&|()":
            end_command()
            i += 1
        elif c in " \t\r":
            end_word()
            i += 1
        else:
            word, has, i = word + c, True, i + 1
    end_command()
    return [s for s in out if s.words or s.files], inner


@dataclass
class Read:
    """what rules can know about a command"""

    runs: list[str] = field(default_factory=list)  # git, git push, git push origin, git push --force, rm -r build
    names: list[str] = field(default_factory=list)  # every word that can be a file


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
    r, at = Read(), Path(folder)
    simple, inner = split(command)
    for s in simple:
        words = list(s.words)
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
        r.names += [_name(f, at) for f in s.files]
        if not words:
            continue
        program = os.path.basename(words[0])
        if program in SHELLS and "-c" in words[1:-1]:
            inner.append(words[words.index("-c") + 1])
        elif program in SHELLS and any(re.fullmatch(r"-[a-z]*c", w) for w in words[1:-1]):
            inner.append(words[next(i for i, w in enumerate(words) if re.fullmatch(r"-[a-z]*c", w)) + 1])
        elif program == "eval":
            inner.append(" ".join(words[1:]))
        plain, options, skip = [program], [], False
        for w in words[1:]:
            if skip:
                skip = False
            elif w.startswith("-") and len(w) > 1:
                options.append(w.split("=", 1)[0])
                if re.fullmatch(r"-[A-Za-z]{2,5}", w):  # -rf is -r and -f
                    options += [f"-{x}" for x in w[1:]]
                skip = "=" not in w and len(plain) == 1 and w in VALUES.get(program, ())
            else:
                plain.append(w)
        files = [_name(w, at) for w in plain[1:]]
        r.runs += [" ".join(plain[:n]) for n in range(1, min(len(plain), 8) + 1)]
        r.runs += [f"{' '.join(plain[:n])} {o}" for o in options[:20] for n in range(1, min(len(plain), 3) + 1)]
        r.runs += [f"{program} {o} {f}" for o in options[:6] for f in files[:12]]
        r.names += files
    if depth < 4:
        for text in inner:
            more = read(text, folder, depth + 1)
            r.runs, r.names = r.runs + more.runs, r.names + more.names
    r.runs, r.names = list(dict.fromkeys(r.runs))[:600], list(dict.fromkeys(r.names))[:300]
    return r
