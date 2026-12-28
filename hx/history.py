"""Past changes of a project that can be examined: finding them, putting the project back to the state before one, and running its tests there.

A change can be examined if it brought its own tests, and if these tell the state before it from the state after it. Whoever works on it
again gets a folder without a future: the files as they were, in a new repository with one commit. A worktree of git would share its objects
with the project, and `git log --all` would show the solution.
"""
from __future__ import annotations

from collections.abc import Iterator
import contextlib
from dataclasses import dataclass, field
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from .agent import shell

LINES = (5, 400)  # so many changed lines outside of tests
MOST_FILES = 30
DEEP = 12  # for every change that is wanted, so many of the newest ones are looked at
TEST_FOLDER = re.compile(r"(^|/)(tests?|__tests__|specs?|testdata|__snapshots__)/", re.I)
TEST_FILE = re.compile(r"(^|/)(test_[^/]*\.py|[^/]*_test\.(py|go|rb|exs?|cc|cpp|c)|[^/]*[._-](test|spec)\.[cm]?[jt]sx?|[^/]*_spec\.rb|[^/]*(Test|Tests|Spec|IT)\.(java|kt|scala|cs|php|swift))$|(^|/)tests/[^/]+(/main)?\.rs$|(^|/)__tests__/[^/]*\.[cm]?[jt]sx?$")
GENERATED = re.compile(r"(^|/)(package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|bun\.lockb?|go\.sum|[^/]*\.lock|[^/]*\.min\.(js|css)|[^/]*\.map|[^/]*\.pb\.go|[^/]*_pb2(_grpc)?\.pyi?|[^/]*[._]generated\.[^/]*)$|(^|/)(dist|vendor|node_modules|generated)/")
PROSE = re.compile(r"\.(md|mdx|rst|txt|adoc)$|(^|/)(docs?|changes|changelog\.d|newsfragments)/|(^|/)(CHANGE|HISTORY|AUTHORS|LICENSE)[^/]*$", re.I)
SOURCE = re.compile(r"\.(py|pyx|[cm]?[jt]sx?|vue|svelte|go|rs|java|kt|scala|rb|php|cs|swift|c|cc|cpp|h|hpp|ex|exs|sh|sql|lua|zig|dart)$")
INSTALLED = ("node_modules", ".venv", "venv")  # what a fresh folder needs from yours, because git does not have it


class NoTrial(ValueError):
    """The trial cannot be made this way."""


class Pause(RuntimeError):
    """The trial stops here and can go on later."""


@dataclass
class Change:
    """a commit of the past"""

    commit: str
    parent: str
    day: str
    message: str
    tests: list[str] = field(default_factory=list)  # everything that belongs to the tests, also their data
    source: list[str] = field(default_factory=list)
    other: list[str] = field(default_factory=list)
    lines: int = 0

    @property
    def subject(self) -> str:
        return self.message.strip().splitlines()[0] if self.message.strip() else ""


def git(folder: Path, *words: str, env: dict[str, str] | None = None) -> str:
    argv = ["git", "-c", "safe.directory=*", "-c", "core.quotePath=false", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "log.showSignature=false", *words]
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(argv, cwd=folder, env=clean | (env or {}), stdin=subprocess.DEVNULL, capture_output=True)
    if done.returncode:
        raise NoTrial(f"git {words[0]}: {done.stderr.decode(errors='replace').strip()[-300:]}")
    return done.stdout.decode(errors="surrogateescape")


# ------------------------------------------------------------------------------------------------------------------------------ choosing the changes
def changes(project: Path, since: str = "") -> list[Change]:
    """The commits that could be examined, the newest first. Whether they can, only the tests say."""
    out, seen = [], set()
    for part in git(project, "log", "--no-merges", "--no-renames", "--numstat", "-z", "--format=%x01%H%x02%P%x02%cs%x02%B%x02", *([f"--since={since}T00:00:00"] if since else [])).split("\x01")[1:]:
        commit, parent, day, message, files = (part.split("\x02", 4) + [""] * 4)[:5]
        c = Change(commit, parent, day, message.strip())
        for entry in files.split("\0"):
            added, _, rest = entry.strip("\n").partition("\t")
            deleted, _, name = rest.partition("\t")
            if not name:
                continue
            if TEST_FILE.search(name) or TEST_FOLDER.search(name):
                c.tests.append(name)
            elif GENERATED.search(name) or PROSE.search(name) or not SOURCE.search(name):
                c.other.append(name)
            else:
                c.source.append(name)
            if name not in c.tests and not GENERATED.search(name) and not PROSE.search(name) and added != "-":
                c.lines += int(added) + int(deleted)
        if parent and c.source and any(TEST_FILE.search(f) for f in c.tests) and LINES[0] <= c.lines <= LINES[1] and len(c.source) + len(c.other) <= MOST_FILES and not c.subject.lower().startswith("revert") and c.subject not in seen:
            seen.add(c.subject)
            out.append(c)
    return out


def spread(found: list[Change], many: int) -> list[Change]:
    """The order in which they are tried: the newest first, but from as many different times as changes are wanted. Without this ten changes would often be one week of work on the same thing."""
    found = found[: many * DEEP]
    size = max(1, -(-len(found) // max(1, many)))
    slices = [found[i:i + size] for i in range(0, len(found), size)]
    return [s[k] for k in range(size) for s in slices if k < len(s)]


# ----------------------------------------------------------------------------------------------------------------------- a folder without a future
def lay_out(project: Path, state: str, folder: Path, names: list[str] | None = None) -> None:
    """Puts the files of a state into a folder: all of them, or these. One that the state does not have is removed there.
    Not `git archive`: it leaves out what .gitattributes excludes from releases, and that is often the tests."""
    with tempfile.TemporaryDirectory(prefix="hx-index-") as at:
        env = {"GIT_INDEX_FILE": str(Path(at) / "index")}
        git(project, "read-tree", state, env=env)
        if names is None:
            git(project, "checkout-index", "-a", "-f", f"--prefix={folder}/", env=env)
            return
        there = set(git(project, "ls-files", "-z", "--", *[f":(literal){n}" for n in names], env=env).split("\0")) if names else set()
        for name in names:
            path = folder / name
            if not path.parent.resolve().is_relative_to(folder.resolve()):
                raise NoTrial(f"{name} would lie outside of the folder")
            if path.is_symlink() or path.is_file():
                path.unlink()
        for name in (n for n in names if n in there):
            git(project, "checkout-index", "-f", f"--prefix={folder}/", "--", name, env=env)


def fresh(project: Path, state: str, folder: Path, prepare: str = "") -> None:
    """The project as it was at a commit, in a new repository with one commit and nothing that came later."""
    folder.mkdir(parents=True, exist_ok=True)
    lay_out(project, state, folder)
    git(folder, "init", "-q", "--template=")
    git(folder, "symbolic-ref", "HEAD", "refs/heads/main")
    git(folder, "config", "gc.auto", "0")
    git(folder, "config", "maintenance.auto", "false")
    who = {f"GIT_{part}_{what}": value for part in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "HX"), ("EMAIL", "trial@localhost"))}
    git(folder, "add", "-A", "-f")
    git(folder, "commit", "-q", "--allow-empty", "-m", "The project as it is", env=who)
    (folder / ".git" / "info").mkdir(exist_ok=True)
    (folder / ".git" / "info" / "exclude").write_text("\n".join([*(f"{n}/" for n in INSTALLED), "__pycache__/", "*.pyc", ".pytest_cache/", ".hx/"]) + "\n", encoding="utf-8")
    if prepare:
        with around(folder):
            out, code = shell(folder, prepare, 1800)
        if code:
            raise NoTrial(f"`{prepare}` has failed in a fresh folder:\n{out[-1500:]}")
    else:
        bring_installed(project, folder)


def bring_installed(project: Path, folder: Path) -> None:
    """Copies what is installed in the project and unknown to git. A link would be quicker, but then an agent that installs something would change your own folder."""
    for name in git(project, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory").split("\0"):
        source, target = project / name.rstrip("/"), folder / name.rstrip("/")
        if source.name not in INSTALLED or not source.is_dir() or not target.parent.is_dir() or target.exists():
            continue
        quick = ["cp", "-cRp"] if sys.platform == "darwin" else ["cp", "-a", "--reflink=auto"]  # shares the blocks where the disk can
        if source.is_symlink() or subprocess.run([*quick, str(source), str(target)], capture_output=True).returncode:
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source, target, symlinks=True)
        if (target / "pyvenv.cfg").is_file():
            move_environment(target, str(project), str(folder))


def move_environment(at: Path, old: str, new: str) -> None:
    """A Python environment knows its own place, and with `pip install -e` also that of the project. Without this the tests would run the code of today."""
    for path in [at / "pyvenv.cfg", *at.glob("bin/*"), *at.glob("lib/python*/site-packages/*.pth"), *at.glob("lib/python*/site-packages/__editable__*.py"), *at.glob("lib/python*/site-packages/*.egg-link"), *at.glob("lib/python*/site-packages/*.dist-info/direct_url.json")]:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
            continue
        data = path.read_bytes()
        moved = re.sub(re.escape(old.encode()) + rb"(?![\w.-])", lambda _: new.encode(), data)
        if moved != data:
            path.write_bytes(moved)
    for cache in at.glob("lib/python*/site-packages/__pycache__/__editable__*"):
        cache.unlink()


@contextlib.contextmanager
def around(folder: Path) -> Iterator[None]:
    """The environment in which tests and agents run in a fresh folder: with what is installed there, and with its code before that of any other place."""
    old = dict(os.environ)
    new = {"CI": "1", "PYTHONDONTWRITEBYTECODE": "1"}  # a cache of byte code can be older than the file, if both were written in the same second
    venv = next((folder / n for n in (".venv", "venv") if (folder / n / "bin").is_dir()), None)
    first = [str(p) for p in ((venv / "bin") if venv else None, folder / "node_modules" / ".bin") if p and p.is_dir()]
    new["PATH"] = os.pathsep.join([*first, old.get("PATH", "")])
    if venv:
        new["VIRTUAL_ENV"] = str(venv)
    if any((folder / n).exists() for n in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "pytest.ini", "tox.ini")):
        new["PYTHONPATH"] = os.pathsep.join([*([str(folder / "src")] if (folder / "src").is_dir() else []), str(folder), *([old["PYTHONPATH"]] if old.get("PYTHONPATH") else [])])
    os.environ.update(new)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(old)


# --------------------------------------------------------------------------------------------------------------------------------------- the tests
def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def script(folder: Path, name: str) -> str:
    """a script of package.json"""
    try:
        return str((json.loads(read(folder / "package.json")).get("scripts") or {}).get(name) or "")
    except (ValueError, AttributeError):
        return ""


def guessed(folder: Path) -> str:
    """the command that runs the tests, or nothing if that is not plain"""
    test = script(folder, "test")
    if test and "no test specified" not in test:
        return next((f"{tool} test" for lock, tool in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn")) if (folder / lock).is_file()), "npm test")
    if (folder / "go.mod").is_file():
        return "go test ./..."
    if (folder / "Cargo.toml").is_file():
        return "cargo test"
    if (folder / "pytest.ini").is_file() or any("pytest" in read(folder / n) for n in ("pyproject.toml", "setup.cfg", "tox.ini", "setup.py", "requirements-dev.txt", "dev-requirements.txt")):
        return "python -m pytest -q" if (folder / ".venv").is_dir() or (folder / "venv").is_dir() or shutil.which("python") else "python3 -m pytest -q"
    if re.search(r"^test\s*:", read(folder / "Makefile"), re.M):
        return "make test"
    return ""


def only(command: str, folder: Path, names: list[str]) -> str:
    """The command for these test files alone, where the tool can do that. Otherwise the command as it is, and all tests run.
    names: the test files of the change. {files} in the command stands for them."""
    files = [n for n in names if TEST_FILE.search(n) and (folder / n).is_file()]
    words = " ".join(shlex.quote(f) for f in files)
    if "{files}" in command:
        return command.replace("{files}", words)
    if not files or re.search(r"[;&|<>\n]", command):
        return command
    kind, between = command, " "
    if m := re.fullmatch(r"(npm|pnpm|yarn)\s+(?:run\s+)?([\w:.-]+)", command.strip()):
        kind, between = script(folder, m[2]), " -- " if m[1] == "npm" else " "
        if re.search(r"[;&|<>]", kind):
            return command
    if re.search(r"(^|[\s/])vitest(\s|$)", kind):
        return command + between + ("" if re.search(r"\s(run|--run)(\s|$)", kind) else "--run ") + words
    if re.search(r"(^|[\s/])jest(\s|$)", kind):
        return f"{command}{between}--runTestsByPath {words}"
    if re.search(r"(^|[\s/])(pytest|py\.test)(\s|$)", kind) and all(f.endswith(".py") for f in files):
        return f"{command} {words}"
    if re.search(r"(^|\s)go\s+test\s", f"{kind} ") and all(f.endswith(".go") for f in files):
        folders = " ".join(shlex.quote(f"./{p}") for p in sorted({str(PurePosixPath(f).parent) for f in files}))
        return command.replace("./...", folders) if "./..." in command else f"{command} {folders}"
    if re.search(r"(^|\s)cargo\s+test(\s|$)", kind) and all(re.fullmatch(r"tests/[^/]+(/main)?\.rs", f) for f in files):
        return command + "".join(f" --test {shlex.quote(PurePosixPath(f.removesuffix('/main.rs')).stem)}" for f in files)
    return command


def passes(folder: Path, command: str, names: list[str], seconds: int, times: int = 2) -> tuple[bool, str]:
    """Do the tests pass: (yes or no, what they printed). What fails runs once more, because tests also fail when the machine is busy."""
    out = ""
    for _ in range(times):
        with around(folder):
            line = only(command, folder, names)
            out, code = shell(folder, line, seconds)
        out = f"$ {line}\n{out}\n[exit {code}{', stopped after ' + str(seconds) + ' seconds' if code == 124 else ''}]\n"
        if code == 0:
            return True, out
    return False, out


def fits(project: Path, c: Change, command: str, seconds: int, prepare: str = "") -> tuple[str, str]:
    """Can the tests of the project judge this change: (why not, or nothing if they can; what the tests printed)"""
    with tempfile.TemporaryDirectory(prefix="hx-trial-", ignore_cleanup_errors=True) as at:
        folder = Path(at).resolve() / "project"
        try:
            fresh(project, c.parent.split()[0], folder, prepare)
            lay_out(project, c.commit, folder, c.tests)
            first, out = passes(folder, command, c.tests, seconds, 1)
            if first:
                return "its tests pass without the change", out
            again, out = passes(folder, command, c.tests, seconds, 1)
            if again:
                return "its tests come out differently each time", out
            lay_out(project, c.commit, folder, [*c.tests, *c.source, *c.other])
            good, out = passes(folder, command, c.tests, seconds)
            return "" if good else "its tests fail with the change as well", out
        except NoTrial as exc:
            return " ".join(str(exc).split())[:300], str(exc)


# ------------------------------------------------------------------------------------------------------------------------------------- the way out
def names_of(project: Path) -> tuple[list[str], list[str]]:
    """what the project is called: (owner/name of its repositories, its packages)"""
    repositories, packages = set(), set()
    with contextlib.suppress(NoTrial):
        for line in git(project, "config", "--get-regexp", r"^remote\..*\.url$").splitlines():
            if m := re.search(r"(?:@|//(?:[^/@]*@)?)([\w.-]+)(?::\d+)?[:/](?:\d+/)?([\w./~-]+?)(?:\.git)?/?$", line.partition(" ")[2]):
                repositories.add(f"{m[1]}/{m[2]}")
    with contextlib.suppress(ValueError, AttributeError):
        packages.add(str(json.loads(read(project / "package.json")).get("name") or ""))
    for file, pattern in (("pyproject.toml", r"(?ms)^\[(?:project|tool\.poetry)\]\s*$(?:(?!^\[).)*?^name\s*=\s*[\"']([^\"']+)"), ("setup.cfg", r"(?m)^name\s*=\s*(\S+)"), ("setup.py", r"\bname\s*=\s*[\"']([^\"']+)"), ("Cargo.toml", r"(?ms)^\[package\]\s*$(?:(?!^\[).)*?^name\s*=\s*\"([^\"]+)"), ("go.mod", r"(?m)^module\s+(\S+)")):
        if m := re.search(pattern, read(project / file)):
            packages.add(m[1])
    return sorted(repositories), sorted(packages - {""})


def public(repositories: list[str]) -> str:
    """The first of these repositories that anybody can read. Only its own host is asked, without a sign-in."""
    for name in repositories:
        host = name.partition("/")[0]
        if "." not in host:
            continue
        try:
            with urllib.request.urlopen(urllib.request.Request(f"https://{name}", method="HEAD", headers={"User-Agent": "hx"}), timeout=8) as r:
                if r.status == 200 and "login" not in r.url and "sign_in" not in r.url:
                    return name
        except (OSError, ValueError, urllib.error.URLError):
            continue
    return ""


FETCH = re.compile(r"\b(pip3?|uv|pipx|poetry|pdm|conda|npm|npx|pnpm|yarn|bun|cargo|go|gem|composer)\b[^;&|\n]*?\b(install|download|add|view|info|show|pack|get|i|create|index|dlx|x)\b|https?://|\bgit\s+(clone|fetch|pull|ls-remote|remote\s+add)\b|^web(fetch|search)\b")


def went_out(command: str, project: Path, repositories: list[str], packages: list[str]) -> bool:
    """Did this command reach for the project itself: its repository, its published package, or your own folder with everything that came later?"""
    if re.search(re.escape(str(project)) + r"(?![\w.-])", command):
        return True
    if not FETCH.search(command):
        return False
    low = command.lower()
    if any(re.search(rf"(?<![\w-]){re.escape('/'.join(r.lower().split('/')[1:]))}(?![\w-])", low) for r in repositories):
        return True
    local = re.sub(r"(?:^|(?<=\s))(?:-e|--editable)\s+\S+|(?:^|(?<=\s))\.{0,2}/\S*", " ", low)  # installing the folder itself is no way out
    return any(re.search(rf"(?<![\w./@-]){re.escape(p.lower())}(?![\w/-])", local) or f"/{p.lower()}/" in low and "://" in low for p in packages)
