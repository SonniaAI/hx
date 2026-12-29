"""The files of a folder at a certain moment, kept in a git folder of HX's own. Your repository, its index and its history are not touched.

What git ignores is not seen here: a build folder, for example, or a file .env that stands in .gitignore.
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
import re
import shutil
import subprocess


# what programs leave behind by themselves; it is no change that anybody has made
LEFTOVERS = ("/.hx/", "__pycache__/", "*.pyc", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/", "node_modules/", ".venv/", "venv/", ".tox/", ".gradle/", "target/debug/", "target/release/", ".DS_Store", "*.swp")


class NoMark(RuntimeError):
    """The state of the folder could not be kept."""


class Marks:
    def __init__(self, folder: Path, home: Path) -> None:
        """home: where the copies lie"""
        self.folder, self.home, self.git = Path(folder), Path(home), Path(home) / "files.git"

    def _run(self, *arguments: str, seconds: int = 300, inside: str = "", fine: tuple[int, ...] = (0,), index: Path | None = None, given: bytes = b"") -> bytes:
        """inside: a repository in the folder, which gets an index of its own. fine: the exit codes that are no trouble. index: another index than the usual one"""
        argv = ["git", "-c", "safe.directory=*", "-c", "core.autocrlf=false", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false", f"--git-dir={self.git}", f"--work-tree={self.folder / inside}", *arguments]
        index = index or (self.git / "index-inside" if inside else None)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | ({"GIT_INDEX_FILE": str(index)} if index else {})
        try:
            done = subprocess.run(argv, cwd=self.folder / inside, env=env, input=given, capture_output=True, timeout=seconds)
        except FileNotFoundError:
            raise NoMark("HX needs git to keep the files as they were.") from None
        except subprocess.TimeoutExpired:
            raise NoMark(f"git needed more than {seconds} seconds to look at this folder.") from None
        self.complaint = done.stderr.decode(errors="replace")
        if done.returncode not in fine:
            raise NoMark(f"git: {done.stderr.decode(errors='replace').strip()[-300:]}")
        return done.stdout

    def take(self) -> str:
        """keeps the files as they are now and returns a name for this state"""
        if not self.git.is_dir():
            self.git.parent.mkdir(parents=True, exist_ok=True)
            self._run("init", "-q", "--template=")
            (self.git / "info").mkdir(exist_ok=True)
            (self.git / "info" / "attributes").write_text("* -text -ident -filter -working-tree-encoding\n", encoding="utf-8")  # every byte stays as it is
            (self.git / "info" / "exclude").write_text("\n".join(LEFTOVERS) + "\n", encoding="utf-8")
        name = self._tree()
        if not re.fullmatch(r"[0-9a-f]{40,64}", name):
            raise NoMark("git gave no name for this state.")
        return name

    def _tree(self, inside: str = "", depth: int = 0) -> str:
        """Git keeps only the commit of a repository that lies in the folder, and stops at one without a commit. So the files of such a repository are read by themselves and put into the tree."""
        if inside:
            (self.git / "index-inside").unlink(missing_ok=True)
        others: list[str] = []
        while True:
            self._run("add", "-A", "--ignore-errors", "--", ".", *(f":(exclude,literal){x}" for x in others), inside=inside, fine=(0, 1, 128))
            more = [x for x in re.findall(r"'(.+?)/?' does not have a commit checked out", self.complaint) if x not in others]
            if not more:
                break
            others += more
        if "fatal:" in self.complaint:  # a file that nobody can read is only an error
            raise NoMark(f"git: {self.complaint.strip()[-300:]}")
        rows = self._run("ls-files", "-s", "-z", inside=inside).decode(errors="surrogateescape").split("\0")
        others += [x for x in (r.split("\t", 1)[1] for r in rows if r.startswith("160000 ")) if x not in others]
        name = self._run("write-tree", inside=inside).decode().strip()
        for other in others if depth < 5 else []:
            if not (self.folder / inside / other / ".git").exists():  # a submodule that is not there
                continue
            files = self._tree(os.path.join(inside, other), depth + 1)
            index = self.git / "index-inside"
            index.unlink(missing_ok=True)
            self._run("read-tree", name, inside=inside or ".")
            self._run("rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", "--", f":(literal){other}", inside=inside or ".")
            self._run("read-tree", f"--prefix={other}/", files, inside=inside or ".")
            name = self._run("write-tree", inside=inside or ".").decode().strip()
        return name

    def changed(self, before: str, after: str) -> list[tuple[str, str]]:
        """[("A" new, "D" deleted or "M" changed, path)]"""
        out = self._run("diff", "--name-status", "--no-renames", "-z", before, after).decode(errors="surrogateescape").split("\0")
        return list(zip(out[::2], out[1::2]))

    def diff(self, before: str, after: str, *options: str, paths: list[str] | None = None) -> str:
        return self._run("diff", *options, before, after, "--", *(paths or ["."])).decode(errors="replace")

    def moved(self, state: str, before: str, after: str, names: list[str] | None = None) -> str:
        """The state with what has changed between two others, in these files or in all. A file in which that does not fit stays as it was in the state."""
        index = self.home / "moved.index"
        try:
            self._run("read-tree", state, index=index)
            for name in (n for _, n in self.changed(before, after) if names is None or n in names):
                patch = self._run("diff", "--binary", "--full-index", "--no-renames", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", before, after, "--", f":(literal){name}")
                try:
                    self._run("apply", "--cached", "--whitespace=nowarn", "-", index=index, given=patch)
                except NoMark:
                    continue
            return self._run("write-tree", index=index).decode().strip()
        finally:
            index.unlink(missing_ok=True)

    def since(self, state: str, names: list[str]) -> list[str]:
        """which of these files are not as they were then"""
        if not names:
            return []
        now = self.take()
        return [n for _, n in self.changed(state, now) if n in set(names)]

    def put_back(self, state: str, changes: list[tuple[str, str]], keep: Path | None = None) -> list[str]:
        """Brings files back to a state. keep: a folder for what they were until now."""
        for _, name in changes:
            path = self.folder / name
            if keep and path.is_file() and not path.is_symlink():
                with contextlib.suppress(FileExistsError, NotADirectoryError):  # a file and a folder of one name, one after the other
                    (keep / name).parent.mkdir(parents=True, exist_ok=True)
                    n, to = 1, keep / name
                    while to.exists():  # an earlier copy may hold what you have written
                        n, to = n + 1, keep / f"{name}.{n + 1}"
                    shutil.copy2(path, to)
        for sort, name in sorted(changes, key=lambda c: c[0] != "A"):  # what is new goes first, it can stand where an old file has to be
            if sort == "A":
                with contextlib.suppress(FileNotFoundError, NotADirectoryError):
                    (self.folder / name).unlink()
            else:
                self._run("--literal-pathspecs", "checkout", "-q", state, "--", name)
        return [name for _, name in changes]

    def drop(self) -> None:
        shutil.rmtree(self.git, ignore_errors=True)
