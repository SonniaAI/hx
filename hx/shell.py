"""Reads a line of shell well enough for rules to speak about it: which programs run, with which options, on which files.

This is not a shell. It follows quotes, lists, pipes, $( ), backticks, here-documents, `bash -c` and the usual wrappers such as sudo or env.
A command that is put together while it runs (from a variable, by a script) stays hidden from it. So rules about commands
stop mistakes and habits; for what must never happen, rules about files and a machine without the rights are the safer way.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
import fnmatch
import os
from pathlib import Path
import re
import shlex

WRAPPERS = {"env", "nohup", "time", "command", "exec", "xargs", "nice", "ionice", "timeout", "gtimeout", "stdbuf", "setsid", "sudo", "doas", "builtin", "caffeinate", "coproc", "busybox", "watch", "flock", "parallel", "taskset", "chrt", "unbuffer", "chronic", "strace"}
WRAPPER_VALUES = {  # their options that take a value
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "--user", "--group", "--host", "--prompt", "--chdir", "--chroot"}, "doas": {"-u", "-C"},
    "env": {"-u", "-C", "--unset", "--chdir"}, "xargs": {"-n", "-P", "-I", "-L", "-d", "-s", "-E", "-a", "--max-args", "--max-procs", "--delimiter", "--max-chars", "--arg-file"},
    "nice": {"-n", "--adjustment"}, "ionice": {"-c", "-n", "--class", "--classdata"}, "timeout": {"-k", "-s", "--kill-after", "--signal"}, "gtimeout": {"-k", "-s", "--kill-after", "--signal"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"}, "time": {"-f", "-o", "--format", "--output"}, "exec": {"-a"}, "watch": {"-n", "--interval"}, "flock": {"-w", "-E", "--timeout"}, "parallel": {"-j", "--jobs"}, "strace": {"-e", "-o", "-p"},
}
OPERANDS = {"timeout", "gtimeout", "flock", "taskset", "chrt"}  # the first word behind their options is not the program
# programs that start another one: the words before it, and their options that take a value
STARTERS = {
    **dict.fromkeys(("npx", "bunx", "pnpx", "uvx"), {""}), "npm": {"exec", "x"}, "pnpm": {"exec", "dlx"}, "yarn": {"exec", "dlx"}, "bun": {"x"},
    **dict.fromkeys(("uv", "poetry", "pipenv", "pdm", "rye", "pipx"), {"run"}), "bundle": {"exec"},
}
STARTER_VALUES = {"-p", "--package", "--with", "--python", "--extra", "--group", "--env-file", "--from", "--spec", "--project", "--directory", "--filter", "-C", "-w", "--workspace"}
DEEPEST = 10  # commands inside commands
MOST = 1000  # so many files of a line are looked at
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
    "redis-cli": {"-h", "-p", "-s", "-a", "-u", "-n", "-r", "-i", "--user", "--pass", "--cacert", "--cert", "--key"},
}

# other spellings of an option: rules know both
SAME = {
    "rm": (("-r", "-R", "--recursive"), ("-f", "--force")),
    "git push": (("-f", "--force"), ("-d", "--delete"), ("-n", "--dry-run")),
    "git clean": (("-f", "--force"), ("-n", "--dry-run")),
    "git branch": (("-d", "--delete"), ("-f", "--force"), ("-m", "--move")),
    "git commit": (("-n", "--no-verify"), ("-a", "--all")),
    "git checkout": (("-f", "--force"),),
    "git switch": (("-f", "--force", "--discard-changes"),),
    "git restore": (("-S", "--staged"), ("-W", "--worktree")),
}
OFF = {"false", "none", "no", "0", "off"}  # --dry-run=none is no dry run
# programs that search: the first word is a pattern and no file, and these options take a value wherever they stand
SEARCHERS = {"grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack"}
SEARCH_VALUES = {"-g", "--glob", "--iglob", "-t", "--type", "-T", "--type-not", "-A", "-B", "-C", "--after-context", "--before-context", "--context", "-m", "--max-count", "-e", "--regexp", "-f", "--file", "-E", "--encoding", "-r", "--replace",
                 "--sort", "--sortr", "-j", "--threads", "-d", "--max-depth", "--include", "--exclude", "--exclude-dir", "--exclude-from", "--ignore-file", "--color", "--colour"}
PATTERNS = {"-e", "--regexp", "-f", "--file", "--files"}  # with one of these no word is a pattern
LEFT_OUT = re.compile(r"--(exclude|exclude-dir|ignore|ignore-glob|ignore-pattern)(=|$)|(-g|--i?glob)=?!|:(!|\^|\(exclude)")  # --exclude='*.pem', -g '!*.pem', ':!*.pem': it does not touch these files


@dataclass(frozen=True)
class Word:
    """a word of a line: what the program gets, and how it stands there"""

    value: str
    source: str

    @property
    def fixed(self) -> bool:
        """does the program get exactly this, or does the shell put something in: a variable, the names of files?"""
        s, i, quote = self.source, 0, ""
        while i < len(s):
            c = s[i]
            if quote == "'":
                quote = "" if c == "'" else quote
            elif c == "\\":
                i += 1
            elif c == "`" or c == "$" and re.match(r"[\w{(*@#?$!-]", s[i + 1 : i + 2]):
                return False
            elif c == '"':
                quote = "" if quote else c
            elif not quote and (c == "'" or c in "*?[" or c == "~" and not i or re.match(r"\{[^{}]*(,|\.\.)[^{}]*\}", s[i:])):
                if c != "'":
                    return False
                quote = c
            i += 1
        return True


@dataclass
class Simple:
    """one program with its words, and the files that its output goes to"""

    words: list[str] = field(default_factory=list)
    places: list[tuple[int, int]] = field(default_factory=list)  # where each word stands in the text
    files: list[str] = field(default_factory=list)
    given: str = ""  # <<< text
    then: str = ""  # what stands behind it: && || | & ; or nothing


def _escaped(m: re.Match) -> str:
    # what \n, \x41 or \101 mean in $'...'
    x = m[1]
    return chr(int(x[1:], 16)) if x[0] == "x" and len(x) > 1 else chr(int(x, 8) % 256) if x[0] in "01234567" else {"n": "\n", "t": "\t", "r": "\r"}.get(x, x)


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
    word, has, target, documents, i, begins = "", False, "", [], 0, 0

    def end_word() -> None:
        nonlocal word, has, target
        if has and target == "<<<":
            out[-1].given = word
        elif has:
            (out[-1].files if target else out[-1].words).append(word)
            out[-1].places += [(begins, min(i, len(text)))] * (not target)
        if has:
            target = ""
        word, has = "", False

    def end_command(then: str = "") -> None:
        nonlocal target
        end_word()
        target = ""
        if out[-1].words or out[-1].files:
            out[-1].then = then
            out.append(Simple())
        elif len(out) > 1 and out[-2].then in ("", ")") and then != "(":  # behind a bracket
            out[-2].then = then

    while i < len(text):
        c = text[i]
        begins = begins if has else i
        if c == "\\":
            if text[i + 1 : i + 2] != "\n":
                word, has = word + text[i + 1 : i + 2], True
            i += 2
        elif text.startswith("$'", i):
            j = re.compile(r"(?:[^'\\]|\\.)*", re.S).match(text, i + 2).end()
            word, has, i = word + re.sub(r"\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|.)", _escaped, text[i + 2 : j], flags=re.S), True, j + 1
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
                target = op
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
    began: list[str] = field(default_factory=list)  # what the same line has run before this command
    ended: list[str] = field(default_factory=list)  # those of them that have ended well for sure if this command begins: a in `a && b`


def _names(word: str, folder: Path, at: str = "") -> list[str]:
    """A path the way rules write it: inside the folder relative to it, otherwise from the home folder with ~. at: where the command runs, if it is not the folder.
    A path that leads out of the folder has two names, ../x and the one from the top."""
    home, base = str(Path.home()), str(folder)
    word = re.sub(r"^(\$HOME|\$\{HOME\})(?=/|$)", "~", re.sub(r"^(\$PWD|\$\{PWD\})(?=/|$)", at or base, word))
    if not word or "://" in word or re.match(r"~[^/]", word):
        return [word]
    slash, own = "/" if re.search(r"[^/]/+$", word) else "", word.startswith(("/", "~"))
    flat = re.sub("^//+", "/", os.path.normpath(home + word[1:] if word[0] == "~" else word if own else os.path.join(at or base, word)))
    out, inside = [], False
    for top in dict.fromkeys((base, os.path.realpath(folder))) if os.path.isabs(base) else ():
        if not inside and (flat == top or flat.startswith(top.rstrip("/") + "/")):
            out, inside = [(flat[len(top.rstrip("/")) + 1 :] or ".") + slash], True
    if not os.path.isabs(flat):  # nobody has said where the folder is
        return [flat + slash]
    if not inside and (not own or base.startswith(flat.rstrip("/") + "/")):  # a folder above this one is .. for the rules, however it is written
        out.append(os.path.relpath(flat, base) + slash)
    if not inside or (home + "/").startswith(base.rstrip("/") + "/"):
        out.append("~" + flat[len(home) :] + slash if flat == home or flat.startswith(home + "/") else flat + slash * (flat != "/"))
    return out


def _parts(word: str) -> list[str]:
    """a word and the files that stand inside it: --file=x, @x, file=@x, host:x"""
    value = re.sub(r"^(-[\w-]*|[\w.-]+)=", "", word)
    file = value[1:] if value.startswith("@") else value
    behind = re.match(r"[\w.@-]+:(?!//)(.+)", file)  # server:file, HEAD:file
    return [w for w in dict.fromkeys((word * (not word.startswith("-")), file * (file != word), behind[1] if behind else "")) if w]


def _name(word: str, folder: Path) -> str:
    return _names(word, folder)[0]


def _moved(words: list[str], at: str, folder: Path) -> str:
    """where a `cd` leads, or nothing if one cannot tell"""
    to = next((w for w in words[1:] if not w.startswith("-") or w == "-"), "~")
    to = re.sub(r"^(\$HOME|\$\{HOME\}|~)(?=/|$)", str(Path.home()), re.sub(r"^(\$PWD|\$\{PWD\})(?=/|$)", at or str(folder), to))
    return "" if to == "-" or re.search(r"[$`*?]", to) else os.path.normpath(os.path.join(at or str(folder), to))


def _filled(word: str, known: dict[str, str]) -> str:
    """a word with the variables that the line itself has set"""
    return re.sub(r"\$(?:(\w+)|\{(\w+)\})", lambda m: known.get(m[1] or m[2], m[0]), word)


def _learn(word: str, known: dict[str, str]) -> None:
    """NAME=value. A folder that mktemp makes lies in /tmp; what another command prints is not known"""
    if m := re.fullmatch(r"([A-Za-z_]\w*)=(.*)", word, re.S):
        value = "/tmp/from-mktemp" if re.fullmatch(r"\$\(\s*mktemp\b[^()]*\)|`\s*mktemp\b[^`]*`", m[2]) else _filled(m[2], known)
        known.pop(m[1], None)
        if not re.search(r"[$`]", value):
            known[m[1]] = value


def _unwrapped(words: list[str]) -> tuple[list[str], list[str]]:
    """what stands before a program and starts it, such as sudo, env or timeout, and the words from the program on"""
    wrappers: list[str] = []
    while words and os.path.basename(words[0]) in WRAPPERS:
        wrapper, *words = words
        wrapper = os.path.basename(wrapper)
        wrappers.append(wrapper)
        while words and (words[0].startswith("-") or re.match(r"[A-Za-z_]\w*=", words[0])):
            option, *words = words
            if wrapper == "env" and (m := re.fullmatch(r"(?:-S|--split-string=?)(.*)", option, re.S)) and (m[1] or words):
                words = [w for c in split(m[1] or words[0])[0] for w in c.words] + words[int(not m[1]) :]
            elif words and _takes(option, WRAPPER_VALUES.get(wrapper, set())):
                words = words[1:]
        if wrapper in OPERANDS and words:
            words = words[1:]
        if wrapper == "flock" and words[:1] == ["-c"]:
            words = ["sh", *words]
    return wrappers, words


@dataclass(frozen=True)
class Spot:
    """a program that a line starts, and where it stands there"""

    text: str  # as it stands in the line, from the program to its last word
    begin: int
    end: int
    words: list[Word]
    places: list[tuple[int, int]]  # where the words stand in this text
    folder: str | None  # where it runs, if one can tell; "" is the folder of the work
    piped: bool  # another program hands it something

    def behind(self, n: int) -> str:
        """what stands behind the first n words"""
        return self.text[self.places[n - 1][1] :]

    def between(self, n: int = 1) -> str:
        """what stands behind the first n words and is no word: 2>/dev/null"""
        return " ".join(filter(None, (self.text[a:b].replace("\\\n", " ").strip() for (_, a), (b, _) in zip(self.places[n - 1 :], self.places[n:]))))


def spots(text: str, folder: Path | str = ".", at: str | None = "", depth: int = 0) -> list[Spot]:
    """The programs of a line that can be exchanged for others: those that stand in it as they are, also inside $( ). A text in quotes for another shell is left alone."""
    out: list[Spot] = []
    simple, inner = split(text)
    piped = False
    for s in simple:
        words = list(s.words)
        while words and (words[0] in KEYWORDS or re.match(r"[A-Za-z_]\w*\+?=", words[0])):
            words.pop(0)
        words = _unwrapped(words)[1]
        first = len(s.words) - len(words)
        if words and s.words[first:] == words:  # env -S has taken words apart
            places = s.places[first:]
            begin, end = places[0][0], places[-1][1]
            out.append(Spot(text[begin:end], begin, end, [Word(w, text[a:b]) for w, (a, b) in zip(words, places)], [(a - begin, b - begin) for a, b in places], at, piped or bool(s.given)))
        piped = s.then == "|"
        if words[:1] in (["cd"], ["pushd"], ["popd"]):
            to = _moved(words, at, Path(folder)) if at is not None and words[0] != "popd" else ""
            at = to if to and s.then in ("&&", ";", "") and "(" not in text else None
    if depth < DEEPEST:
        start = 0
        for part, shell in inner:
            where = text.find(part, start) if shell is None and part.strip() else -1
            if where > 0 and text[where - 1] in "(`" and "\\" not in part * (text[where - 1] == "`"):
                out += [dataclasses.replace(x, begin=x.begin + where, end=x.end + where) for x in spots(part, folder, at if not re.search(r"\bcd\b", text) else None, depth + 1)]
                start = where
    return sorted(out, key=lambda x: x.begin)


def covers(text: str, star: bool, words: list[str], plain: list[str], options: list[str]) -> bool:
    """Is it the command that a rule names, although its options stand elsewhere or others stand between them? `docker run -v a:b --privileged x` is a `docker run --privileged`.
    star: a star in the text stands for anything, and not for itself. plain: the words of the command without the options; options: all spellings of these"""
    named = text.split()
    named = named[: len(named) - (star and named[-1:] == ["*"])]
    if not any(re.match("-[^ ]", w) for w in named[1:]):
        return False  # without options the first words say it all
    same = lambda a, b: a == b or star and "*" in b and fnmatch.fnmatchcase(a, b)  # noqa: E731
    pairs = [*zip(words, words[1:]), *(tuple(w.split("=", 1)) for w in words if re.match("-[^=]*=", w))]

    def fits(i: int, rest: list[str]) -> bool:
        if i == len(named):
            return len(rest) < len(plain) and all(map(same, plain[1:], rest))
        w = named[i]
        if not re.match("-[^ ]", w):
            return fits(i + 1, [*rest, w])
        if "=" in w:
            return any(same(f"{a}={b}", w) for a, b in pairs) and fits(i + 1, rest)
        value = i + 1 < len(named) and named[i + 1][:1] != "-" and any(a == w and same(b, named[i + 1]) for a, b in pairs) and fits(i + 2, rest)  # -p a.json belongs together
        return value or (w in options or re.fullmatch("-[A-Za-z]{2,5}", w) is not None and all(f"-{x}" in options for x in w[1:])) and fits(i + 1, rest)  # -rf is -r -f
    return same(plain[0], named[0]) and fits(1, [])


def read(command: str, folder: Path | str = ".", depth: int = 0, at: tuple[str, ...] = ("",), known: dict[str, str] | None = None, wanted: dict[str, bool] | None = None) -> Read:
    """at: where it runs, if that is not the folder; several places if one cannot tell. known: the variables that the line around it has set. wanted: the commands that rules name, and whether a star in them stands for anything; which of them it is comes into `runs` as well"""
    whole, base, known = Read(), Path(folder), dict(known if known is not None else {"HOME": "~", "TMPDIR": "/tmp"})
    simple, inner = split(command)
    spoken = ""  # what echo has handed to the next command
    began: list[str] = []  # what has run before a command
    ended: list[str] = []  # what must have ended well before it
    beside: list[str] = []  # what runs at the same time, in a pipe
    either = False  # behind || one cannot tell any more which of them has run
    piped: list[str] = []  # the programs before this one in a pipe
    for n, (s, sure) in enumerate(zip(simple, decide(simple))):
        r, words, texts, first = Read(), list(s.words), [t for t, shell in inner if shell is s], len(whole.parts)
        r.names += [n for f in s.files for a in at for n in _names(_filled(f, known), base, a)]
        if "function" in words[:1]:
            words = words[2:]
        while words and (words[0] in KEYWORDS or re.match(r"[A-Za-z_]\w*\+?=", words[0])):
            _learn(words.pop(0), known)
        for w in words[1:] if words[:1] in (["export"], ["local"], ["declare"], ["readonly"], ["typeset"]) else ():
            _learn(w, known)
        words = [_filled(w, known) for w in words]
        if words[:1] == ["command"] and words[1:2] in (["-v"], ["-V"]):  # it only looks for the program
            words = ["which", *words[2:]]
        wrappers, words = _unwrapped(words)
        r.runs += wrappers
        if words:
            program = os.path.basename(words[0])
            if program in SHELLS and "-c" in words[1:-1]:
                texts.append(words[words.index("-c") + 1])
            elif program in SHELLS and any(re.fullmatch(r"-[a-z]*c", w) for w in words[1:-1]):
                texts.append(words[next(i for i, w in enumerate(words) if re.fullmatch(r"-[a-z]*c", w)) + 1])
            elif program == "eval":
                texts.append(" ".join(words[1:]))
            elif program == "trap" and len(words) > 2:
                texts.append(words[1])
            elif program in SHELLS and all(w.startswith("-") for w in words[1:]):  # it reads what it is given
                texts += [s.given] * bool(s.given) + [spoken] * bool(spoken)
            elif program in ("su", "script") and (c := next((i for i, w in enumerate(words[:-1]) if re.fullmatch(r"-[a-z]*c|--command", w)), 0)):
                texts.append(words[c + 1])
            spoken = " ".join(w for w in words[1:] if not re.fullmatch("-[neE]+", w)).replace("\\n", "\n") if program in ("echo", "printf") and s.then == "|" else ""
            plain, options, skip, open_, named, searches = [program], [], "", True, [], program in SEARCHERS
            for w in words[1:]:
                if skip:
                    named += [w] * (not LEFT_OUT.match(skip if not re.fullmatch("-g|--i?glob", skip) else skip + w[:1]) and not (searches and skip in ("-e", "--regexp")))
                    skip = ""
                elif LEFT_OUT.match(w) and "=" in w or LEFT_OUT.match(w) and w[0] == ":":
                    pass
                elif w == "--" and open_ and program not in ("npm", "pnpm", "yarn"):  # behind it nothing is an option any more; npm hands on what follows
                    open_ = False
                elif w.startswith("-") and len(w) > 1 and open_:
                    options += [w.split("=", 1)[0]] * (w.partition("=")[2].lower() not in OFF)
                    if re.fullmatch(r"-[A-Za-z]{2,5}" if program not in ("rm", "git") else r"-[A-Za-z]{2,}", w):  # -rf is -r and -f; others have words behind one dash, such as -delete
                        options += [f"-{x}" for x in w[1:]]
                    named += [w] * ("=" in w)
                    skip = w if "=" not in w and (w in SEARCH_VALUES if searches else len(plain) == 1 and w in VALUES.get(program, ()) or LEFT_OUT.fullmatch(w)) else ""
                else:
                    plain.append(w if open_ or not w.startswith("-") else f"-- {w}")
            options = [o for i, o in enumerate(dict.fromkeys(options)) if not (o.startswith("--") and "--no-" + o[2:] in options[i + 1 :])]  # --dry-run --no-dry-run
            verb = " ".join(plain[:2]) if program == "git" else program
            if verb == "git push":  # +main is a push by force, :main deletes
                options += [o for w in plain[2:] for sign, o in (("+", "--force"), (":", "--delete")) if w.startswith(sign) and len(w) > 1]
            options += [o for group in SAME.get(verb, ()) if set(group) & set(options) for o in group if o not in options]
            if verb == "git branch" and {"--delete", "--force"} <= set(options):
                options.append("-D")
            here = tuple(_moved(["cd", words[i + 1]], a, base) or a for a in at for i in [words.index("-C")]) if program == "git" and "-C" in words[1:-1] else at
            said = set(plain[1:]) if program in ("echo", "printf") else {b for a, b in zip(words, words[1:]) if re.fullmatch(r"-[a-z]*m|--message", a)} if program == "git" else set()  # text, no files
            grep = 2 if plain[:2] == ["git", "grep"] else 1
            behind = plain[grep + ((searches or grep == 2) and not PATTERNS & set(options)) :]  # what is searched for is no file
            files = [n for w in behind if w not in said for a in here for n in _names(w, base, a)]
            r.runs += [" ".join([*before, *plain[:n]]) for before in ([], *([w] for w in wrappers)) for n in range(1, min(len(plain), 8) + 1)]  # npm install, sudo npm install
            r.runs += [f"{' '.join(plain[:n])} {o}" for o in options[:20] for n in range(1, min(len(plain), 3) + 1)]
            r.runs += [f"{program} {o} {f}" for o in options[:20] for f in files[:MOST]]
            r.runs += [t for t, star in (wanted or {}).items() if covers(t, star, words, plain, options) or (rest := t.partition(" "))[0] in wrappers and covers(rest[2], star, words, plain, options)]
            r.names += files + [n for w in [*behind, *named] if w not in said for x in _parts(w) for a in here for n in _names(x, base, a)]
            if (twin := re.fullmatch(r"(python|pip)[\d.]*", program)):  # python3 x is python x for a rule, and the other way round
                r.runs += [n + x[len(program) :] for n in (twin[1], twin[1] + "3") if n != program for x in r.runs if x.split(" ", 1)[0] == program]
            if "/" in words[0]:  # a rule can mean just the one in .venv/bin
                r.runs += [" ".join([words[0].removeprefix("./"), *plain[1:n]]) for n in range(1, min(len(plain), 5) + 1)]
            r.runs += [f"{x} | {program}" for x in piped]
            if program in SHELLS | {"eval", "source", "."}:  # bash <(curl ..) and bash -c "$(curl ..)" are a pipe in other words
                loaded = [m[1] for w in words[1:] for m in re.finditer(r"(?:\$\(|`)\s*([\w.-]+)", w)] + [os.path.basename(c.words[0]) for c in simple[n + 1 : n + 2] if s.then == "(" and c.words]
                r.runs += [f"{x} | {program}" for x in loaded]
            piped = [*piped, program] if s.then == "|" else []
            if depth < DEEPEST and (started := _started(program, words)):
                more = read(shlex.join(started), folder, depth + 1, at, known, wanted)
                r.runs, r.names = r.runs + more.runs, r.names + more.names
            for line in _handed(program, words) * (depth < DEEPEST):
                _add(whole, read(line, folder, depth + 1, at, known, wanted), False)
        _add(whole, r, sure)
        well = list(r.runs)
        for text in texts * (depth < DEEPEST):
            more = read(text, folder, depth + 1, at, known, wanted)
            well += more.sure
            _add(whole, more, sure)
        own = [x for part in whole.parts[first:] for x in part.runs]
        for part in whole.parts[first:]:
            part.began, part.ended = began + part.began, ended + part.ended
        either = either and s.then not in (";", "&") or s.then == "||"
        if s.then == "|":
            beside += own
        elif s.then != "&":
            began, beside = began + beside + own, []
            ended = [] if either or s.then != "&&" else ended + well
        if words and words[0] in ("cd", "pushd") and (to := tuple(filter(None, (_moved(words, a, base) for a in at)))):
            at = to if s.then in ("&&", ";", "") and "(" not in command else tuple(dict.fromkeys(at + to))[:4]  # behind a bracket it may count no more
    for text in [t for t, shell in inner if shell is None] * (depth < DEEPEST):
        _add(whole, read(text, folder, depth + 1, at, known, wanted), False)
    whole.runs, whole.names, whole.sure = _once(whole.runs, 6 * MOST), _once(whole.names, MOST), _once(whole.sure, 6 * MOST)
    return whole


def _started(program: str, words: list[str]) -> list[str]:
    """the command that `npx`, `uv run` or `python -m` starts"""
    rest = list(words[1:])
    if re.fullmatch(r"python[\d.]*|py", program):
        return rest[rest.index("-m") + 1 :] if "-m" in rest and all(w.startswith("-") for w in rest[: rest.index("-m")]) else []
    needs = STARTERS.get(program, set())
    while rest and (rest[0].startswith("-") or needs and needs != {""}):
        w = rest.pop(0)
        if w in needs:
            needs = set()
        elif not w.startswith("-"):
            return []
        elif w in STARTER_VALUES and rest:
            rest.pop(0)
    return [re.sub(r"(?<=.)@[^/]*$", "", rest[0]), *rest[1:]] if rest and program in STARTERS else []  # vercel@latest


def _handed(program: str, words: list[str]) -> list[str]:
    """the lines that find, ssh, `docker exec` or `kubectl exec` run; nobody hears how they have ended"""
    if program == "find":
        out, rest = [], list(words)
        while at := next((i for i, w in enumerate(rest) if w in ("-exec", "-execdir", "-ok", "-okdir")), None):
            rest = rest[at + 1 :]
            end = next((i for i, w in enumerate(rest) if w == ";" or w == "+" and i and rest[i - 1] == "{}"), len(rest))
            out.append(shlex.join(rest[:end]))
            rest = rest[end:]  # an -exec inside belongs to the command that has just been taken
        return out
    rest = list(words[1:])
    if program == "git":
        at = next((i + 2 for i, two in enumerate(zip(rest, rest[1:])) if two in (("submodule", "foreach"), ("bisect", "run"))), len(rest))
        while at < len(rest) and rest[at] in ("--recursive", "--quiet", "-q"):
            at += 1
        return [" ".join(rest[at:])] * (at < len(rest))
    if program == "kubectl" and "exec" in rest and "--" in rest:
        return [shlex.join(rest[rest.index("--") + 1 :])]
    values = {"-e", "--env", "-u", "--user", "-w", "--workdir", "--env-file", "--index"} if program in ("docker", "podman") else {f"-{x}" for x in "BbcDEeFIiJLlmOopQRSWw"} if program == "ssh" else None
    if values is None or program != "ssh" and "exec" not in rest[:2]:
        return []
    rest = rest if program == "ssh" else rest[rest.index("exec") + 1 :]
    while rest and rest[0].startswith("-"):
        if _takes(rest.pop(0), values) and rest:
            rest.pop(0)
    return [" ".join(rest[1:]) if program == "ssh" else shlex.join(rest[1:])] * (len(rest) > 1)


def _takes(option: str, values: set[str]) -> bool:
    """does the next word belong to it? In -iu it belongs to -u, in -uroot the value is there already"""
    if option.startswith("--"):
        return option in values
    return next((n == len(option) - 2 for n, x in enumerate(option[1:]) if f"-{x}" in values), False)


def _once(items: list[str], most: int) -> list[str]:
    return list(dict.fromkeys(items))[:most]


def _add(whole: Read, r: Read, sure: bool) -> None:
    """one command of a line, or a line inside it"""
    if r.runs or r.names:
        whole.parts += r.parts or [Read(_once(r.runs, 6 * MOST), _once(r.names, MOST))]
        won = (r.sure if r.parts else r.runs) if sure else []
        whole.runs, whole.names, whole.sure, whole.last = whole.runs + r.runs, whole.names + r.names, whole.sure + won, (r.last if r.parts else r.runs) if sure else []
