"""What the tests share: a private home, a small project, and a model that says what the test wants."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from hx.models import Engine, Job, Spec, Trouble

GIT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}


def git(folder: Path, *words: str) -> str:
    return subprocess.run(["git", *words], cwd=folder, env=os.environ | GIT, capture_output=True, text=True, check=True).stdout


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="hx-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.old)))
        os.environ.update(HX_HOME=str(self.root / "hx"), HOME=str(self.root / "home"), FREEHAND_HOME=str(self.root / "freehand"))
        for name in ("HX_KEY", "HX_URL", "HX_REQUEST", "HX_ASKS", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
            os.environ.pop(name, None)
        (self.root / "home").mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        git(self.project, "init", "-q")
        git(self.project, "config", "maintenance.auto", "false")  # git tidies up in the background otherwise, while a test deletes the folder
        git(self.project, "config", "gc.auto", "0")
        (self.project / "a.py").write_text("x = 1\n")
        (self.project / "migrations").mkdir()
        (self.project / "migrations" / "1.sql").write_text("create table a;\n")
        git(self.project, "add", "-A")
        git(self.project, "commit", "-qm", "start")


class Fake(Engine):
    """answers: what `ask` returns, one after the other. acts: what happens in a work, one function (job) -> reply for every step"""

    title = "a test"

    def __init__(self, folder: Path, answers=(), acts=(), name: str = "small") -> None:
        super().__init__(Spec("freehand", name), folder)
        self.answers, self.acts, self.asked, self.jobs, self.said, self.harder_calls = list(answers), acts if callable(acts) else list(acts), [], [], [], 0
        self.efforts: list = []

    def harder(self) -> None:
        self.harder_calls += 1

    def ask(self, system, question, effort=None, seconds=1500):
        self.asked.append((system, question))
        self.efforts.append(effort)
        got = self.answers.pop(0) if self.answers else None
        if got is None:
            self.trouble = "fatal: no answer in this test"
        return got, {"in": 100, "cached": 50, "out": 10, "dollars": 0.01}

    def _begin(self, job: Job):
        self.jobs.append(job)
        act = self.acts.pop(0) if isinstance(self.acts, list) else self.acts
        turns = act(job) if callable(act) else act
        turns = iter([turns] if isinstance(turns, str) else turns)

        def say(text: str):
            self.said.append(text)
            try:
                got = next(turns)
            except StopIteration:
                raise Trouble("the test has no more replies", final=True) from None
            return got, {"in": 1000, "cached": 0, "out": 100, "dollars": 0.02}

        return say


def bash(job: Job, command: str) -> str:
    """a command of the model, past the guard as FreeHand would do it"""
    job.watch(job.step, command)
    why, note = job.guard.before(command) if job.guard else ("", "")
    if why:
        return why
    yours = job.pause(True)
    done = subprocess.run(["bash", "-c", command], cwd=job.guard.folder if job.guard else None, capture_output=True, text=True)
    told = job.guard.after(command, done.returncode) if job.guard else ""
    job.pause(False)
    job.ran("bash", command, done.returncode == 0, 0.1)
    return "\n".join(x for x in (done.stdout + done.stderr, note, yours, told) if x)
