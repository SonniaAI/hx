"""Another command in place of the one that the agent wrote: where it stands in the line, what it finds, and who hears of it."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from base import Case, git
from hx import inline, search
from hx.guard import Guard, named
from hx.models import Job, _worker
from hx.rules import coding
from hx.shell import Word, split, spots

MACHINE = coding()["packs"]["machine"]["program"]


def rule(old, new, *when, name="pnpm", kind="swap"):
    run = [["is", "command.runs", ["?v"]], ["in", "?v", [o.removesuffix(" *") for o in old]]]
    return {"rule": name, "kind": kind, "on": ["command"], "say": "This project uses pnpm.", "when": [*when, *run], "swap": {"old": old, "new": new}}


def program(*locks):
    return {"language": 1, "pack": "test", "things": [], "strata": [], "locks": list(locks)}


def words(line):
    (s, *_), _ = split(line)
    return [Word(w, line[a:b]) for w, (a, b) in zip(s.words, s.places)]


class Lines(unittest.TestCase):
    def test_what_the_shell_hands_on_as_it_stands(self):
        for source, fixed in (("'a*b'", 1), ("a*b", 0), ('"a$|b"', 1), ('"$x"', 0), ("a{1,2}", 0), ("'a{1,2}'", 1), ("~/x", 0), ("a\\*", 1), ('"it\'s $x\'s"', 0), ("'$x'", 1), ("`a`", 0), ('"a`b`"', 0), ("a~", 1), ('"a\\$b"', 1), ("a{b}", 1), ("x[1]", 0)):
            self.assertEqual(Word("", source).fixed, bool(fixed), source)

    def test_where_the_programs_of_a_line_stand(self):
        for line, wanted in (
            ("cd web && npm install a 2>/dev/null | tail -3", [("cd web", "", False), ("npm install a", "web", False), ("tail -3", "web", True)]),
            ("sudo -u me env A=1 timeout 20 npm ci; ls", [("npm ci", "", False), ("ls", "", False)]),
            ("for f in *; do rg -n a \"$f\"; done", [("f in *", "", False), ("rg -n a \"$f\"", "", False)]),
            ("(cd a && npm i)", [("cd a", "", False), ("npm i", None, False)]),
            ("npm \\\n install \\\n x", [("npm \\\n install \\\n x", "", False)]),
            ("bash -c 'npm i'", [("bash -c 'npm i'", "", False)]),
            ("cat <<E\nnpm i\nE\nnpm ci", [("cat", "", False), ("npm ci", "", False)]),
        ):
            got = spots(line, "/w")
            self.assertEqual([(x.text, x.folder and os.path.relpath(x.folder, "/w"), x.piped) for x in got], wanted, line)
            self.assertTrue(all(line[x.begin:x.end] == x.text for x in got), line)
        self.assertIn("npm root", [x.text for x in spots('echo "$(npm root)/x"')])

    def test_one_command_takes_the_place_of_another(self):
        def run(line, *rules):
            wanted = program(*rules)
            from hx.engine import apply
            from hx.shell import read
            return inline.changed(line, Path("/w"), "", lambda s: [f for f in apply(wanted, [("command.runs", x) for x in read(s.text).runs], "command").fired])
        npm = rule(["npm *"], "pnpm *")
        for line, now in (
            ("npm install 'a b' 2>/dev/null | tail -3 && npm test", "pnpm install 'a b' 2>/dev/null | tail -3 && pnpm test"),
            ("CI=1 npm run x -- --y \"$Z\"", "CI=1 pnpm run x -- --y \"$Z\""), ("echo \"$(npm root)\"", "echo \"$(pnpm root)\""), ("echo npm install", "echo npm install"), ("npm", "pnpm"), ("grep npm a", "grep npm a"),
        ):
            self.assertEqual(run(line, npm)[0], now)
        self.assertEqual(run("docker-compose -f a up", rule(["docker-compose *"], "docker compose * --ansi never"))[0], "docker compose -f a up --ansi never")
        self.assertEqual(run("go test ./... 2>&1 -v > a b", rule(["go test *"], "make test"))[0], "make test 2>&1 > a", "what is left out is only what the star stood for")
        line, done = run("go test ./x -v", rule(["go test ./x"], "make test"))
        self.assertEqual((line, done[0].now, done[0].why), ("go test ./x -v", "", "something else stands behind it"))
        self.assertEqual(run("npm --silent install a", rule(["npm install *"], "pnpm add *"))[1][0].why, "its words stand in another order")
        # two rules that want the opposite of each other end, and one rule can go on where another one stopped
        self.assertEqual(run("a 1", rule(["a *"], "b *", name="1"), rule(["b *"], "a *", name="2"))[0], "a 1")
        self.assertEqual(run("a 1", rule(["a *"], "b *", name="1"), rule(["b *"], "c *", name="2"))[0], "c 1")


class Searches(Case):
    def setUp(self):
        super().setUp()
        files = {
            "src/main.py": "def alpha():\n    return beta(1)\n\nALPHA = 'a.b'\n", "src/util.py": "import re\nalpha = 2\nx = re.sub(r'\\d', '', 'a1')\n", "src/web/app.ts": "const alpha = {b: 1};\nbeta();\n",
            "docs/read me.md": "alpha beta\nTODO: write (more)\n", "notes.lock": "alpha lock\n", ".github/ci.yml": "run: alpha\n", "vendor/lib.py": "alpha vendor\n", "out/built.py": "alpha built\n", ".gitignore": "out/\n",
        }
        for name, text in files.items():
            (self.project / name).parent.mkdir(parents=True, exist_ok=True)
            (self.project / name).write_text(text, encoding="utf-8")
        git(self.project, "add", "-A")
        git(self.project, "commit", "-qm", "files")
        (self.project / "src/new.py").write_text("alpha new\n", encoding="utf-8")

    def found(self, line, at=None, piped=False, given=""):
        at = at or self.project
        new = search.instead(words(line)[1:], at, piped)
        r = subprocess.run(["bash", "-c", new], cwd=at, input=given, capture_output=True, text=True)
        self.assertEqual(r.stderr, "", new)
        return new, sorted(x.removeprefix("./") for x in r.stdout.splitlines())

    def test_the_same_lines_as_with_rg(self):
        for line, wanted in (
            ("rg -n 'def alpha|import re$'", ["src/main.py:1:def alpha():", "src/util.py:1:import re"]),
            ("rg -n beta\\\\\\(", ["src/main.py:2:    return beta(1)", "src/web/app.ts:2:beta();"]),
            ("rg -in \"alpha\\s*=\" src", ["src/main.py:4:ALPHA = 'a.b'", "src/util.py:2:alpha = 2", "src/web/app.ts:1:const alpha = {b: 1};"]),
            ("rg -l alpha -g '*.py' -g '!vendor/**'", ["src/main.py", "src/new.py", "src/util.py"]), ("rg --files-with-matches -t ts alpha", ["src/web/app.ts"]), ("rg -n alpha src/util.py", ["2:alpha = 2"]),
            ("rg -n 'alpha' src/u*.py docs", ["docs/read me.md:1:alpha beta", "src/util.py:2:alpha = 2"]), ("rg -F 'a.b' .", ["src/main.py:ALPHA = 'a.b'"]), ("rg -c alpha src", ["src/main.py:1", "src/new.py:1", "src/util.py:1", "src/web/app.ts:1"]),
            ("rg -nS 'Alpha|TODO'", ["docs/read me.md:2:TODO: write (more)"]), ("rg -n -e '{b' -e '\\(more\\)'", ["docs/read me.md:2:TODO: write (more)", "src/web/app.ts:1:const alpha = {b: 1};"]), ("rg -nw alpha 'docs/read me.md'", ["1:alpha beta"]),
            ("rg -n '(?i)todo'", ["docs/read me.md:2:TODO: write (more)"]), ("rg -n 'a[\\d]' src", ["src/util.py:3:x = re.sub(r'\\d', '', 'a1')"]), ("rg -A1 -n 'def alpha' src", ["src/main.py-2-    return beta(1)", "src/main.py:1:def alpha():"]), ("rg -n nowhere", []),
        ):
            new, got = self.found(line)
            self.assertTrue(new.startswith("git grep --untracked "), new)
            self.assertEqual(got, wanted, f"{line} -> {new}")

    def test_what_git_would_leave_out_is_searched_by_grep(self):
        for line, wanted in (("rg -n alpha out", ["out/built.py:1:alpha built"]), ("rg -n alpha out/built.py", ["1:alpha built"]), ("rg -n alpha out src/util.py", ["out/built.py:1:alpha built", "src/util.py:2:alpha = 2"])):
            new, got = self.found(line)
            self.assertTrue(new.startswith("grep "), new)
            self.assertEqual(got, wanted, new)
        self.assertEqual(self.found("rg -n alpha", at=self.project / "out")[1], ["built.py:1:alpha built"])
        self.assertEqual(self.found("rg -uu -l alpha")[1], [".github/ci.yml", "docs/read me.md", "notes.lock", "out/built.py", "src/main.py", "src/new.py", "src/util.py", "src/web/app.ts", "vendor/lib.py"])
        away = self.root / "away"
        (away / ".hidden").mkdir(parents=True)
        (away / "a.txt").write_text("alpha\n")
        (away / ".hidden/b.txt").write_text("alpha\n")
        (away / "sub/.cache").mkdir(parents=True)
        (away / "sub/c.txt").write_text("alpha\n")
        (away / "sub/.cache/d.txt").write_text("alpha\n")
        (away / "sub/.env").write_text("alpha\n")
        self.assertEqual(self.found("rg -n alpha", at=away)[1], ["a.txt:1:alpha", "sub/c.txt:1:alpha"], "no project of git, and hidden files stay out")
        self.assertEqual(self.found("rg -n alpha .", at=away)[1], ["a.txt:1:alpha", "sub/c.txt:1:alpha"])
        self.assertEqual(self.found("rg -n alpha sub", at=away)[1], ["sub/c.txt:1:alpha"])
        self.assertEqual(self.found("rg -n b", piped=True, given="a\nb\n")[1], ["2:b"], "what another program hands over")

    def test_hidden_means_the_name_and_not_the_path(self):
        """the grep of macOS holds the pattern against the name and against the whole path, ./ included"""
        import fnmatch

        pattern = search.HIDDEN.strip("'")
        out = lambda path: any(fnmatch.fnmatchcase(x, pattern) for x in (path, path.rsplit("/", 1)[-1]))  # noqa: E731
        for path in ("./a.py", "./sub", "./sub/c.txt", ".", "sub/c.txt", "../other/a.py", "a.b"):
            self.assertFalse(out(path), path)
        for path in ("./.env", ".env", "./sub/.cache", "./.github"):
            self.assertTrue(out(path), path)

    def test_a_missing_file_is_named_and_not_passed_over(self):
        new = search.instead(words("rg -n alpha nowhere/")[1:], self.project)
        r = subprocess.run(["bash", "-c", new], cwd=self.project, capture_output=True, text=True)
        self.assertIn("nowhere", r.stderr)

    def test_what_has_no_counterpart_is_left_alone(self):
        for line in ("rg", "rg --json a", "rg -U 'a\\nb'", "rg -r x a", "rg --pre cat a", "rg -w 'a.b'", "rg -o 'a*'", "rg 'a\\b+'", "rg \"$X\\(\"", "rg --max-columns 80 a", "rg -g '*.py' a src/main.py", "rg -t nosuch a", "rg --type-list", "rg -f patterns", "rg 'a\\nb'", "rg -z a"):
            with self.assertRaises(search.Unlike, msg=line):
                search.instead(words(line)[1:], self.project)

    @unittest.skipUnless(shutil.which("rg"), "needs a real rg")
    def test_a_real_rg_says_the_same(self):
        for line in ("rg -n 'alpha|beta'", "rg -in 'alpha.*[=:]' src", "rg -l 'a\\.b|\\bre\\b'", "rg -c alpha -g '*.py'", "rg -n '^\\s+return' src/main.py", "rg -vn a src/util.py", "rg -no 'al\\w+' src", "rg -nC1 'def ' src"):
            r = subprocess.run(["bash", "-c", f"{line} {'.' if line.endswith(chr(39)) else ''}"], cwd=self.project, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            hidden = "" if " src" in line else ".github"  # a hidden file of the project is searched here and not by rg
            self.assertEqual([x for x in self.found(line)[1] if not hidden or not x.startswith(hidden)], sorted(x.removeprefix("./") for x in r.stdout.splitlines()), line)


class Guarded(Case):
    def guard(self, packs, **more):
        self.heard = []
        g = Guard(self.project, packs, self.root / "request", tell=self.heard.append, **more)
        g.begin()
        return g

    def test_a_missing_program_is_replaced_and_everybody_hears_of_it(self):
        g = self.guard({"x": program()})
        with patch("hx.guard.installed", lambda p: p not in ("rg", "python")):
            now, told, why = g.changed("rg -n migrations | head -3", here=True)
            self.assertTrue(now.startswith("git grep --untracked -nIE migrations | head") or now.startswith("grep "), now)
            self.assertEqual((why, told), ("", f"HX runs `{now.split(' | ')[0]}` instead of `rg -n migrations`. `rg` is not installed here."))
            self.assertEqual(g.changed("python a.py && rg --json x", here=True)[0], "python3 a.py && rg --json x", "what cannot be translated fails as it would have failed")
            self.assertRegex(g.changed("rg -n b", here=True)[1], "^HX runs `git grep --untracked -nIE b` instead of `rg -n b`\\.$")  # the reason is said once
            self.assertEqual(g.changed("rg -n b")[0], "rg -n b", "in the shell of another program HX does not know what is installed")
        self.assertEqual(self.heard, ["rg → git: `rg` is not installed here.", "python → python3: `python` is called `python3` here."])
        self.assertTrue(all(d["outcome"].startswith("changed to: ") for d in g.decisions()))
        with patch("hx.guard.installed", lambda p: True):
            self.assertEqual(g.changed("rg -n x; python y", here=True), ("rg -n x; python y", "", ""))

    def test_a_rule_of_yours_with_a_file_that_has_to_exist(self):
        g = self.guard({"mine": program(rule(["npm *"], "pnpm *", ["is", "exists", ["pnpm-lock.yaml"]]))})
        self.assertEqual(g.changed("npm install a"), ("npm install a", "", ""))
        (self.project / "pnpm-lock.yaml").write_text("")
        self.assertEqual(g.changed("npm install a"), ("pnpm install a", "HX runs `pnpm install a` instead of `npm install a`, as the user's rules want. This project uses pnpm.", ""))
        self.assertEqual(named(program(rule(["a *"], "b *", ["not", "installed", ["x"]], ["none", [["is", "exists", ["?a"]], ["like", "?a", ["*.lock", "b"]]]])), "exists"), {"*.lock": True, "b": True})

    def test_the_other_rules_judge_what_really_runs(self):
        deny = {"rule": "no pnpm add", "kind": "lock", "on": ["command"], "say": "Ask first.", "when": [["is", "command.runs", ["pnpm add"]]]}
        g = self.guard({"mine": program(rule(["npm *"], "pnpm *"), deny)})
        now, _, why = g.changed("npm add x")
        self.assertEqual((now, why), ("pnpm add x", ""))
        self.assertIn("Ask first.", g.before(now)[0])

    def test_the_built_in_engine_runs_the_other_command_and_says_so(self):
        worker = object.__new__(_worker())
        ran, seen, kept = [], [], []
        worker.job = Job("work", "", "", self.root / "work", guard=self.guard({"x": program()}), watch=lambda _, c: seen.append(c), ran=lambda *a: kept.append(a[1]))

        def shell(_, args, k):
            ran.append(args["command"])
            worker.code = 0
            return "src/a.py:1:x\n[exit 0, 0.1s]"
        with patch("hx.guard.installed", lambda p: p != "rg"), patch.object(type(worker).__base__, "tool_bash", shell):
            out = worker.tool_bash({"command": "rg -n x | head"}, 1)
        self.assertEqual((ran, seen, kept), (["git grep --untracked -nIE x | head"],) * 3, "what is shown and written down is what has run")
        self.assertEqual(out, "src/a.py:1:x\n[HX runs `git grep --untracked -nIE x` instead of `rg -n x`. `rg` is not installed here.]\n[exit 0, 0.1s]")

    def test_what_must_not_run_and_cannot_be_exchanged_is_refused(self):
        g = self.guard({"mine": program(rule(["npm install"], "pnpm install"))})
        with patch("hx.guard.installed", lambda p: True):
            now, told, why = g.changed("npm install lodash")
        self.assertEqual((now, told), ("npm install lodash", ""))
        self.assertIn("something else stands behind it", why)
        self.assertEqual(g.decisions()[-1]["outcome"], "refused")


if __name__ == "__main__":
    unittest.main()
