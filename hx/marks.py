"""The files of a folder at a certain moment, kept in a git folder of HX's own. Your repository, its index and its history are not touched.

What git ignores is not seen here: a build folder, for example, or a file .env that stands in .gitignore.
"""
from __future__ import annotations

import filecmp
import os
from pathlib import Path
import re
import shutil
import subprocess


# what programs leave behind by themselves; it is no change that anybody has made
LEFTOVERS = ("/.hx/", "__pycache__/", "*.pyc", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/", "node_modules/", ".venv/", "venv/", ".tox/", ".gradle/", "target/debug/", "target/release/", ".DS_Store", "*.swp")


# what `git add` says about files that this user cannot read, and about a repository inside without a commit. It keeps all others
UNREADABLE = re.compile(r"Permission denied|^error: unable to index file |does not have a commit checked out$|^warning: |^hint:|^$")


class NoMark(RuntimeError):
    """The state of the folder could not be kept."""


def link_above(folder: Path, name: str) -> Path | None:
    """Never follow a replacement directory link while copying or reverting a child."""
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts:
        raise NoMark("Cannot restore a path outside the project.")
    parent = folder
    for part in rel.parts[:-1]:
        parent /= part
        if parent.is_symlink():
            return parent
    return None


class Marks:
    def __init__(self, folder: Path, home: Path) -> None:
        """home: where the copies lie"""
        self.folder, self.home, self.git = Path(folder), Path(home), Path(home) / "files.git"
        self.links: set[str] = set()  # project paths, never their targets
        self.unborn: list[bytes] = []  # repositories inside without a commit, at the last `git add`

    def _run(self, *arguments: str, seconds: int = 300, index: Path | None = None, given: bytes = b"") -> bytes:
        """index: another index than the usual one"""
        argv = ["git", "-c", "safe.directory=*", "-c", "core.autocrlf=false", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false", "-c", "advice.addEmbeddedRepo=false", f"--git-dir={self.git}", f"--work-tree={self.folder}", *arguments]
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {"LC_ALL": "C"} | ({"GIT_INDEX_FILE": str(index)} if index else {})
        try:
            done = subprocess.run(argv, cwd=self.folder, env=env, input=given, capture_output=True, timeout=seconds)
        except FileNotFoundError:
            raise NoMark("HX needs git to keep the files as they were.") from None
        except subprocess.TimeoutExpired:
            raise NoMark(f"git needed more than {seconds} seconds to look at this folder.") from None
        said = done.stderr.decode(errors="replace").strip()
        if arguments[0] == "add":
            self.unborn = re.findall(rb"^error: '(.+)/' does not have a commit checked out$", done.stderr, re.M)
        if arguments[0] == "grep" and done.returncode == 1 and not said:  # it stands nowhere
            return b""
        if done.returncode and not (arguments[0] == "add" and done.returncode == 1 and all(UNREADABLE.search(line) for line in said.splitlines())):
            raise NoMark(f"git: {said[-300:]}")
        return done.stdout

    def take(self) -> str:
        """keeps the files as they are now and returns a name for this state"""
        first = not self.git.is_dir()
        if first:
            self.git.parent.mkdir(parents=True, exist_ok=True)
            self._run("init", "-q", "--template=")
            (self.git / "info").mkdir(exist_ok=True)
            (self.git / "info" / "attributes").write_text("* -text -ident -filter -working-tree-encoding\n", encoding="utf-8")  # every byte stays as it is, whatever .gitattributes says
            (self.git / "info" / "exclude").write_text("\n".join(LEFTOVERS) + "\n", encoding="utf-8")
        self._run("add", "-A", "--ignore-errors", ".")
        self._look_inside()
        if not first:
            self._leave_out()
        name = self._run("write-tree").decode().strip()
        if not re.fullmatch(r"[0-9a-f]{40,64}", name):
            raise NoMark("git gave no name for this state.")
        if first:
            (self.git / "info" / "first").write_text(name, encoding="utf-8")
            # Keep the original omissions, not their enclosing folders: tomorrow's
            # source file can be the first non-ignored file in an old folder.
            rows = self._run("status", "--porcelain=v1", "-z", "--no-renames", "--ignored=matching", "--untracked-files=all")
            unseen = [r[3:] for r in rows.split(b"\0") if r.startswith((b"!! ", b"?? "))]  # ignored or unreadable
            (self.git / "info" / "unseen").write_bytes(b"\0".join(unseen))
        return name

    def _look_inside(self) -> None:
        """Of a submodule, or another repository inside the folder, git keeps only the name of its commit. With an entry below it in the index, git reads its files like all others."""
        before: list[bytes] = []
        while True:
            entries = self._run("ls-files", "-s", "-z").split(b"\0")
            self.links = {os.fsdecode(e.split(b"\t", 1)[1]) for e in entries if e.startswith(b"120000 ")}
            links = [e.split(b"\t", 1)[1] for e in entries if e.startswith(b"160000 ")]
            inside = sorted({*links, *self.unborn})
            if not inside:
                return
            self._run("update-index", "-z", "--index-info", given=b"".join(b"0 " + b"0" * 40 + b"\t" + n + b"\0" for n in links))
            if inside == before:  # it has no files
                return
            before, empty = inside, self._run("hash-object", "-w", "--stdin").strip()
            self._run("update-index", "-z", "--index-info", given=b"".join(b"100644 " + empty + b"\t" + n + b"/.hx\0" for n in inside))
            self._run("add", "-A", "--ignore-errors", ".")

    def _leave_out(self) -> None:
        """What was there at the start and could not be kept, for example an ignored file, is not new when the rules of git change: an undo would delete it."""
        try:
            first, unseen = (self.git / "info" / "first").read_text(encoding="utf-8"), set((self.git / "info" / "unseen").read_bytes().split(b"\0")) - {b""}
        except OSError:  # kept by an earlier version
            return
        new = self._run("diff", "--cached", "--name-only", "--no-renames", "--diff-filter=A", "-z", first).split(b"\0")[:-1] if unseen else []
        known = [n for n in new if n in unseen or any(n[:i + 1] in unseen for i, c in enumerate(n) if c == 47)]
        if known:
            self._run("update-index", "-z", "--force-remove", "--stdin", given=b"\0".join(known) + b"\0")

    def changed(self, before: str, after: str) -> list[tuple[str, str]]:
        """[("A" new, "D" deleted or "M" changed, path)]"""
        out = self._run("diff", "--name-status", "--no-renames", "-z", before, after).decode(errors="surrogateescape").split("\0")
        return list(zip(out[::2], out[1::2]))

    def diff(self, before: str, after: str, *options: str, paths: list[str] | None = None) -> str:
        return self._run("diff", *options, before, after, "--", *(paths or ["."])).decode(errors="replace")

    def find(self, state: str, text: str, word: bool = False, most: int = 400) -> list[tuple[str, int, str]]:
        """[(file, line number, line)] in which a text stands in a state. word: only as a whole word"""
        found = self._run("grep", "-I", "-n", "-z", "-F", *["-w"] * word, "-e", text, state).decode(errors="replace").splitlines()
        rows = (line[len(state) + 1 :].split("\0", 2) for line in found[:most])
        return [(r[0], int(r[1]), r[2]) for r in rows if len(r) == 3 and r[1].isdigit()]

    def moved(self, state: str, before: str, after: str, names: list[str] | None = None, *, prefer_new: bool = False) -> str:
        """Apply changes to a private snapshot. For edits saved while HX was closed,
        a conflict keeps the newer file in full instead of attributing it to HX."""
        index = self.home / "moved.index"
        try:
            self._run("read-tree", state, index=index)
            for name in (n for _, n in self.changed(before, after) if names is None or n in names):
                patch = self._run("diff", "--binary", "--full-index", "--no-renames", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", before, after, "--", f":(literal){name}")
                try:
                    self._run("apply", "--cached", "--whitespace=nowarn", "-", index=index, given=patch)
                except NoMark:
                    if prefer_new:
                        # The model's earlier change and the person's replacement overlap. For undo
                        # the newer file is the baseline, including the case where it was deleted.
                        entry = self._run("ls-tree", "-z", after, "--", f":(literal){name}")
                        if entry.startswith(b"040000 "):
                            entry = b""  # directories are represented by their individual files
                        remove = b"0 " + b"0" * len(state) + b"\t" + os.fsencode(name) + b"\0"
                        self._run("update-index", "-z", "--index-info", index=index, given=entry or remove)
            return self._run("write-tree", index=index).decode().strip()
        finally:
            index.unlink(missing_ok=True)

    def since(self, state: str, names: list[str]) -> list[str]:
        """which of these files are not as they were then"""
        if not names:
            return []
        now = self.take()
        return [n for _, n in self.changed(state, now) if n in set(names)]

    def _copy(self, name: str, keep: Path) -> None:
        """An earlier copy may hold what you have written, and be the only one of it: it is never replaced."""
        if keep.is_symlink() or link_above(keep, name):
            raise NoMark(f"Cannot back up {name} through a symbolic link.")
        path, to, n = self.folder / name, keep / name, 1
        try:
            to.parent.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, NotADirectoryError):  # a file and a folder of one name, one after the other
            return self._copy(name, keep / ".more")
        while to.is_symlink() or to.exists():
            if not to.is_symlink() and to.is_file() and filecmp.cmp(path, to, shallow=False):
                return
            n += 1
            to = keep / f"{name}.{n}"
        shutil.copy2(path, to)

    def put_back(self, state: str, changes: list[tuple[str, str]], keep: Path | None = None) -> list[str]:
        """Brings files back to a state. keep: a folder for what they were until now."""
        added = {str(self.folder / name) for sort, name in changes if sort == "A"}
        for sort, name in changes:  # git would delete such a folder with all that is in it
            path = self.folder / name
            if parent := link_above(self.folder, name):
                if sort != "A" and str(parent) in added:
                    continue  # the added link itself will be removed before restoring any children
                raise NoMark(f"Cannot restore {name}: {parent.relative_to(self.folder)} is a symbolic link now. Nothing was put back.")
            if sort != "A" and not path.is_symlink() and path.is_dir() and not (path / ".git").exists():
                if other := next((f for at, _, files in os.walk(path) for f in (os.path.join(at, x) for x in files) if f not in added), ""):
                    raise NoMark(f"{name} is a folder now and contains {other}. Nothing was put back. Move that file first.")
        for sort, name in sorted(changes, key=lambda c: c[0] != "A"):  # what is new goes first, it can stand where an old file has to be
            path = self.folder / name
            if link_above(self.folder, name):
                raise NoMark(f"Stopped restoring {name}: its folder became a symbolic link.")
            mode = 0
            if not path.is_symlink() and path.is_file():
                mode = path.stat().st_mode
                if keep:
                    self._copy(name, keep)
            if sort == "A":
                if path.is_symlink() or path.is_file():
                    path.unlink()
                continue
            self._run("--literal-pathspecs", "checkout", "-q", state, "--", name)
            if mode and not path.is_symlink() and path.is_file():  # git knows only whether a file can be executed
                path.chmod(mode & 0o666 | ((mode & 0o444) >> 2 if path.stat().st_mode & 0o100 else 0))
        return [name for _, name in changes]

    def drop(self) -> None:
        shutil.rmtree(self.git, ignore_errors=True)
