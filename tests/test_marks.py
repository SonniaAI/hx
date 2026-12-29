import os
import subprocess

from base import Case, git
from hx.marks import Marks, NoMark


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
