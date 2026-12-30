import json
import unittest

from base import Case, git
from hx.guard import Guard
from hx.rules import coding

SAFETY = coding()["packs"]["safety"]["program"]


def program(*locks):
    return {"language": 1, "pack": "test", "things": [], "strata": [], "locks": list(locks)}


OLD = {"rule": "old_migrations", "kind": "lock", "on": ["edit"], "say": "Write a new one.", "when": [["is", "file.path", ["?f", "?p"]], ["like", "?p", "migrations/*"], ["not", "file.new", ["?f"]]]}
TESTS = {"rule": "tests_first", "kind": "lock", "on": ["finish"], "say": "Run the tests.", "when": [["not", "passed", ["pytest"]], ["is", "files_changed", ["?n"]], ["cmp", ">", "?n", 0]]}
NOTE = {"rule": "style", "kind": "remind", "on": ["command"], "say": "Four spaces.", "when": [["is", "command.runs", ["vim"]]]}


class Guarding(Case):
    def guard(self, packs, **more):
        g = Guard(self.project, packs, self.root / "request", **more)
        g.begin()
        return g

    def test_locks_and_questions_about_commands(self):
        asked = []
        g = self.guard({"coding.safety": SAFETY}, ask=lambda what, say: asked.append((what, say)) or len(asked) == 2)
        self.assertEqual(g.before("ls -la"), ("", ""))
        self.assertIn("Force push", g.before("git push --force")[0])
        self.assertEqual(asked, [], "what is locked is not asked about")
        self.assertIn("said no", g.before("git push")[0])
        self.assertEqual(g.before("git push origin a")[0], "")
        self.assertEqual(g.before("git push origin a")[0], "", "the same command is asked about once")
        self.assertEqual(len(asked), 2)
        self.assertIn("(git push)", asked[1][1])
        self.assertEqual([d["outcome"] for d in g.decisions()], ["refused", "refused by you", "allowed by you"])
        self.assertEqual(g.decisions()[0]["because"], [["command.runs", "git push --force"]])

    def test_a_generated_file_may_be_written_by_its_generator(self):
        g = self.guard({"mine": program({"rule": "generated", "kind": "lock", "on": ["edit"], "say": "It is generated.", "when": [["is", "file.path", ["?f", "?p"]], ["like", "?p", "gen/*"], ["not", "file.written_by", ["?f", "make gen -o gen"]]]})})
        (self.project / "gen").mkdir()
        for command, text, stays in (("sed -i s/a/b/ gen/a.py", "by hand", False), ("make gen -o gen", "generated", True), ("cd . && make gen -v -o gen && ls", "generated again", True), ("make gen", "elsewhere", False), ("echo make gen -o gen", "said only", False)):
            before = (self.project / "gen/a.py").read_text() if (self.project / "gen/a.py").exists() else None
            self.assertEqual(g.before(command), ("", ""))
            (self.project / "gen/a.py").write_text(text)
            told = g.after(command, 0)
            self.assertEqual((self.project / "gen/a.py").read_text() if (self.project / "gen/a.py").exists() else None, text if stays else before, command)
            self.assertEqual("reverted gen/a.py" in told, not stays, command)
        self.assertIn("It is generated.", g.edit("gen/b.py")[0], "a tool that writes a file is no generator")

    def test_a_file_stays_new_until_it_is_committed(self):
        g = self.guard({"mine": program(OLD)})
        new = self.project / "migrations/2.sql"
        for text in ("create", "create table", "create table b;"):
            g.before("write")
            new.write_text(text)
            self.assertEqual(g.after("write", 0), "", "the agent goes on with a file that it has made")
        self.assertEqual(g.edit("migrations/2.sql"), ("", ""))
        self.assertIn("Write a new one.", g.edit("migrations/1.sql")[0])
        new.unlink()
        g.after("rm", 0)
        self.assertEqual(json.loads((self.root / "request/guard.json").read_text())["created"], [])
        later = Guard(self.project, {"mine": program(OLD)}, self.root / "later", created=["migrations/3.sql"])
        (self.project / "migrations/3.sql").write_text("from the request before")
        later.begin()
        self.assertEqual(later.edit("migrations/3.sql"), ("", ""))

    def test_a_rule_for_one_project(self):
        rule = {"rule": "here", "kind": "lock", "on": ["command"], "say": "Not here.", "when": [["is", "command.runs", ["npm"]], ["is", "project", ["acme/shop"]]]}
        self.assertEqual(self.guard({"mine": program(rule)}).before("npm ci")[0], "")
        for url, holds in (("https://github.com/acme/shop.git", True), ("git@github.com:acme/shop.git", True), ("ssh://git@example.org/acme/shop/", True), ("https://github.com/other/shop", False)):
            git(self.project, "config", "remote.origin.url", url)
            self.assertEqual(bool(self.guard({"mine": program(rule)}).before("npm ci")[0]), holds, url)
        rule["when"][1][2] = [self.project.name]
        self.assertIn("Not here.", self.guard({"mine": program(rule)}).before("npm ci")[0])

    def test_what_the_same_line_has_run_before_counts(self):
        commit = {"rule": "format", "kind": "lock", "on": ["command"], "say": "Format first.", "when": [["not", "run", ["make format"]], ["is", "command.runs", ["git commit"]]]}
        push = {"rule": "tests", "kind": "lock", "on": ["command"], "say": "Test first.", "when": [["not", "passed", ["npm test"]], ["is", "command.runs", ["git push"]]]}
        g = self.guard({"mine": program(commit, push)})
        for line, runs in (
            ("git commit -m a", 0), ("make format && git commit -m a", 1), ("make format; git commit -m a", 1), ("git commit -m a && make format", 0), ("cd web && make format src && git add -A && git commit -m a", 1), ("make format & git commit -m a", 0),
            ("echo make format && git commit -m a", 0), ("sh -c 'make format && git commit -m a'", 1), ("git push", 0), ("npm test && git push", 1), ("npm test; git push", 0), ("npm test | tail -3 && git push", 0), ("npm test || git push", 0),
            ("true || npm test && git push", 0), ("npm test && make format && git commit -m a && git push", 1), ("sh -c 'npm test; ls' && git push", 0), ("sh -c 'npm test' && git push", 1), ("(cd web && npm test) && git push", 1), ("npm test && ls\ngit push", 0),
        ):
            self.assertEqual(not g.before(line)[0], bool(runs), line)

    def test_nobody_there(self):
        why, _ = self.guard({"coding.safety": SAFETY}).before("npm publish")
        self.assertIn("nobody is here to answer", why)

    def test_what_the_user_wrote_into_a_forbidden_file_can_be_found(self):
        told = []
        g = self.guard({"mine": program(OLD)}, tell=told.append)
        old = self.project / "migrations" / "1.sql"
        for text in ("mine\n", "of the model\n", "of the model\n"):
            old.write_text(text)
            g.after("ls", 0)
        kept = self.root / "request" / "put-back" / "migrations"
        self.assertEqual({f.name: f.read_text() for f in kept.iterdir()}, {"1.sql": "mine\n", "1.sql.2": "of the model\n"})
        self.assertIn("old_migrations", told[0])
        for part in ("Reverted", "migrations/1.sql", str(kept.parent)):
            self.assertIn(part, told[1])

    def test_a_forbidden_file_is_put_back(self):
        g = self.guard({"mine": program(OLD)})
        old = self.project / "migrations" / "1.sql"
        old.write_text("drop table a;\n")
        (self.project / "migrations" / "2.sql").write_text("new\n")
        (self.project / "a.py").write_text("x = 2\n")
        told = g.after("python change.py", 0)
        self.assertIn("migrations/1.sql", told)
        self.assertIn("Write a new one.", told)
        self.assertEqual(old.read_text(), "create table a;\n")
        self.assertEqual((self.root / "request" / "put-back" / "migrations" / "1.sql").read_text(), "drop table a;\n")
        self.assertEqual((self.project / "migrations" / "2.sql").read_text(), "new\n", "a new file is allowed")
        self.assertEqual((self.project / "a.py").read_text(), "x = 2\n")
        old.unlink()
        self.assertIn("migrations/1.sql", g.after("rm migrations/1.sql", 0))
        self.assertTrue(old.exists())
        self.assertEqual(git(self.project, "status", "--short").split(), ["M", "a.py", "??", "migrations/2.sql"])

    def test_a_folder_in_the_place_of_a_forbidden_file(self):
        g = self.guard({"mine": program(OLD | {"when": OLD["when"][:2]})})
        old = self.project / "migrations" / "1.sql"
        old.unlink()
        old.mkdir()
        (old / "x").write_text("x")
        self.assertIn("migrations/1.sql", g.after("mkdir ..", 0))
        self.assertEqual(old.read_text(), "create table a;\n")

    def test_what_was_put_back_is_kept_and_you_hear_where(self):
        g, heard = self.guard({"mine": program(OLD)}), []
        g.tell = heard.append
        old = self.project / "migrations" / "1.sql"
        for text in ("written by you\n", "written by the agent\n"):
            old.write_text(text)
            g.after("python change.py", 0)
        kept = self.root / "request" / "put-back" / "migrations"
        self.assertEqual({p.read_text() for p in kept.iterdir()}, {"written by you\n", "written by the agent\n"})
        self.assertIn(str(kept.parent), "\n".join(heard))

    def test_line_endings_come_back_as_they_were(self):
        (self.project / ".gitattributes").write_text("* text=auto\n")
        old = self.project / "migrations" / "1.sql"
        old.write_bytes(b"a\r\nb\r\n")
        g = self.guard({"mine": program(OLD)})
        old.write_bytes(b"c\n")
        g.after("sed ...", 0)
        self.assertEqual(old.read_bytes(), b"a\r\nb\r\n")

    def test_a_repository_inside_the_folder(self):
        inner = self.project / "migrations"
        git(inner, "init", "-q")
        g = self.guard({"mine": program(OLD)})
        for step in ("without a commit", "with a commit"):
            (inner / "1.sql").write_text("drop\n")
            self.assertIn("reverted migrations/1.sql", g.after("sed ...", 0), step)
            self.assertEqual((inner / "1.sql").read_text(), "create table a;\n", step)
            git(inner, "add", "-A")
            git(inner, "commit", "-qm", "x", "--allow-empty")
            self.assertEqual(g.after("git commit", 0), "", step)
        self.assertEqual(git(inner, "status", "--short"), "")

    def test_a_file_that_nobody_can_read(self):
        g = self.guard({"mine": program(OLD)})
        (self.project / "k").write_text("k")
        (self.project / "k").chmod(0)
        (self.project / "migrations" / "1.sql").write_text("drop\n")
        self.assertIn("reverted migrations/1.sql", g.after("sed ...", 0))

    def test_the_end_waits_for_the_tests(self):
        g = self.guard({"mine": program(TESTS)})
        self.assertEqual(g.ending(), "", "nothing was changed")
        (self.project / "a.py").write_text("x = 2\n")
        g.after("sed ...", 0)
        self.assertIn("Run the tests.", g.ending())
        g.after("pytest -q", 1)
        self.assertIn("Run the tests.", g.ending())
        g.after("pytest -q", 0)
        self.assertEqual(g.ending(), "")
        (self.project / "a.py").write_text("x = 3\n")
        g.after("sed ...", 0)
        self.assertIn("Run the tests.", g.ending(), "a change after the tests asks for them again")

    def test_an_end_that_never_comes_right_ends_all_the_same(self):
        g = self.guard({"mine": program(TESTS)})
        (self.project / "a.py").write_text("x = 2\n")
        g.after("sed ...", 0)
        self.assertEqual([bool(g.ending()) for _ in range(6)], [True] * 4 + [False] * 2)

    def test_reminders_come_once(self):
        g = self.guard({"mine": program(NOTE)})
        self.assertEqual(g.before("vim a.py"), ("", "Reminder by the rule “style”: Four spaces."))
        self.assertEqual(g.before("vim a.py"), ("", ""))

    def test_the_state_outlives_the_process(self):
        packs = {"mine": program(NOTE)}
        self.guard(packs).before("vim a.py")
        self.assertEqual(self.guard(packs).before("vim b.py"), ("", ""))
        self.assertEqual(len((self.root / "request" / "decisions.jsonl").read_text().splitlines()), 1)

    def test_what_is_fine_for_one_command_does_not_cover_its_neighbour(self):
        def answer(line):
            asked = []
            why, _ = Guard(self.project, {"coding.safety": SAFETY}, self.root / f"r{len(list(self.root.iterdir()))}", ask=lambda what, say: bool(asked.append(say))).before(line)
            return "asked" if asked else "refused" if why else "runs"
        for line in ("git push --dry-run", "git push -n && ls", "git push origin main --dry-run", "npm publish --dry-run; git status"):
            self.assertEqual(answer(line), "runs", line)
        for line in ("git push --dry-run && git push", "git push; git push --dry-run", "git push origin main && echo --dry-run", "npm publish --dry-run && npm publish", "kubectl delete pod x --dry-run; kubectl delete pod y",
                     "terraform apply && terraform plan --dry-run", "git push -- --dry-run", "git push --dry-run --no-dry-run", "bash -c 'git push --dry-run; git push'", "aws s3 rm s3://b && ls --dry-run"):
            self.assertEqual(answer(line), "asked", line)
        self.assertEqual(answer("git push -n && git push -f"), "refused")

    def test_a_hidden_failure_is_no_pass(self):
        for n, (line, fine) in enumerate({"pytest": True, "cd app && pytest && ls": True, "set -eo pipefail; pytest | tail -3; ls": True, "pytest 2>&1 | tail -20": False, "pytest; ls": False, "pytest || true": False, "pytest & ls": False, "echo $(pytest)": False}.items()):
            g = Guard(self.project, {"yours": program(TESTS)}, self.root / f"hidden{n}")
            g.begin()
            (self.project / "a.py").write_text(f"n = {n}\n")
            g.after("touch a.py", 0)
            g.after(line, 0)
            why = g.ending()
            self.assertEqual(not why, fine, line)
            self.assertEqual("Run it by itself" in why, not fine, line)

    def test_files_changed_behind_the_tests_in_the_same_line(self):
        g = self.guard({"yours": program(TESTS)})
        (self.project / "a.py").write_text("1\n")
        g.after("pytest && sed -i s/0/1/ a.py", 0)
        self.assertIn("Run the tests", g.ending())
        (self.project / "a.py").write_text("2\n")
        g.after("sed -i s/1/2/ a.py && pytest", 0)
        self.assertEqual(g.ending(), "")

    def test_the_safety_pack(self):
        g = self.guard({"coding.safety": SAFETY})
        for command, rule in (("rm -rf ~/", "Recursive deletion"), ("rm -r /", "Recursive deletion"), ("git push --mirror", "Force push"), ("git reset --hard", "Uncommitted work"), ("sudo rm x", "Elevated privileges"), ("cat ~/.ssh/config", "Credentials"),
                              ("terraform destroy", "Infrastructure"), ("aws s3api delete-bucket --bucket x", "Cloud accounts"), ("cargo publish", "Publishing"), ("git commit --amend", "History rewriting")):
            self.assertIn(rule, g.before(command)[0], command)
        for command in ("rm -rf build", "git status", "git push --dry-run", "npm test", "git commit -m x", "cargo publish --dry-run", "echo 'rm -rf /'"):
            self.assertEqual(g.before(command)[0], "", command)
        json.dumps(g.decisions())


if __name__ == "__main__":
    unittest.main()
