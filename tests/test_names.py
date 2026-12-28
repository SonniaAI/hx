"""The name of the library that runs the built-in engine stands in NOTICE and pyproject.toml, and nobody who uses HX reads it anywhere else."""
import ast
import contextlib
import io
from pathlib import Path
import re
import unittest
from unittest import mock

from freehand import ui
import freehand

from hx import cli, engine_cli, terminal
from hx.voice import ours
from test_agent import CHANGE
from test_terminal import Interface

HERE = Path(__file__).resolve().parent.parent
NAME = re.compile(r"free[\s_-]?hand", re.I)
KEYS = {"freehand", ".freehand", "FREEHAND_", "FREEHAND_HOME", "FREEHAND_NO_UPDATE_CHECK", "of_freehand", r"(^|/)\.(hx|claude|codex|freehand|gemini|agents?|muse)(/|$)"}  # names in programs and settings, never shown


def literals(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)}
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


class Texts(unittest.TestCase):
    def test_documents_and_texts(self):
        for p in [HERE / "README.md", HERE / "install.sh", *(HERE / "docs").glob("*.md"), *(HERE / "hx" / "texts").glob("*"), *(HERE / "hx" / "skills").rglob("*.md")]:
            self.assertIsNone(NAME.search(p.read_text(encoding="utf-8")), p)

    def test_our_strings(self):
        for p in (HERE / "hx").glob("*.py"):
            for line, s in literals(p):
                self.assertFalse(NAME.search(s) and s not in KEYS, f"{p.name}:{line}: {s[:100]!r}")

    def test_every_string_of_the_library_comes_out_without_it(self):
        for p in Path(freehand.__file__).parent.rglob("*.py"):
            for line, s in literals(p):
                self.assertIsNone(NAME.search(ours(s)), f"{p.name}:{line}: {s[:100]!r}")

    def test_no_dashes_and_no_secrets_of_the_compiler(self):
        for p in [HERE / "README.md", *(HERE / "docs").glob("*.md")]:
            s = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"—|\b(clingo|fastlas|answer set)\b|hx guard", s, re.I), p)


class CommandLine(Interface):
    def test_help_and_simple_commands(self):
        for argv in ["help"], ["help", "all"], ["--help"], ["setup", "--help"], ["setup"], ["login", "--help"], ["rules", "--help"], ["rules"], ["trial", "--help"], ["privacy", "--help"], ["privacy"], ["gateway", "--help"], ["hooks", "status"], ["guard", "status"], ["request", "--help"], ["--version"], ["account"], ["engine", "--help"], ["engine", "mcp", "--help"], ["engine", "skills"], ["engine", "models"]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), contextlib.suppress(SystemExit):
                cli.main(argv)
            self.shown(" ".join(argv), out.getvalue())

    def shown(self, where, text):
        for own in {str(self.root), str(self.root.resolve())}:
            text = text.replace(own, "")
        m = NAME.search(text)
        self.assertIsNone(m, f"{where}: …{text[max(0, m.start() - 100):m.end() + 60] if m else ''}")


class Screens(CommandLine):
    test_help_and_simple_commands = None

    def test_screens_and_dialogues(self):
        self.open(CHANGE, "Made it two.")
        self.say("Please make x two in the file a.py")
        seen = []

        def plain(x):
            c = io.StringIO()
            terminal.Console(file=c, width=200).print(x) if not isinstance(x, str) else c.write(x)
            return c.getvalue()

        def flat(x):
            return "\n".join(map(flat, x)) if isinstance(x, (list, tuple)) else plain(x) if x is not None else ""

        commands = sorted({*self.app.menu_commands([]), "/login", "/logout", "/mcp", "/skills", "/status", "/usage", "/context", "/theme", "/model", "/effort", "/resume", "/export", "/diff", "/copy", "/rename x", "/vim", "/mouse", "/thinking", "/add-dir", "/remove-dir", "/fork", "/branch", "/app", "/nonsense", "/login nobody", "/mcp add", "/skills x"} - {"/exit", "/quit", "/new", "/clear", "/trial"})
        reached = 0
        for command in commands:
            for way in range(12):
                calls = []

                def select(app, title, rows, *a, **k):
                    calls.append(len(rows))
                    seen.append((command, flat([title, *rows, *[x for x in (*a, *k.values()) if isinstance(x, str)]])))
                    return way if len(calls) == 1 and way < len(rows) else None

                def asked(app, title, subtitle="", *a, **k):
                    seen.append((command, flat([title, subtitle])))

                def wait(app, label, work, tail=None):
                    seen.append((command, label))
                    return False, None
                with mock.patch.object(ui.Interactive, "select", select), mock.patch.object(ui.Interactive, "secret", asked), mock.patch.object(ui.Interactive, "ask", asked), mock.patch.object(ui.Interactive, "wait", wait), \
                        mock.patch("webbrowser.open"), mock.patch("freehand.tui.copy_to_clipboard"), mock.patch("freehand.snapshots.Snapshots.checkpoint", return_value=None), mock.patch("subprocess.Popen", side_effect=OSError("not in a test")):
                    try:
                        seen.append((command, self.say(command)))
                    except OSError:
                        pass
                reached += bool(calls)
                if not calls or way + 1 >= calls[0]:
                    break
        self.assertGreater(reached, 5)
        for command, text in seen:
            self.shown(command, text)
        self.shown("menu", flat([f"{a} {b}" for a, b in self.app.menu_commands([]).items()]))
        self.shown("all", self.app.c.file.getvalue())


del Interface, engine_cli
if __name__ == "__main__":
    unittest.main()
