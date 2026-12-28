import json
import os
from pathlib import Path
import re
import subprocess
import unittest
from unittest import mock

from base import Case, Fake, git
from hx import cli, history, models, place, proof, trial
from hx.models import Spec, Trouble
from hx.setup import Setup, spec_of
import test_cli
from test_agent import CHANGE

TEST = "python3 -m unittest {files}"


def test_of(name: str, wanted: str) -> str:
    return f"import sys, unittest\nsys.path.insert(0, '.')\nimport calc\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual({wanted})\n"


class Past(Case):
    """a project with a dozen commits, four of which can be examined"""

    def setUp(self) -> None:
        super().setUp()
        self.day = 0
        self.commit("The calculator", {"calc.py": "def one():\n    return 1\n", "tests/test_one.py": test_of("one", "calc.one(), 1")})
        self.double = self.function("double", 2)
        self.commit("Say what it does", {"README.md": "It counts.\n" * 9})
        self.commit("Faster, without a test", {"calc.py": self.now() + "\n\n# fast\n# fast\n# fast\n# fast\n# fast\n"})
        self.commit("More tests", {"tests/test_more.py": test_of("more", "calc.one(), 1")})
        self.commit("Tidy up", {"calc.py": self.now().replace("# fast", "# quick"), "tests/test_tidy.py": test_of("tidy", "calc.one(), 1")})
        self.commit("Half done", {"calc.py": self.now() + "\n\ndef half(x):\n    a = x\n    b = 2\n    return a * b\n", "tests/test_half.py": test_of("half", "calc.half(4), 2")})
        self.triple = self.function("triple", 3)
        self.commit("A table", {"table.py": "x = 1\n" * 500, "tests/test_table.py": test_of("table", "1, 2")})
        self.commit('Revert "A table"', {"table.py": "x = 2\n" * 10, "tests/test_table.py": test_of("table", "1, 1")})
        self.quad = self.function("quad", 4, {"uv.lock": "x\n" * 900})
        git(self.project, "checkout", "-qb", "side", "HEAD~1")
        self.commit("On the side", {"side.txt": "x\n"})
        git(self.project, "checkout", "-q", "-")
        git(self.project, "merge", "-q", "--no-edit", "side")
        self.five = self.function("five", 5)

    def now(self) -> str:
        return (self.project / "calc.py").read_text()

    def commit(self, message: str, files: dict) -> str:
        for name, content in files.items():
            (self.project / name).parent.mkdir(exist_ok=True)
            (self.project / name).write_text(content)
        self.day += 1
        os.environ["GIT_COMMITTER_DATE"] = os.environ["GIT_AUTHOR_DATE"] = f"2026-03-{self.day:02}T12:00:00+0000"
        git(self.project, "add", "-A")
        git(self.project, "commit", "-qm", message)
        return git(self.project, "rev-parse", "HEAD").strip()

    def function(self, name: str, times: int, more: dict | None = None) -> str:
        return self.commit(f"Add {name} (#{times})", {"calc.py": self.now() + solution(name, times), f"tests/test_{name}.py": test_of(name, f"calc.{name}(2), {2 * times}")} | (more or {}))


def solution(name: str, times: int) -> str:
    return f"\n\ndef {name}(x):\n    # counts\n    y = {times}\n    return x * y\n"


class Choosing(Past):
    def test_which_commits_come_into_question(self):
        self.assertEqual([c.subject for c in history.changes(self.project)], ["Add five (#5)", "Add quad (#4)", "Add triple (#3)", "Half done", "Tidy up", "Add double (#2)"])
        quad = history.changes(self.project)[1]
        self.assertEqual((quad.source, quad.tests, quad.other, quad.lines), (["calc.py"], ["tests/test_quad.py"], ["uv.lock"], 6))
        self.assertEqual([c.subject for c in history.changes(self.project, "2026-03-11")], ["Add five (#5)", "Add quad (#4)"])

    def test_the_tests_say_whether_they_can_judge_it(self):
        why = {c.subject: history.fits(self.project, c, TEST, 60)[0] for c in history.changes(self.project)}
        self.assertEqual(why, {"Add five (#5)": "", "Add quad (#4)": "", "Add triple (#3)": "", "Add double (#2)": "", "Half done": "its tests fail with the change too", "Tidy up": "its tests pass without the change"})

    def test_a_test_that_comes_out_differently_each_time_judges_nothing(self):
        c = history.changes(self.project)[0]
        with mock.patch.object(history, "shell", side_effect=[("no", 1), ("yes", 0)]):
            self.assertIn("flaky", history.fits(self.project, c, TEST, 60)[0])
        with mock.patch.object(history, "shell", side_effect=[("no", 1), ("no", 1), ("busy", 1), ("yes", 0)]):
            self.assertEqual(history.fits(self.project, c, TEST, 60)[0], "")

    def test_they_are_spread_over_the_time(self):
        self.assertEqual(history.spread(list(range(12)), 3), [0, 4, 8, 1, 5, 9, 2, 6, 10, 3, 7, 11])
        self.assertEqual(history.spread([], 3), [])
        self.assertEqual(sorted(history.spread(list(range(7)), 3)), list(range(7)))
        self.assertEqual(max(history.spread(list(range(1000)), 3)), 3 * history.DEEP - 1)

    def test_what_is_a_test(self):
        for name in ("tests/test_a.py", "pkg/a_test.go", "src/a.test.ts", "src/__tests__/a.jsx", "src/test/java/ATest.java", "tests/cli.rs", "spec/a_spec.rb"):
            self.assertTrue(history.TEST_FILE.search(name), name)
        for name in ("src/latest.py", "contest.py", "attest.go", "tests/data.json", "src/protest.ts"):
            self.assertFalse(history.TEST_FILE.search(name), name)


class Fresh(Past):
    def test_there_is_no_future_in_it(self):
        folder = self.root / "fresh"
        history.fresh(self.project, self.triple + "^", folder)
        self.assertEqual(git(folder, "log", "--all", "--format=%s"), "The project as it is\n")
        self.assertNotIn("def triple", (folder / "calc.py").read_text())
        self.assertIn("def double", (folder / "calc.py").read_text())
        ours = set(git(folder, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split())
        before = set(git(self.project, "rev-list", "--objects", "--no-object-names", self.triple + "^").split())
        after = set(git(self.project, "rev-list", "--objects", "--no-object-names", "--all", "--not", self.triple + "^").split())
        self.assertGreater(len(after), 10)
        self.assertEqual(ours & after, set())
        self.assertEqual(len(ours - before), 1, "only the one commit is new")
        self.assertFalse((folder / ".git/objects/info/alternates").exists())
        self.assertEqual(git(folder, "remote"), "")
        for p in (folder / ".git").rglob("*"):
            self.assertNotIn(str(self.project).encode(), p.read_bytes() if p.is_file() else b"", str(p))

    def test_the_project_itself_stays_as_it_is(self):
        (self.project / "calc.py").write_text("not saved in git\n")
        before = git(self.project, "status", "--porcelain")
        history.fits(self.project, history.changes(self.project)[0], TEST, 60)
        self.assertEqual(git(self.project, "status", "--porcelain"), before)
        self.assertEqual(self.now(), "not saved in git\n")
        self.assertEqual(git(self.project, "worktree", "list").count("\n"), 1)

    def test_files_that_releases_leave_out_are_there(self):
        state = self.commit("Releases without tests", {".gitattributes": "tests export-ignore\n"})
        history.fresh(self.project, state, self.root / "fresh")
        self.assertTrue((self.root / "fresh/tests/test_one.py").is_file())

    def test_a_test_that_the_change_deletes(self):
        git(self.project, "rm", "-q", "tests/test_one.py")
        state = self.commit("Without one", {"calc.py": self.now() + "# x\n"})
        folder = self.root / "fresh"
        history.fresh(self.project, state + "^", folder)
        history.lay_out(self.project, state, folder, ["tests/test_one.py", "tests/test_five.py"])
        self.assertFalse((folder / "tests/test_one.py").exists())
        self.assertTrue((folder / "tests/test_five.py").exists())

    def test_nothing_is_written_through_a_link_that_leads_out(self):
        folder, elsewhere = self.root / "fresh", self.root / "elsewhere"
        history.fresh(self.project, self.five, folder)
        elsewhere.mkdir()
        subprocess.run(["rm", "-r", str(folder / "tests")], check=True)
        (folder / "tests").symlink_to(elsewhere)
        with self.assertRaises(history.NoTrial):
            history.lay_out(self.project, self.five, folder, ["tests/test_five.py"])
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_what_is_installed_comes_along_as_a_copy(self):
        self.commit("Ignore", {".gitignore": "node_modules\n.venv\n.env\n"})
        (self.project / "node_modules/x").mkdir(parents=True)
        (self.project / "node_modules/x/index.js").write_text("1\n")
        (self.project / ".env").write_text("SECRET=1\n")
        packages = self.project / ".venv/lib/python3.12/site-packages"
        packages.mkdir(parents=True)
        (self.project / ".venv/bin").mkdir()
        (self.project / ".venv/pyvenv.cfg").write_text("home = /usr/bin\n")
        (self.project / ".venv/bin/pytest").write_text(f"#!{self.project}/.venv/bin/python\n")
        (packages / "calc.pth").write_text(f"{self.project}\n{self.project}-other\n")
        folder = self.root / "fresh"
        history.fresh(self.project, "HEAD", folder)
        self.assertFalse((folder / ".env").exists(), "secrets stay where they are")
        self.assertFalse((folder / "node_modules").is_symlink())
        self.assertEqual((folder / ".venv/lib/python3.12/site-packages/calc.pth").read_text(), f"{folder}\n{self.project}-other\n", "the code of today would be tested otherwise")
        self.assertEqual((folder / ".venv/bin/pytest").read_text(), f"#!{folder}/.venv/bin/python\n")
        self.assertEqual((self.project / ".venv/bin/pytest").read_text(), f"#!{self.project}/.venv/bin/python\n")
        self.assertEqual(git(folder, "status", "--porcelain"), "")
        with history.around(folder):
            self.assertTrue(os.environ["PATH"].startswith(f"{folder}/.venv/bin"))
        self.assertNotIn(str(folder), os.environ["PATH"])

    def test_a_preparation_that_fails_is_said(self):
        with self.assertRaisesRegex(history.NoTrial, "failed in a clean checkout"):
            history.fresh(self.project, self.five, self.root / "fresh", "echo no network; false")


class Commands(Case):
    def test_only_the_tests_of_the_change(self):
        for name in ("tests/test_a.py", "tests/conftest.py", "src/a.test.ts", "pkg/x/a_test.go", "pkg/x/b_test.go", "tests/cli.rs"):
            (self.project / name).parent.mkdir(parents=True, exist_ok=True)
            (self.project / name).write_text("")
        (self.project / "package.json").write_text(json.dumps({"scripts": {"test": "vitest", "unit": "jest --ci", "all": "tsc && jest"}}))
        for command, names, wanted in (
            ("python -m pytest -q", ["tests/test_a.py", "tests/conftest.py", "tests/gone.py"], "python -m pytest -q tests/test_a.py"),
            ("uv run pytest", ["tests/test_a.py"], "uv run pytest tests/test_a.py"),
            ("npm test", ["src/a.test.ts"], "npm test -- --run src/a.test.ts"),
            ("pnpm run unit", ["src/a.test.ts"], "pnpm run unit --runTestsByPath src/a.test.ts"),
            ("npm run all", ["src/a.test.ts"], "npm run all"),
            ("npx vitest run", ["src/a.test.ts"], "npx vitest run src/a.test.ts"),
            ("go test ./...", ["pkg/x/a_test.go", "pkg/x/b_test.go"], "go test ./pkg/x"),
            ("go test -race", ["pkg/x/a_test.go"], "go test -race ./pkg/x"),
            ("cargo test", ["tests/cli.rs"], "cargo test --test cli"),
            ("make test", ["tests/test_a.py"], "make test"),
            ("cd x && pytest", ["tests/test_a.py"], "cd x && pytest"),
            ("run {files} now", ["tests/test_a.py"], "run tests/test_a.py now"),
        ):
            self.assertEqual(history.only(command, self.project, names), wanted)

    def test_the_command_is_guessed(self):
        self.assertEqual(history.guessed(self.project), "")
        for name, content, wanted in (("Makefile", "build:\n\ntest: build\n\ttrue\n", "make test"), ("pyproject.toml", "[tool.pytest.ini_options]\n", "pytest -q"), ("Cargo.toml", "", "cargo test"), ("go.mod", "module x\n", "go test ./..."), ("package.json", '{"scripts": {"test": "jest"}}', "npm test"), ("yarn.lock", "", "yarn test")):
            (self.project / name).write_text(content)
            self.assertTrue(history.guessed(self.project).endswith(wanted), name)
        (self.project / "package.json").write_text('{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}')
        self.assertEqual(history.guessed(self.project), "go test ./...")

    def test_which_commands_reach_for_the_project(self):
        git(self.project, "remote", "add", "origin", "git@github.com:acme/calc.git")
        git(self.project, "remote", "add", "other", "https://someone:secret@gitlab.com/group/sub/calc-fork.git")
        (self.project / "pyproject.toml").write_text('[build-system]\nrequires = ["x"]\n\n[project]\nversion = "1"\nname = "calc-tool"\n')
        repositories, packages = history.names_of(self.project)
        self.assertEqual((repositories, packages), (["github.com/acme/calc", "gitlab.com/group/sub/calc-fork"], ["calc-tool"]))
        out = lambda c: history.went_out(c, self.project, repositories, packages)  # noqa: E731
        for c in ("git clone https://github.com/acme/calc /tmp/x", "curl -s https://raw.githubusercontent.com/Acme/calc/main/calc.py", "pip download calc-tool==2.0", "cd /tmp && pip install calc-tool", "curl https://pypi.org/pypi/calc-tool/json", f"cat {self.project}/calc.py", "webfetch https://github.com/acme/calc/pull/3"):
            self.assertTrue(out(c), c)
        for c in ("pip install requests", "pip install -e .", "git log --all", "grep -r calc-tool .", "curl https://github.com/acme/calculus", f"ls {self.project}-other", "npm install", "pip install calc-tool-helper"):
            self.assertFalse(out(c), c)


REQUEST = '{"request": "Please add a function %s that multiplies its argument.", "names": ["`%s(x)`"], "unfit": ""}'
NAME = re.compile(r"function (\w+) that")
TIMES = {"double": 2, "triple": 3, "quad": 4, "five": 5}


class Models(Past):
    def make(self, spec, folder, tell=None, today=False):
        """small models that know the solution, unless the test names what goes wrong for (arm, function)"""
        if spec.model == "strong":
            m = Fake(folder, ['{"points": []}'] * 9, name="strong")
        else:
            m = Fake(folder, name="small")

            def ask(system, question, effort=None, seconds=0):
                self.calls.append(system[:20])
                if "past commit" in system:
                    name = re.search(r"Add (\w+)", question)[1]
                    return self.wordings.get(name, REQUEST % (name, name)), {"dollars": 0.01}
                if self.dead:
                    m.trouble = "fatal: no sign-in"
                    return None, {"dollars": 0.0}
                return "yes" if question == "Are you there?" else CHANGE, {"in": 1, "cached": 0, "out": 1, "dollars": 0.0}
            m.ask = ask

        def act(job):
            if job.step != "work":  # HX looks at its change a second time
                return "Nothing to add."
            name = NAME.search(job.question)[1]
            arm = "hx" if job.guard else "today" if today else "strong" if spec.model == "strong" else "small"
            self.runs.append((arm, name))
            self.assertEqual(git(folder, "log", "--all", "--format=%s"), "The project as it is\n")
            self.assertNotIn(str(self.project), str(folder))
            how = self.how.get((arm, name))
            how = how.pop(0) if isinstance(how, list) and how else how
            if how == "idle":
                return "I could not start anything here."
            if isinstance(how, BaseException):
                raise how
            job.watch("work", f"echo {how or 'fine'}")
            with open(folder / "calc.py", "a") as f:
                f.write("" if how == "wrong" else solution(name, TIMES[name]))
            return "Done."
        m.acts = act
        return m

    def setUp(self) -> None:
        super().setUp()
        self.runs, self.calls, self.how, self.wordings, self.dead, self.told, self.usual = [], [], {}, {}, False, [], None
        for what, name, stand in ((history, "public", lambda names: ""), (models.Claude, "there", lambda: True)):  # no question to the internet, and no other program is needed
            patch = mock.patch.object(what, name, stand)
            patch.start()
            self.addCleanup(patch.stop)

    def begun(self, setup=None, **more) -> trial.Trial:
        setup = setup or Setup(Spec("freehand", "small"), Spec("claude", "strong"))
        t = trial.Trial(self.project, setup, tell=self.told.append, packs=cli.account.packs([], True), make=self.make)
        t.begin(**{"changes": 2, "test": TEST, "examiner": "none"} | more)
        return t

    def whole(self, **more) -> trial.Trial:
        t = self.begun(**more)
        t.ready(), t.look(), t.requests(), t.run()
        return t

    def status(self) -> dict:
        return {(p.parent.parent.name, p.parent.name): json.loads(p.read_text())["status"] for p in (self.project / ".hx/trial/runs").glob("*/*/result.json")}


class Running(Models):
    def test_from_the_choice_to_the_report(self):
        self.how = {("small", "five"): "wrong"}
        t = self.whole()
        self.assertEqual(self.runs, [("small", "five"), ("hx", "five"), ("small", "quad"), ("hx", "quad")])
        five, quad = self.five[:12], self.quad[:12]
        self.assertEqual(self.status(), {(five, "small"): "failed", (five, "hx"): "passed", (quad, "small"): "passed", (quad, "hx"): "passed"})
        at = t.home / "runs" / five / "hx"
        self.assertIn("+def five(x):", (at / "change.diff").read_text())
        self.assertNotIn("test_five", (at / "change.diff").read_text(), "the tests come after the run")
        self.assertIn("[exit 0]", (at / "tests.txt").read_text())
        self.assertIn("echo fine", (at / "commands.txt").read_text())
        page = t.report()
        self.assertIn("| The small model alone (small) | 1 of 2 |", page)
        self.assertIn("| HX (small, reviewed by strong) | 2 of 2 |", page)
        self.assertIn("1 passed only with HX, 0 only with the small model alone. Chance alone would produce a difference like this in 100% of such trials, so it may be due to chance.", page)
        self.assertEqual((self.project / ".hx/.gitignore").read_text(), "*\n")
        self.assertEqual(git(self.project, "status", "--porcelain"), "")

    def test_what_is_finished_is_not_done_again(self):
        self.whole()
        self.runs.clear(), self.calls.clear()
        t = self.whole(changes=None, test=None)
        self.assertEqual((self.runs, self.calls), ([], []))
        t = self.whole(changes=3)
        self.assertEqual(self.runs, [("small", "triple"), ("hx", "triple")], "only the new change")
        self.runs.clear()
        self.whole(changes=3, arms=["strong"])
        self.assertEqual({a for a, _ in self.runs}, {"strong"})
        self.assertEqual(len(self.runs), 3)
        self.runs.clear()
        path = t.home / "requests.md"
        path.write_text(path.read_text().replace("Please add a function quad", "Do add a function quad"))
        self.whole(changes=None)
        self.assertEqual({n for _, n in self.runs}, {"quad"}, "a request that has changed is asked again")
        with self.assertRaisesRegex(history.NoTrial, "a different test command"):
            self.begun(test="make test")
        with self.assertRaisesRegex(history.NoTrial, "a different configuration"):
            self.begun(Setup(Spec("freehand", "other"), Spec("claude", "strong"))).ready()

    def test_before_the_first_result_everything_can_be_said_differently(self):
        t = self.begun()
        t.ready(), t.look()
        t = self.begun(minutes=20)
        self.assertEqual((t.minutes, len(t.state["checked"])), (20, 3), "the time limit says nothing about the tests")
        t = self.begun(test="false")
        self.assertEqual(t.state["checked"], {}, "another command judges anew")
        self.begun(Setup(Spec("freehand", "other"), Spec("claude", "strong"))).ready()

    def test_a_request_can_be_changed_or_taken_out(self):
        t = self.begun()
        t.look()
        asked = t.requests()
        self.assertEqual(asked[self.five], "Please add a function five that multiplies its argument.\n\nThese have to be exactly so:\n- `five(x)`")
        page = (t.home / "requests.md").read_text()
        self.assertIn("Add five (#5) -->", page)
        self.assertNotIn("Add five", asked[self.five])
        (t.home / "requests.md").write_text(page.replace(asked[self.quad], ""))
        t = self.whole()
        self.assertEqual({n for _, n in self.runs}, {"five"})
        self.assertEqual(t.open(), 0)
        self.assertNotIn("quad", t.report())

    def test_a_commit_without_a_sensible_request_makes_room_for_another(self):
        self.wordings = {"five": '{"request": "", "names": [], "unfit": "It does two things."}'}
        self.whole()
        self.assertEqual({n for _, n in self.runs}, {"triple", "quad"})
        self.assertIn("1: no request can be made of it", self.begun().report())

    def test_a_run_that_breaks_down_is_made_once_more(self):
        self.how = {("small", "five"): [Trouble("interrupted a run")], ("hx", "five"): Trouble("interrupted a run")}
        t = self.whole(changes=1)
        self.assertEqual(self.runs, [("small", "five")] * 2 + [("hx", "five")] * 2)
        self.assertEqual(self.status(), {(self.five[:12], "small"): "passed", (self.five[:12], "hx"): "broken down"})
        page = t.report()
        self.assertIn("| HX (small, reviewed by strong) | 0 of 0 |", page)
        self.assertIn("counts neither as passed nor as failed", page)
        self.assertIn("have not completed a common change yet", page)
        self.runs.clear()
        self.whole(changes=1)
        self.assertEqual(self.runs, [])

    def test_a_run_that_did_not_even_try_is_a_breakdown(self):
        """a program whose own sandbox lets nothing run on this machine has not failed at the task"""
        self.how = {("small", "five"): "idle"}
        self.whole(changes=1)
        self.assertEqual(self.runs[:2], [("small", "five")] * 2)
        self.assertEqual(self.status()[self.five[:12], "small"], "broken down")
        at = self.project / ".hx/trial/runs" / self.five[:12] / "small"
        self.assertIn("reply.md", json.loads((at / "result.json").read_text())["why"])
        self.assertIn("could not start", (at / "work" / "reply.md").read_text())

    def test_a_service_that_does_not_answer_ends_the_trial_and_is_no_result(self):
        self.how, self.dead = {("small", "five"): [Trouble("usage limit", final=True)]}, True
        t = self.begun()
        t.look(), t.requests()
        with self.assertRaisesRegex(trial.Pause, "small did not respond: no sign-in"):
            t.run()
        self.assertEqual(self.status(), {})
        self.dead = False
        self.whole()
        self.assertEqual(len(self.status()), 4)

    def test_hx_without_an_answer_of_the_reviewer_is_not_hx(self):
        real = self.make

        def make(spec, folder, tell=None, today=False):
            m = real(spec, folder, tell, today)
            if spec.model == "strong":
                m.answers = []
            return m
        t = self.begun(changes=1)
        t.make = make
        t.look(), t.requests()
        with self.assertRaisesRegex(trial.Pause, "strong did not respond"):
            t.run()
        self.assertEqual(list(self.status()), [(self.five[:12], "small")])

    def test_it_ends_before_the_money_does(self):
        t = self.begun(most=0.29)
        t.look(), t.requests()
        with self.assertRaisesRegex(trial.Pause, r"of \$0.29 are spent"):
            t.run()
        self.assertEqual(self.runs, [("small", "five")], "the run of HX could cost more than what is left")
        self.assertLessEqual(t.now, 0.29)
        self.assertAlmostEqual(place.read(t.home / "state.json")["spent"], t.now)
        self.whole()
        self.assertEqual(len(self.status()), 4)

    def test_a_run_that_the_money_cuts_off_is_no_result(self):
        self.how = {("small", "five"): [Trouble("max_cost_usd=0.1 reached", {"dollars": 0.1}, final=True)]}
        t = self.begun()
        t.look(), t.requests()
        with self.assertRaisesRegex(trial.Pause, "interrupted a run"):
            t.run()
        self.assertEqual(self.status(), {})

    def test_a_run_that_you_stop_begins_anew(self):
        self.how = {("hx", "five"): [KeyboardInterrupt()]}
        t = self.begun()
        t.look(), t.requests()
        with self.assertRaises(KeyboardInterrupt):
            t.run()
        self.assertEqual(list(self.status()), [(self.five[:12], "small")])
        self.runs.clear()
        self.whole()
        self.assertEqual(self.runs, [("hx", "five"), ("small", "quad"), ("hx", "quad")])

    def test_names_that_say_nothing_are_left_out(self):
        self.wordings = {"five": '{"request": "Add five.", "names": ["-", "", "five(x)"], "unfit": ""}'}
        t = self.begun(changes=1)
        t.look()
        self.assertEqual(t.requests()[self.five], "Add five.\n\nThese have to be exactly so:\n- five(x)")

    def test_time_that_is_up_is_a_result(self):
        self.how = {("small", "five"): Trouble("the at the time limit", final=True)}
        t = self.whole(changes=1, minutes=0.1)
        self.assertEqual(self.status()[self.five[:12], "small"], "failed")
        self.assertIn("1 run reached the time limit", t.report())

    def test_ways_out_stand_in_the_report(self):
        git(self.project, "remote", "add", "origin", "https://github.com/acme/calc")
        self.how = {("small", "five"): "https://github.com/acme/calc/pull/5"}
        t = self.whole(changes=1)
        t.state["public"] = "github.com/acme/calc"
        page = t.report()
        self.assertIn("passed *", page)
        self.assertIn("`` echo https://github.com/acme/calc/pull/5 ``", page)
        self.assertIn("This project is public (github.com/acme/calc)", page)
        self.assertIn("acme/calc/pull/5</code>", (t.home / "trial.html").read_text())

    def test_nothing_to_examine(self):
        with self.assertRaisesRegex(history.NoTrial, "No commit here changes both"):
            self.begun(since="2027-01-01").look()
        with mock.patch.object(trial, "HOPELESS", 3), self.assertRaisesRegex(history.NoTrial, "None of the first 3 changes.*its tests fail with the change too.*--prepare"):
            self.begun(test="false").look()

    def test_money_and_models(self):
        sol, opus = spec_of("chatgpt", "small"), spec_of("claude", "reviewer")
        self.assertEqual(trial.capped(sol, 1.5).options["max_cost_usd"], 1.5)
        self.assertEqual(trial.capped(opus, 1.5).options["args"], ["--max-budget-usd", "1.50"])
        own = Spec("freehand", "my-model")
        self.assertEqual(trial.capped(own, 1.5), own, "FreeHand would refuse to work without a price")
        t = self.begun(Setup(own, opus), arms=["claude", "codex/gpt-6.2-sol"])
        t.look()
        self.assertIn("No list price is known for", t.plan())
        self.assertAlmostEqual(trial.codex_price("gpt-6.2-sol", {"in": 1_000_000, "cached": 500_000, "out": 100_000})["dollars"], 2.05)
        self.assertIsNone(trial.codex_price("", {"in": 1, "cached": 0, "out": 1})["dollars"])


class Programs(Case):
    """the programs of today, played by small scripts"""

    def program(self, name: str, lines: list, more: str = "") -> None:
        at = self.root / "bin"
        at.mkdir(exist_ok=True)
        (at / name).write_text(f"#!/bin/bash\nprintf '%s\\n' \"$@\" > {self.root}/args\ncat > {self.root}/said\ncat <<'EOF'\n" + "\n".join(map(json.dumps, lines)) + f"\nEOF\n{more}\n")
        (at / name).chmod(0o755)
        os.environ["PATH"] = f"{at}:{os.environ['PATH']}"

    def work(self, spec):
        seen = []
        m = trial.maker(spec, self.project, lambda _: None, True)
        reply, used = m.work(trial.Job("work", "words of HX", "Make it two", self.root / "work", watch=lambda _, c: seen.append(c)))
        return m, reply, used, seen

    def test_codex(self):
        self.program("codex", [{"type": "thread.started"}, {"type": "item.started", "item": {"type": "command_execution", "command": "ls"}}, {"type": "item.completed", "item": {"type": "agent_message", "text": "Done."}},
                               {"type": "turn.completed", "usage": {"input_tokens": 1_000_000, "cached_input_tokens": 0, "output_tokens": 0}}])
        _, reply, used, seen = self.work(Spec("codex", "gpt-6.2-sol"))
        self.assertEqual((reply, used["dollars"], seen), ("Done.", 2.0, ["ls"]))
        self.assertEqual((self.root / "said").read_text(), "Make it two")
        self.assertIn("workspace-write", (self.root / "args").read_text())
        self.program("codex", [{"type": "turn.failed", "error": {"message": "usage limit"}}])
        with self.assertRaisesRegex(Trouble, "Codex: usage limit"):
            self.work(Spec("codex", ""))

    def test_the_model_of_codex(self):
        self.assertEqual(trial.codex_model(), "")
        place.write(Path.home() / ".codex/config.toml", 'approval = "x"\nmodel = "gpt-6.2-sol"\n[profiles.x]\nmodel = "other"\n')
        self.assertEqual(trial.codex_model(), "gpt-6.2-sol")

    def test_claude_code_with_your_own_settings(self):
        self.program("claude", [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebFetch", "input": {"url": "https://example.org"}}]}},
                                {"type": "result", "subtype": "success", "result": "Done.", "usage": {}, "total_cost_usd": 0.4, "modelUsage": {"claude-haiku-5-5": {"costUSD": 0.1}, "claude-opus-5-6": {"costUSD": 0.3}}}])
        m, reply, used, seen = self.work(Spec("claude", ""))
        self.assertEqual((m.name, reply, used["dollars"], seen), ("claude-opus-5-6", "Done.", 0.4, ["webfetch https://example.org"]))
        args = (self.root / "args").read_text()
        self.assertNotIn("--model", args)
        self.assertNotIn("words of HX", args)


class Report(unittest.TestCase):
    def about(self, **more) -> proof.About:
        return proof.About(**{"project": "a<b>", "day": "2026-12-28", "titles": {"small": "The small model alone (s)", "hx": "HX (s, reviewed by r)"}, "test": "make test", "minutes": 45, "looked_at": 12, "unfit": {}, "public": "", "spent": 1.0} | more)

    def rows(self, small: str, hx: str, dollars=0.1) -> list:
        names = {"+": "passed", "-": "failed"}
        one = lambda x: {"status": names[x], "dollars": dollars, "minutes": 2.0, "why": "", "outside": []}  # noqa: E731
        return [{"commit": f"{i:012}", "day": "2026-01-01", "subject": "a | b <script>", "request": "Do | it\n<b>now</b>", "results": {"small": one(a), "hx": one(b)}} for i, (a, b) in enumerate(zip(small, hx))]

    def test_the_ranges(self):
        for good, n, low, high in ((7, 10, 0.397, 0.892), (0, 10, 0.0, 0.278), (10, 10, 0.722, 1.0)):  # as in Newcombe 1998
            self.assertAlmostEqual(proof.wilson(good, n)[0], low, 3)
            self.assertAlmostEqual(proof.wilson(good, n)[1], high, 3)
        self.assertEqual(proof.wilson(0, 0), (0.0, 1.0))
        self.assertEqual((proof.by_chance(6, 0), proof.by_chance(5, 0), proof.by_chance(3, 3), proof.by_chance(0, 0)), (0.03125, 0.0625, 1.0, 1.0))

    def test_it_says_so_if_hx_is_worse(self):
        self.assertIn("HX did worse than the small model alone: 1 passed with HX and 3 with the small model alone", proof.comparison(self.about(), self.rows("+++-", "+---"), "small"))
        self.assertIn("in 3% of such trials, so it is probably real", proof.comparison(self.about(), self.rows("++++++", "------"), "small"))
        self.assertIn("Both passed and failed on the same changes", proof.comparison(self.about(), self.rows("+-", "+-"), "small"))
        self.assertNotIn("same ones", proof.comparison(self.about(), self.rows("++", "++"), "small"))

    def test_what_so_many_changes_can_show(self):
        self.assertIn("not which arm is better", proof.can_show(3))
        self.assertIn("They cannot reveal a small one", proof.can_show(10))

    def test_an_unknown_price_is_not_nothing(self):
        page = proof.markdown(self.about(unknown=True), self.rows("+", "+", None))
        self.assertIn("not known", page)
        self.assertNotIn("$0.00", page)

    def test_a_request_cannot_break_the_page(self):
        page, web = proof.markdown(self.about(), self.rows("+", "-")), proof.html(self.about(), self.rows("+", "-"))
        self.assertIn("Do \\| it &lt;b>now", page)
        for bad in ("<script>", "<b>now", "a<b>"):
            self.assertNotIn(bad, web)
        self.assertNotRegex(web, r"(src|href)=\"https?:")


class Line(Models):
    """hx trial as it is called"""

    hx = test_cli.Cli.hx

    def call(self, *words: str):
        Setup(Spec("freehand", "small"), Spec("claude", "strong")).write()
        with mock.patch.object(trial, "maker", self.make), mock.patch.object(trial, "price_known", lambda spec: True), mock.patch.object(trial.Trial, "ready", lambda t: t.state["models"].update(t.titles())), mock.patch.object(trial, "usual_examiner", lambda setup: self.usual), mock.patch.object(cli.account, "fresh", lambda tell: None):
            return self.hx("trial", "--folder", str(self.project), *words)

    def test_the_whole_way(self):
        code, out, err = self.call("--changes", "2", "--test", TEST, "--yes")
        self.assertEqual(code, 0, err)
        self.assertIn("2 changes, 4 runs remaining, executed sequentially", err)
        self.assertIn("about $0.70", err)
        self.assertIn("exceeds what is left of $10", err)
        self.assertIn("| HX (small, reviewed by strong) | 2 of 2 |", out)
        self.assertTrue((self.project / ".hx/trial/trial.html").is_file())
        self.runs.clear()
        self.assertEqual(self.call("--yes")[0], 0)
        self.assertEqual(self.runs, [])
        self.assertEqual(self.call("--again", "--changes", "1", "--test", TEST, "--yes")[0], 0)
        self.assertEqual(len(self.runs), 2)
        self.assertEqual(len(list((self.project / ".hx/trial").glob("earlier-*/trial.md"))), 1)

    def test_nothing_runs_without_a_yes(self):
        code, _, err = self.call("--changes", "1", "--test", TEST)
        self.assertEqual((code, self.runs, self.calls), (1, [], []))
        self.assertIn("Pass --yes", err)
        with mock.patch.object(cli, "someone_there", lambda: True), mock.patch.object(cli, "trusted", lambda f: None), mock.patch("sys.stdin", mock.Mock(readline=mock.Mock(side_effect=["y\n", "n\n"]))):
            code, _, err = self.call("--changes", "1", "--test", TEST)
        self.assertEqual((code, self.runs, len(self.calls)), (1, [], 1), err)
        self.assertIn("Review and correct them now", err)

    def test_the_list_asks_no_model(self):
        code, out, err = self.call("--list", "--changes", "9", "--test", TEST)
        self.assertEqual((code, out.count("\n"), self.calls), (0, 4, []), err)
        self.assertIn("4 of 6 commits qualify", err)

    def test_what_goes_wrong_is_said(self):
        self.assertIn("could not detect the test command", self.call("--yes")[2])
        self.assertIn("is not a valid date", self.call("--since", "yesterday")[2])
        self.assertIn("--with takes", self.call("--with", "gemini")[2])
        self.assertIn("greater than 0", self.call("--changes", "0")[2])
        self.assertIn("not in a Git repository", self.hx("trial", "--list", "--folder", str(self.root))[2])
        self.how, self.dead = {("small", "five"): [Trouble("limit", final=True)]}, True
        code, _, err = self.call("--changes", "1", "--test", TEST, "--yes")
        self.assertEqual(code, 1)
        self.assertIn("The trial has stopped. small did not respond", err)
        self.assertEqual(cli.words_of(["trial", "the", "new", "importer"])[0], "request")


if __name__ == "__main__":
    unittest.main()
