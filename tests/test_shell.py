import unittest

from hx.shell import read


class Shell(unittest.TestCase):
    def runs(self, command: str, *wanted: str) -> None:
        got = read(command, "/work/project").runs
        for w in wanted:
            self.assertIn(w, got, command)

    def test_plain(self):
        self.runs("git push origin main --force", "git", "git push", "git push origin", "git push --force")
        self.runs("rm -rf build dist", "rm -r", "rm -f", "rm -r build", "rm -r dist")
        self.runs("cd x && sudo -u bob git -C /tmp/a push -f", "sudo", "git push", "git push -f")
        self.runs("A=1 env B=2 timeout 10 pytest -q | tail -3", "pytest", "tail")
        self.runs("kubectl -n prod delete pod x", "kubectl delete", "kubectl delete pod")
        self.runs("for f in *; do rm -r \"$f\"; done; if true; then npm publish; fi", "rm -r", "npm publish")
        self.runs("find . -name '*.o' | xargs -n1 rm -f", "find", "rm -f")

    def test_commands_inside_commands(self):
        self.runs("bash -c 'npm publish'", "npm publish")
        self.runs("sh -lc \"git push\"", "git push")
        self.runs("echo $(git push) `git stash drop`", "git push", "git stash drop")
        self.runs('echo "now: $(git push)"', "git push")
        self.runs("bash <<EOF\ngit push --force\nEOF\necho done", "git push --force", "echo done")
        self.runs("eval 'git push'", "git push")

    def test_text_is_no_command(self):
        for command in ("echo 'git push'", "git commit -m 'x; git push'", "cat > a.sh <<'EOF'\ngit push\nEOF", "ls # git push", "grep 'git push' README.md"):
            self.assertNotIn("git push", read(command).runs, command)

    def test_an_option_belongs_to_its_command(self):
        self.assertNotIn("git push -f", read("git push; rm -f x").runs)

    def test_names(self):
        import os
        home = os.path.expanduser("~")
        got = read(f"cat /work/project/src/a.py {home}/.ssh/id_rsa $HOME/.aws/credentials ./b.txt /etc/passwd > out.txt 2>&1", "/work/project").names
        self.assertEqual(set(got), {"src/a.py", "~/.ssh/id_rsa", "~/.aws/credentials", "b.txt", "/etc/passwd", "out.txt"})

    def test_strange_texts_do_not_break_it(self):
        for command in ("", "'", '"$(', "<<", "cat <<EOF", "a\\", "((1+2))", "$(", "`", "> ", "2>", "<<<x", "a && && b", "\n\n", "case x in y) z;; esac", "echo $((1 + 2))", "é ü 日本 | 语"):
            read(command)


if __name__ == "__main__":
    unittest.main()
