"""A project stores the link, not the other file. Don't imply that undo can restore both."""
import json
from unittest import mock

from base import Case, Fake, bash
from hx import traces
from hx.marks import Marks, NoMark
from hx.session import Session, report
from test_agent import SAFETY, edits, form


class Linked(Case):
    def setUp(self):
        super().setUp()
        self.other = self.root / "other"
        self.other.mkdir()
        self.outside = self.other / "only-elsewhere.txt"
        self.outside.write_text("outside-before\n")
        self.link = self.project / "config.ini"
        self.link.symlink_to(self.outside)
        (self.project / "shared").symlink_to("../other", target_is_directory=True)

    def run_command(self, command):
        def act(job):
            bash(job, command)
            return "Done. I created added.txt if needed."
        self.s = Session(self.project, Fake(self.project, acts=[act]), packs=SAFETY)
        self.p, done = self.s.ask("Update the configuration", "change")
        return "\n".join(report(self.p, done))

    def test_mixed_edit_reports_only_local_names_and_undo_leaves_the_target_alone(self):
        shown = self.run_command("echo two > config.ini; echo two > a.py")
        self.assertEqual(self.p["files"], ["a.py"])
        self.assertIn("config.ini", shown)
        self.assertIn("outside the project", shown)
        self.assertIn("undo", shown.lower())
        for data in (shown, json.dumps(self.p.state()), json.dumps(self.p.data), json.dumps(traces.build(self.p, self.project)), (self.p.at / "change.diff").read_text()):
            self.assertNotIn("only-elsewhere", data)
            self.assertNotIn("outside-before", data)
        self.assertNotIn("config.ini", (self.p.at / "change.diff").read_text())
        self.assertNotIn("linked", traces.build(self.p, self.project))
        self.assertEqual(self.s.undo(), (["a.py"], []))
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")
        self.assertEqual(self.outside.read_text(), "two\n")
        self.assertEqual([x.name for x in (self.p.at / "undone").rglob("*")], ["a.py"])

    def test_only_the_target_changed_not_the_previous_request(self):
        s = Session(self.project, Fake(self.project, acts=[edits("two"), lambda job: bash(job, "echo abc > config.ini") or "Done."]), packs=SAFETY)
        s.ask("Make x two", "change")
        p, _ = s.ask("Change the setting", "change")
        self.assertFalse(p["files"])
        with self.assertRaisesRegex(NoMark, "config.ini"):
            s.undo()
        self.assertEqual((self.project / "a.py").read_text(), "two")
        self.assertEqual(self.outside.read_text(), "abc\n")

    def test_a_file_under_a_linked_directory(self):
        self.assertIn("shared/box one", self.run_command("cd shared && echo three > 'box one'"))
        self.assertEqual((self.other / "box one").read_text(), "three\n")
        self.assertFalse(self.p["files"])

    def test_removing_a_file_in_a_linked_directory(self):
        (self.other / "old.ini").write_text("old")
        self.assertIn("shared/old.ini", self.run_command("rm shared/old.ini"))
        self.assertFalse((self.other / "old.ini").exists())

    def test_dangling_then_created(self):
        self.outside.unlink()
        self.assertIn("config.ini", self.run_command("echo abc > config.ini"))

    def test_named_link_in_a_script_and_a_chain(self):
        (self.project / "setting").symlink_to("config.ini")
        self.assertIn("setting", self.run_command('python3 -c "open(\'setting\', \'w\').write(\'new\')"'))
        self.assertEqual(self.outside.read_text(), "new")

    def test_named_child_of_a_directory_in_a_script(self):
        line = "python3 -c \"open('shared/file name', 'w').write('two')\""
        self.assertIn("shared/file name", self.run_command(line))
        self.assertEqual((self.other / "file name").read_text(), "two")

    def test_not_a_content_reader_or_a_directory_scan(self):
        from pathlib import Path
        old_open, old_stat = Path.open, Path.stat
        unused = self.root / "not-in-this-command"
        (self.project / "other-link").symlink_to(unused)
        def safe_open(path, *args, **kwargs):
            if path in (self.link, self.outside) or self.other in path.parents:
                self.fail("the observer must not open target files")
            return old_open(path, *args, **kwargs)
        def safe_stat(path, *args, **kwargs):
            if path == unused:
                self.fail("no probes of unrelated targets")
            return old_stat(path, *args, **kwargs)
        with mock.patch.object(Path, "open", safe_open), mock.patch.object(Path, "stat", safe_stat):
            self.assertIn("config.ini", self.run_command("echo value > config.ini"))

    def test_internal_target_is_part_of_the_snapshot(self):
        (self.project / "local").symlink_to("a.py")
        self.assertNotIn("outside the project", self.run_command("echo two > local"))
        self.assertEqual(self.s.undo(), (["a.py"], []))
        self.assertEqual((self.project / "local").read_text(), "x = 1\n")

    def test_reads_missing_files_and_loops_do_not_report_a_write(self):
        (self.project / "loop").symlink_to("loop")
        (self.project / "missing").symlink_to("../other/absent")
        self.assertNotIn("outside the project", self.run_command("cat config.ini loop missing; echo two > a.py"))
        self.assertEqual(self.p["files"], ["a.py"])

    def test_replacing_the_link_does_not_change_the_target(self):
        self.assertNotIn("outside the project", self.run_command("rm config.ini; echo two > config.ini"))
        self.assertEqual(self.outside.read_text(), "outside-before\n")
        self.assertEqual(self.p["files"], ["config.ini"])

    def test_an_interrupted_request_keeps_the_warning(self):
        def stop(job):
            bash(job, "echo two > config.ini")
            raise KeyboardInterrupt()
        s = Session(self.project, Fake(self.project, acts=[stop]), packs=SAFETY)
        with self.assertRaises(KeyboardInterrupt):
            s.ask("Make it two", "change")
        with self.assertRaisesRegex(NoMark, "config.ini"):
            s.undo()

    def test_the_jobs_own_check_counts(self):
        check = form(("setting", "met", "echo two > config.ini; echo verified", "verified"))
        s = Session(self.project, Fake(self.project, acts=[check]), packs=SAFETY)
        p, done = s.ask("Check the setting", "job")
        self.assertIn("config.ini", "\n".join(report(p, done)))
        self.assertEqual(self.outside.read_text(), "two\n")

    def test_redirected_parent_never_restores_outside_even_with_force(self):
        (self.project / "lib").mkdir()
        (self.project / "lib/keep").write_text("existing")
        (self.other / "added.txt").write_text("not ours")
        self.run_command("echo new > lib/added.txt; echo two > a.py")
        self.assertIn("lib/added.txt", self.p["files"])
        (self.project / "lib").rename(self.project / "local")
        (self.project / "lib").symlink_to(self.other, target_is_directory=True)
        try:
            with self.assertRaises(NoMark):
                self.s.undo(True)
        finally:
            self.assertTrue((self.other / "added.txt").exists(), "a forced undo deleted an unrelated file")
            self.assertEqual((self.other / "added.txt").read_text(), "not ours")
        self.assertEqual((self.project / "a.py").read_text(), "two\n", "preflight before any restore")

    def test_backups_do_not_replace_or_read_an_existing_link(self):
        self.run_command("echo two > a.py")
        keep = self.p.at / "undone"
        keep.mkdir()
        (keep / "a.py").symlink_to(self.outside)
        self.assertEqual(self.s.undo(), (["a.py"], []))
        self.assertTrue((keep / "a.py").is_symlink())
        self.assertEqual((keep / "a.py.2").read_text(), "two\n")
        self.assertEqual(self.outside.read_text(), "outside-before\n")

    def test_a_new_link_in_a_previous_command(self):
        def edit(job):
            bash(job, "ln -s ../other/only-elsewhere.txt copy.ini")
            bash(job, "echo two > copy.ini")
            return "Done. Created copy.ini."
        s = Session(self.project, Fake(self.project, acts=[edit]), packs=SAFETY)
        p, done = s.ask("Make this setting available", "change")
        self.assertIn("outside the project", "\n".join(report(p, done)))
        self.assertEqual(s.undo(), (["copy.ini"], []))
        self.assertFalse((self.project / "copy.ini").is_symlink())
        self.assertEqual(self.outside.read_text(), "two\n")

    def test_a_link_replacing_a_directory_can_itself_be_reverted(self):
        m = Marks(self.project, self.root / "history")
        start = m.take()
        (self.project / "migrations/1.sql").unlink()
        (self.project / "migrations").rmdir()
        (self.project / "migrations").symlink_to(self.other, target_is_directory=True)
        (self.other / "1.sql").write_text("not ours")
        m.put_back(start, m.changed(start, m.take()))
        self.assertEqual((self.project / "migrations/1.sql").read_text(), "create table a;\n")
        self.assertEqual((self.other / "1.sql").read_text(), "not ours")
