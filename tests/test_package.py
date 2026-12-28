import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

from hx.words import text

HERE = Path(__file__).resolve().parent.parent


class Package(unittest.TestCase):
    def test_every_text_is_there(self):
        used = {m for p in (HERE / "hx").glob("*.py") for m in re.findall(r"""\btext\(["'](\w+)["']\)""", p.read_text(encoding="utf-8"))} | {"explain", "names", "trials"}
        self.assertEqual({p.stem for p in (HERE / "hx" / "texts").glob("*.md")}, used)
        for name in used:
            self.assertGreater(len(text(name)), 100)

    def test_it_starts_and_needs_nothing_for_that(self):
        done = subprocess.run([sys.executable, "-m", "hx", "--help"], capture_output=True, text=True, env=os.environ | {"PYTHONPATH": str(HERE)})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("hx guard on", done.stdout)

    def test_the_rules_language_in_the_docs_is_the_one_in_the_texts(self):
        self.assertEqual((HERE / "docs" / "rules.md").read_text(encoding="utf-8").strip(), text("rules"))

    def test_links_in_the_docs(self):
        for p in [HERE / "README.md", *(HERE / "docs").glob("*.md")]:
            for target in re.findall(r"\]\((?!https?:|#|mailto:)([^)#]+)", p.read_text(encoding="utf-8")):
                self.assertTrue((p.parent / target).exists(), f"{p.name}: {target}")


if __name__ == "__main__":
    unittest.main()
