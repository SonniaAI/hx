import os
import subprocess

from base import Case, git
from hx.marks import UNREADABLE, Marks, NoMark


class Undo(Case):
    """after a change and its undo, the folder is as the user left it"""

    def there_and_back(self, change):
        m = Marks(self.project, self.root / "request")
        start = m.take()
        change()
        changes = m.changed(start, m.take())
        m.put_back(start, changes, self.root / "undone")
        return [name for _, name in changes]

    def test_an_ignored_file_is_not_deleted_when_the_rules_of_git_change(self):
        (self.project / ".gitignore").write_text(".env\nsecret/\n")
        (self.project / ".env").write_text("KEY=1\n")
        (self.project / "secret").mkdir()
        (self.project / "secret" / "k").write_text("1")
        self.assertEqual(self.there_and_back(lambda: (self.project / ".gitignore").write_text("build/\n")), [".gitignore"])
        self.assertEqual(((self.project / ".env").read_text(), (self.project / "secret" / "k").read_text()), ("KEY=1\n", "1"))

    def test_a_new_file_in_an_empty_directory_is_not_an_old_ignored_file(self):
        (self.project / "lib").mkdir()
        self.assertEqual(self.there_and_back(lambda: (self.project / "lib/added.txt").write_text("new")), ["lib/added.txt"])
        self.assertFalse((self.project / "lib/added.txt").exists())

    def test_mixed_directory_keeps_only_the_ignored_paths_out_of_undo(self):
        folder = self.project / "a folder"
        (folder / "generated").mkdir(parents=True)
        (folder / "generated/old").write_text("user data")
        (folder / "local.cfg").write_text("user settings")
        ignore = self.project / ".gitignore"
        ignore.write_text("local.cfg\ngenerated/\n")

        def edit():
            ignore.write_text("")
            (folder / "new.py").write_text("new code")

        self.assertEqual(self.there_and_back(edit), [".gitignore", "a folder/new.py"])
        self.assertFalse((folder / "new.py").exists())
        self.assertEqual((folder / "local.cfg").read_text(), "user settings")
        self.assertEqual((folder / "generated/old").read_text(), "user data")

    def test_unreadable_sibling_does_not_hide_a_new_file(self):
        folder = self.project / "lib"
        folder.mkdir()
        old = folder / "private"
        old.write_text("old")
        old.chmod(0)
        if os.access(old, os.R_OK):
            self.skipTest("root can read everything")

        def edit():
            old.chmod(0o600)
            (folder / "new.py").write_text("new code")

        self.assertEqual(self.there_and_back(edit), ["lib/new.py"])
        self.assertEqual(old.read_text(), "old")
        self.assertFalse((folder / "new.py").exists())

    def test_line_ends_come_back_as_they_were(self):
        (self.project / ".gitattributes").write_text("* text=auto\n*.bat text eol=crlf\n")
        (self.project / "a.txt").write_bytes(b"a\r\nb\r\n")
        (self.project / "b.bat").write_bytes(b"a\nb\n")
        self.there_and_back(lambda: [(self.project / n).write_bytes(b"other\n") for n in ("a.txt", "b.bat")])
        self.assertEqual(((self.project / "a.txt").read_bytes(), (self.project / "b.bat").read_bytes()), (b"a\r\nb\r\n", b"a\nb\n"))

    def test_a_file_that_became_a_folder(self):
        def change():
            (self.project / "a.py").unlink()
            (self.project / "a.py").mkdir()
            (self.project / "a.py" / "b").write_text("1")
        self.there_and_back(change)
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")

    def test_nothing_is_lost_in_a_folder_that_stands_in_the_way(self):
        m = Marks(self.project, self.root / "request")
        start = m.take()
        (self.project / "a.py").unlink()
        (self.project / "a.py").mkdir()
        changes = m.changed(start, m.take())
        (self.project / "a.py" / "mine").write_text("1")
        with self.assertRaises(NoMark):
            m.put_back(start, changes)
        self.assertTrue((self.project / "a.py" / "mine").exists())

    def test_a_private_file_stays_private(self):
        (self.project / "a.py").chmod(0o600)
        self.there_and_back(lambda: (self.project / "a.py").write_text("x = 2\n"))
        self.assertEqual((self.project / "a.py").stat().st_mode & 0o777, 0o600)

    def test_what_git_cannot_read_stops_nothing(self):
        subprocess.run(["git", "init", "-q", str(self.project / "sub")], capture_output=True)
        (self.project / "sub" / "x").write_text("1")
        (self.project / "no").write_text("1")
        (self.project / "no").chmod(0)
        if os.access(self.project / "no", os.R_OK):
            self.skipTest("root can read everything")
        self.assertEqual(self.there_and_back(lambda: [(self.project / "a.py").write_text("x = 2\n"), (self.project / "no").chmod(0o644), (self.project / "new").write_text("")]), ["a.py", "new"])
        self.assertEqual(((self.project / "a.py").read_text(), (self.project / "no").read_text(), (self.project / "new").exists()), ("x = 1\n", "1", False))

    def test_what_newer_versions_of_git_say_about_a_repository_inside_is_no_error(self):
        said = """warning: adding embedded git repository: lib
hint: You've added another git repository inside your current repository.
hint: Clones of the outer repository will not contain the contents of
hint: the embedded repository and will not know how to obtain it.
hint:
hint: \tgit rm --cached lib
hint:
error: 'unborn/' does not have a commit checked out
error: unable to index file 'unborn/'"""
        self.assertEqual([line for line in said.splitlines() if not UNREADABLE.search(line)], [])

    def test_changes_in_a_repository_inside_are_seen_and_undone(self):
        for name in ("lib", "lib/deep", "unborn", "empty"):
            (self.project / name).mkdir()
            git(self.project / name, "init", "-q")
        for name in ("lib", "lib/deep", "unborn"):
            (self.project / name / "x").write_text("1")
        for name in ("lib/deep", "lib"):
            git(self.project / name, "add", "x")
            git(self.project / name, "commit", "-qm", "x")
        before = git(self.project / "lib", "status", "--short")

        def change():
            for name in ("lib", "lib/deep", "unborn"):
                (self.project / name / "x").write_text("2")
            (self.project / "lib" / "new").write_text("1")
        self.assertEqual(sorted(self.there_and_back(change)), ["lib/deep/x", "lib/new", "lib/x", "unborn/x"])
        self.assertEqual([(self.project / n / "x").read_text() for n in ("lib", "lib/deep", "unborn")], ["1", "1", "1"])
        self.assertEqual(git(self.project / "lib", "status", "--short"), before)
        self.assertEqual(self.there_and_back(lambda: None), [])
