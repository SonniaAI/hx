"""A search with `rg` on a machine that has no ripgrep, put into the words of `git grep` or `grep`.

Models reach for ripgrep before anything else, and many machines lack it. A call is translated only if the same lines come out. Any other call stays as it
is, so it fails the way it would have failed. Files that git ignores stay out, as with ripgrep. Hidden files that belong to the project are searched as well.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import functools
import glob
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import warnings

from .shell import Word

SHORT = {
    "n": "line-number", "N": "no-line-number", "i": "ignore-case", "s": "case-sensitive", "S": "smart-case", "w": "word-regexp", "v": "invert-match", "F": "fixed-strings", "l": "files-with-matches", "c": "count",
    "o": "only-matching", "q": "quiet", "H": "with-filename", "I": "no-filename", "a": "text", "P": "pcre2", "u": "unrestricted", ".": "hidden", "e": "regexp", "g": "glob", "t": "type", "T": "type-not",
    "A": "after-context", "B": "before-context", "C": "context", "j": "threads",
}
VALUES = {"regexp", "glob", "type", "type-not", "after-context", "before-context", "context", "threads", "color", "sort"}
LETTERS = {"line-number": "n", "word-regexp": "w", "invert-match": "v", "files-with-matches": "l", "files-without-match": "L", "count": "c", "only-matching": "o", "quiet": "q"}
NOTHING = {"no-heading", "threads", "no-config", "no-messages", "no-require-git", "no-line-number", "case-sensitive", "sort", "color"}  # they change nothing here
CONTEXT = {"after-context": "-A", "before-context": "-B", "context": "-C"}
CLASSES = {"d": "[0-9]", "D": "[^0-9]", "s": "[[:space:]]", "S": "[^[:space:]]", "w": "[[:alnum:]_]", "W": "[^[:alnum:]_]"}
INSIDE = {"d": "0-9", "s": "[:space:]", "w": "[:alnum:]_"}
TYPES = {
    "c": "*.c *.h", "cpp": "*.cpp *.cc *.cxx *.hpp *.hh *.hxx *.h *.inl", "cs": "*.cs", "css": "*.css *.scss", "go": "*.go", "html": "*.htm *.html *.ejs", "java": "*.java *.jsp *.jspx *.properties", "js": "*.js *.jsx *.vue *.cjs *.mjs",
    "json": "*.json *.sarif", "kotlin": "*.kt *.kts", "lua": "*.lua", "markdown": "*.markdown *.md *.mdown *.mdwn *.mkd *.mkdn *.mdx", "php": "*.php *.php3 *.php4 *.php5 *.phtml", "proto": "*.proto", "py": "*.py *.pyi", "ruby": "*.rb *.gemspec *.rbw Gemfile Rakefile",
    "rust": "*.rs", "sh": "*.sh *.bash *.zsh *.ksh *.csh *.tcsh", "sql": "*.sql *.psql", "swift": "*.swift", "toml": "*.toml Cargo.lock", "ts": "*.ts *.tsx *.cts *.mts", "txt": "*.txt", "xml": "*.xml *.xsd *.xsl *.xslt", "yaml": "*.yaml *.yml",
}
TYPES |= {"md": TYPES["markdown"], "python": TYPES["py"], "typescript": TYPES["ts"], "rb": TYPES["ruby"], "yml": TYPES["yaml"]}


class Unlike(Exception):
    """There is no command here that finds the same."""


@dataclass
class Search:
    """what a line with rg asks for"""

    flags: set[str] = field(default_factory=set)
    patterns: list[Word] = field(default_factory=list)
    paths: list[Word] = field(default_factory=list)
    globs: list[str] = field(default_factory=list)
    context: dict[str, str] = field(default_factory=dict)
    unrestricted: int = 0


def understood(words: list[Word]) -> Search:
    out, plain, rest = Search(), [], list(words)

    def known(name: str, value: Word | None) -> None:
        if name in ("ignore-case", "case-sensitive", "smart-case"):  # the last one counts
            out.flags -= {"ignore-case", "smart-case"}
        if name in ("line-number", "no-line-number"):
            out.flags -= {"line-number"}
        if name == "regexp" and value:
            out.patterns.append(value)
        elif value and not value.fixed:
            raise Unlike(name)
        elif name == "glob" and value:
            out.globs.append(value.value)
        elif name in ("type", "type-not") and value:
            out.globs += [("!" * (name == "type-not")) + g for g in TYPES[value.value].split()] if value.value in TYPES else _no(name)
        elif name in CONTEXT and value:
            out.context[CONTEXT[name]] = value.value if value.value.isdigit() else _no(name)
        elif name == "color" and value and value.value not in ("never", "auto") or name == "sort" and value and value.value not in ("path", "none"):
            _no(name)
        elif name == "unrestricted":
            out.unrestricted += 1
        elif name in ("no-ignore", "no-ignore-vcs"):
            out.unrestricted = max(out.unrestricted, 1)
        elif name in LETTERS or name in ("ignore-case", "smart-case", "fixed-strings", "with-filename", "no-filename", "text", "pcre2", "hidden", "files"):
            out.flags.add(name)
        elif name not in NOTHING:
            _no(name)

    while rest:
        w = rest.pop(0)
        v = w.value
        if v == "--" and w.fixed:
            plain, rest = plain + rest, []
        elif not v.startswith("-") or v == "-":
            plain.append(w)
        elif not w.fixed:
            raise Unlike(v)
        elif v.startswith("--"):
            name, equals, value = v[2:].partition("=")
            if name in VALUES:
                known(name, Word(value, shlex.quote(value)) if equals else rest.pop(0) if rest else _no(name))
            else:
                known(_no(name) if equals else name, None)
        else:
            letters = v[1:]
            while letters:
                name, letters = SHORT.get(letters[0]) or _no(letters[0]), letters[1:]
                if name in VALUES:
                    known(name, Word(letters.removeprefix("="), shlex.quote(letters.removeprefix("="))) if letters else rest.pop(0) if rest else _no(name))
                    letters = ""
                else:
                    known(name, None)
    if not out.patterns and "files" not in out.flags:
        out.patterns = plain[:1] or _no("no pattern")
        plain = plain[1:]
    out.paths = plain
    return out


def _no(what: str) -> None:
    raise Unlike(what)


# ------------------------------------------------------------------------------------------------------------------------------------------- patterns
def _brackets(text: str, i: int) -> tuple[str, int]:
    """a class such as [^\\s"'] in the way of POSIX, and where it ends"""
    n, no = i + 1, text.startswith("^", i + 1)
    n += no
    first, items, last = "", "", ""
    begin = n
    while True:
        c = text[n : n + 1]
        if not c or text.startswith(("&&", "--", "~~"), n):
            raise Unlike("class")
        if c == "]" and n > begin:
            break
        if text.startswith("[:", n) and (m := re.compile(r"\[:\^?[a-z]+:\]").match(text, n)):
            if "^" in m[0]:
                raise Unlike("class")
            items, n = items + m[0], m.end()
            continue
        if c == "[":
            raise Unlike("class in a class")
        if c == "\\":
            c, n = text[n + 1 : n + 2], n + 1
            if c in INSIDE:
                items, n = items + INSIDE[c], n + 1
                continue
            c = "\t" if c == "t" else c
            if not c or c.isalnum():
                raise Unlike("class")
            n += 1
        elif text[n + 1 : n + 2] == "-" and text[n + 2 : n + 3] not in ("]", "\\", "[", ""):  # a-z
            items, n = items + text[n : n + 3], n + 3
            continue
        else:
            n += 1
        if c == "]":
            first = c
        elif c in "[^-":
            last += c * (c not in last)
        else:
            items += c
    last = "".join(c for c in "[^-" if c in last)
    if not no and not first and not items and last.startswith("^"):
        return ("\\^" if last == "^" else _no("class")), n + 1  # type: ignore[return-value]
    return f"[{'^' * no}{first}{items}{last}]", n + 1


def posix(text: str, printed: bool = False) -> str:
    """The pattern as an extended regular expression of POSIX that holds for the same lines. printed: the matches themselves come out, so their length counts."""
    out, i = "", 0
    while i < len(text):
        c, x = text[i], text[i + 1 : i + 2]
        if c == "\\":
            if x in CLASSES and x:
                out += CLASSES[x]
            elif x in ("b", "B"):
                out += "\\" + x
            elif x == "t":
                out += "\t"
            elif not x or x.isalnum() or x in "<>" or not x.isascii():
                raise Unlike("escape")
            else:
                out += "\\" + x if x in ".[{()*+?|^$\\" else x
            i += 2
        elif c == "[":
            part, i = _brackets(text, i)
            out += part
        elif text.startswith("(?:", i):
            out, i = out + "(", i + 3
        elif text.startswith("(?", i):
            raise Unlike("group")
        elif c in "*+?" or c == "{":
            m = re.compile(r"[*+?]|\{\d+(?:,\d*)?\}").match(text, i)
            out, i = out + (m[0] if m else "\\{"), m.end() if m else i + 1
            if m and text.startswith("?", i):  # as few as possible: the same lines, but other matches
                if printed:
                    raise Unlike("lazy")
                i += 1
        else:
            out, i = out + c, i + 1
    return out


def _empty(text: str) -> bool:
    """can the pattern match nothing at all?"""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            return any(not m[0] for t in ("", "ab", " -") for m in re.finditer(text, t))
    except re.error:
        return True


# -------------------------------------------------------------------------------------------------------------------------------------- the machine
def _run(argv: list[str], folder: str | Path, given: str = "") -> tuple[int, str]:
    try:
        r = subprocess.run(argv, cwd=folder, input=given, capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


@functools.lru_cache(maxsize=64)
def _can(tool: str, how: str) -> bool:
    """does this machine's grep understand it? -P is missing on macOS and in BusyBox, \\b in some others"""
    pattern = r"\bb\d(?=c)" if how == "P" else r"\bb1c"
    if tool == "grep":
        return _run(["grep", f"-{how}", pattern], ".", "a b1c\n") == (0, "a b1c\n")
    with tempfile.TemporaryDirectory(prefix="hx-grep-") as t:
        Path(t, "x").write_text("a b1c\n", encoding="utf-8")
        return _run(["git", "grep", "--no-index", "-h", f"-{how}", pattern, "--", "x"], t) == (0, "a b1c\n")


def _files(paths: list[Word], at: Path) -> list[Path] | None:
    """what the shell makes of the paths, or nothing if one cannot tell"""
    out: list[Path] = []
    for p in paths:
        if p.fixed:
            out.append(at / os.path.expanduser(p.value))
        elif re.search(r"[$`{]", p.source) or p.value.startswith("~"):
            return None
        else:
            found = sorted(glob.glob(p.value, root_dir=at))
            out += [at / f for f in found] or [at / p.value]
    return out


def _in_git(at: Path, files: list[Path]) -> bool:
    """can git search here, and would it leave out nothing that was named?"""
    code, top = _run(["git", "rev-parse", "--show-toplevel"], at)
    if code or not top.strip():
        return False
    root = Path(top.strip()).resolve()
    if any(not f.exists() or not f.resolve().is_relative_to(root) or f.is_symlink() for f in files):
        return False
    code, ignored = _run(["git", "check-ignore", "--stdin"], at, "\n".join(map(str, files or [at.resolve()])) + "\n")
    return code == 1 and not ignored


# -------------------------------------------------------------------------------------------------------------------------------------- the command
def _spec(g: str, under: str) -> list[str]:
    """the files that a glob of rg means, for git"""
    out, g = g.startswith("!"), g.removeprefix("!")
    magic = "exclude,glob" if out else "glob"
    if "/" in g.rstrip("/"):
        if under:
            raise Unlike("a path in the glob and another one")
        return [f":({magic}){g.removeprefix('/')}" + "**" * g.endswith("/")]
    if re.fullmatch(r"\*\.[\w.-]+", g) and not under:  # *.py: a folder of that name does no harm
        return [f":!{g}" if out else g]
    names = [f"{under}**/{g.rstrip('/')}"] * (not g.endswith("/")) + [f"{under}**/{g.rstrip('/')}/**"] * (out or g.endswith("/"))
    return [f":({magic}){n}" for n in names]


def _git_specs(s: Search, files: list[Path]) -> list[str]:
    includes = [g for g in s.globs if not g.startswith("!")]
    if includes and s.paths:
        if not all(p.fixed for p in s.paths) or not all(f.is_dir() for f in files):
            raise Unlike("globs for files that are named")
        out = [x for p in s.paths for g in includes for x in _spec(g, "" if os.path.normpath(p.value) == "." else os.path.normpath(p.value) + "/")]
        out = [shlex.quote(x) for x in out]
    else:
        out = [p.source for p in s.paths] + [shlex.quote(x) for g in includes for x in _spec(g, "")]
    return out + [shlex.quote(x) for g in s.globs if g.startswith("!") for x in _spec(g, "")]


HIDDEN = "'.[!./]*'"  # the grep of macOS holds a pattern against the whole path as well: with .* it would leave out ./a.py, and with .?* every folder below this one


def _grep_globs(s: Search) -> list[str]:
    out = []
    for g in s.globs:
        no, g = g.startswith("!"), g.removeprefix("!").removeprefix("**/")
        name = g.removesuffix("/**").rstrip("/")
        if "/" in name or not no and name != g:
            raise Unlike("a path in the glob")
        out += [f"--include={g}"] * (not no) + [f"--exclude={g}"] * (no and name == g) + [f"--exclude-dir={name}"] * (no and not g.startswith("*."))
    return [shlex.quote(x) for x in out]


def instead(words: list[Word], at: Path | None, piped: bool = False) -> str:
    """The command that finds what `rg` with these words would find. at: the folder it runs in, if that is known; piped: another program hands it the text. Raises Unlike if there is none."""
    s = understood(words)
    files = _files(s.paths, at) if at else None if s.paths else []
    reads = piped and not s.paths
    git = bool(at) and not reads and files is not None and _in_git(at, files)  # type: ignore[arg-type]
    if "files" in s.flags:
        if s.patterns or s.flags - {"files", "hidden"} or s.unrestricted or not git:
            raise Unlike("files")
        return " ".join(["git ls-files -co --exclude-standard", *(["--", *specs] if (specs := _git_specs(s, files or [])) else [])])
    patterns = [w.value for w in s.patterns]
    fixed = all(w.fixed for w in s.patterns)
    if "word-regexp" in s.flags and not all(re.fullmatch(r"\w+(\|\w+)*", p) for p in patterns):  # with other patterns the two do not agree on what a whole word is
        raise Unlike("whole words")
    if any(re.search(r"\n|(?<!\\)(?:\\\\)*\\[nr]", p) for p in patterns) or not fixed and any("\\" in w.source or "[" in w.source or "(?" in w.source for w in s.patterns):
        raise Unlike("pattern")
    if len(patterns) == 1 and patterns[0].startswith("(?i)") and "fixed-strings" not in s.flags:
        patterns, s.flags = [patterns[0][4:]], s.flags | {"ignore-case"}
    if "smart-case" in s.flags:
        if not fixed:
            raise Unlike("smart case")
        s.flags |= {"ignore-case"} if not any(c.isupper() for p in patterns for c in re.sub(r"\\.", "", p)) else set()
    tool, how = "git" if git else "grep", "E"
    if "fixed-strings" in s.flags:
        how = "F"
    else:
        if any(re.search(r"(?<!\\)(?:\\\\)*\\[bB]\)*[*+?{]", p) for p in patterns):
            raise Unlike("a word boundary several times")
        printed = "only-matching" in s.flags
        if printed and any(map(_empty, patterns)):
            raise Unlike("matches of nothing")
        try:
            if "pcre2" in s.flags or printed and any(re.search(r"\||\\[bB]", p) for p in patterns):  # which of several matches comes out: the longest one, or the first one as in rg
                raise Unlike("the first match")
            patterns = [posix(p, printed) for p in patterns] if fixed else patterns
            if any(re.search(r"(?<!\\)(?:\\\\)*\\[bB]", p) for p in patterns) and not _can(tool, "E"):
                raise Unlike("word boundary")
        except Unlike:
            how, patterns = "P", [w.value for w in s.patterns]
            if len(patterns) > 1 or not _can(tool, "P"):
                raise
    given = [w.source if p == w.value and not (p.startswith("-") and len(patterns) < 2) else shlex.quote(p) for p, w in zip(patterns, s.patterns)]
    text = [f"-e {p}" for p in given] if len(given) > 1 or patterns[0].startswith("-") else given
    letters = "".join(LETTERS[f] for f in LETTERS if f in s.flags)
    letters = letters.replace("n", "n" + "i" * ("ignore-case" in s.flags), 1) if "n" in letters else "i" * ("ignore-case" in s.flags) + letters
    names = "files-with-matches" in s.flags or "files-without-match" in s.flags
    one = files is not None and len(files) == 1 and files[0].is_file()  # then rg leaves out the name of the file
    letters += "" if names or reads else "h" if "no-filename" in s.flags else "H" if "with-filename" in s.flags and (one or not git) else "h" if one and git else ""
    letters += "I" * ("text" not in s.flags and s.unrestricted < 3 and not reads) + ("a" if "text" in s.flags or s.unrestricted > 2 else "") + how
    around = [f"{k}{v}" for k, v in s.context.items()]
    if git:
        specs = _git_specs(s, files or [])
        return " ".join(["git grep --untracked", *["--no-exclude-standard"] * (s.unrestricted > 0), f"-{letters}", *around, *text, *(["--", *specs] if specs else [])])
    if "count" in s.flags and not reads or files is None and at is None and not s.paths:
        raise Unlike("count")
    folders = not reads and (files is None or not files or any(not f.is_file() for f in files))
    hidden = "hidden" in s.flags or s.unrestricted > 1 or any(re.search(r"(^|/)\.[^./]", p.value) for p in s.paths)
    leave = [*_grep_globs(s), *(["--exclude-dir=.git"] if hidden else [f"--exclude-dir={HIDDEN}", f"--exclude={HIDDEN}"])] if folders else []
    paths = [p.source for p in s.paths] or ["."] * (not reads)
    return " ".join(["grep", f"-{'r' * folders}{letters}", *around, *leave, *text, *["--"] * any(p.startswith("-") for p in paths), *paths])
