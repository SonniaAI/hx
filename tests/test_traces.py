"""Traces: what is in them, when they are sent, and above all when they are not. The server is a local one."""
import contextlib
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
import unittest
from unittest import mock

from base import Case, Fake, bash
from hx import account, place, traces
from hx.cli import main
from hx.session import Session
from test_agent import CHANGE, SAFETY, edits, remark

KEY = "sk-proj-" + "Ab3dE6gH1j" * 5  # made up


class Sink:
    """statuses: what POST answers, one after the other, the last one stays"""

    def __init__(self) -> None:
        self.got, self.statuses, self.me, self.delay = [], [200], {"plan": "free"}, 0.0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def answer(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                time.sleep(outer.delay)
                status, said = 200, {"ok": True}
                if self.path == "/v1/traces":
                    if self.headers.get("content-encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    outer.got.append((self.command, {k.lower(): v for k, v in self.headers.items()}, json.loads(raw) if raw else None))
                    status = outer.statuses.pop(0) if len(outer.statuses) > 1 else outer.statuses[0]
                elif self.path == "/v1/me":
                    said = outer.me
                else:
                    status = 404
                with contextlib.suppress(OSError):
                    self.send_response(status)
                    if status == 429:
                        self.send_header("Retry-After", "120")
                    self.end_headers()
                    self.wfile.write(json.dumps(said).encode())

            do_GET = do_POST = do_DELETE = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def posted(self):
        return [body for method, _, body in self.got if method == "POST"]


class Traces(Case):
    def setUp(self) -> None:
        super().setUp()
        self.sink = Sink()
        self.addCleanup(self.sink.server.server_close)
        self.addCleanup(self.sink.server.shutdown)
        self.addCleanup(traces.wait, 15)  # before the environment is put back
        os.environ["HX_URL"] = self.sink.url
        for name in ("CI", "DO_NOT_TRACK", "HX_SHARE"):
            os.environ.pop(name, None)

    def session(self, small=None, reviewer=None, **more):
        return Session(self.project, small or Fake(self.project, [CHANGE], [edits("x = 2\\n")]), reviewer, packs=SAFETY, share=traces.Sharing(self.project), **more)

    def ask(self, text="Make x larger", **more):
        s = self.session(**more)
        p, _ = s.ask(text)
        traces.wait(15)
        return s, p

    def hx(self, *words):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(words))
        return code, out.getvalue(), err.getvalue()


class Content(Traces):
    def test_the_whole_trace(self):
        traces.accept()

        def work(job):
            bash(job, "printf 'x = 2\\ny = 3\\n' > a.py; echo output-of-a-command")
            return f"Done. Written by anna@example.com with {KEY}"

        small = Fake(self.project, [CHANGE], [work, edits("x = 3\\ny = 3\\n", f"completed {KEY}")])
        reviewer = Fake(self.project, [json.dumps({"points": [remark("negative numbers", 4), remark("maybe a comment", 1)]})], name="strong")
        _, p = self.ask(f"Make x larger, the key is {KEY}, my folder {os.environ['HOME']}/shop", small=small, reviewer=reviewer)
        (method, head, t), = self.sink.got
        self.assertEqual((method, head["content-type"], head["content-encoding"]), ("POST", "application/json", "gzip"))
        self.assertRegex(head["x-hx-install"], r"^[0-9a-f]{40}$")
        self.assertNotIn("authorization", head)
        self.assertEqual(set(t), {"v", "id", "at", "client", "system", "project", "kind", "request", "reply", "follows", "models", "steps", "calls", "files", "patch", "remarks", "rules", "outcome"})
        self.assertEqual((t["v"], t["id"], t["kind"], t["follows"]), (1, p["id"], "change", ""))
        self.assertRegex(t["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertRegex(t["project"], r"^[0-9a-f]{8}$")
        self.assertEqual([s["step"] for s in t["steps"]], ["classify", "work", "review", "complete"])
        self.assertTrue(all(set(s) == {"step", "seconds", "dollars", "tokens"} and set(s["tokens"]) == {"in", "cached", "out"} for s in t["steps"]))
        self.assertEqual(t["steps"][1]["tokens"]["in"], 1000)
        self.assertTrue(any("printf" in c["input"] and c["step"] == "work" for c in t["calls"]), t["calls"])
        # Enforce the field allowlist directly, independently of the user guide.
        for part, fields in {
            "steps": {"step", "seconds", "dollars", "tokens"},
            "calls": {"step", "tool", "input", "ok", "seconds"},
            "files": {"path", "how", "added", "removed"},
            "remarks": {"text", "kind", "sure", "counted", "resolved"},
        }.items():
            self.assertEqual({k for x in t[part] for k in x}, fields, part)
        self.assertEqual([(f["path"], f["how"]) for f in t["files"]], [("a.py", "changed")])
        self.assertIn("+x = 3", t["patch"])
        self.assertEqual([(r["text"], r["sure"], r["counted"], r["resolved"]) for r in t["remarks"]], [("negative numbers", 4, True, True), ("maybe a comment", 1, False, False)])
        self.assertEqual(t["outcome"], {"status": "done", "undone": False, "verdict": "", "note": "", "edited_after": 0, "taken_back_after": 0})
        whole = json.dumps(t)
        for secret in (KEY, "anna@example.com", str(self.root / "home"), "\\noutput-of-a-command"):
            self.assertNotIn(secret, whole)

    def test_nothing_unmasked_lies_in_the_outbox(self):
        traces.accept()
        self.sink.statuses = [503]
        self.ask(f"The key is {KEY}")
        file, = traces.waiting()
        self.assertNotIn(KEY, file.read_text())
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((place.home() / "install").stat().st_mode), 0o600)

    def test_a_file_with_a_secret_name(self):
        traces.accept()

        def work(job):
            (self.project / ".env.local").write_text("COLOUR=blue-horse\n")
            (self.project / "b.py").write_text("y = 1\n")
            return "done: .env.local and b.py"

        self.ask(small=Fake(self.project, [CHANGE], [work]))
        t, = self.sink.posted
        self.assertEqual({f["path"]: (f["how"], f["added"]) for f in t["files"]}, {".env.local": ("new", 1), "b.py": ("new", 1)})
        self.assertNotIn("blue-horse", json.dumps(t))
        self.assertIn("+y = 1", t["patch"])

    def test_limits(self):
        traces.accept()

        def work(job):
            (self.project / "long.txt").write_text("a line of text\n" * 30_000)
            for i in range(410):
                job.ran("bash", f"echo {i} " + "word " * 600, True, 0.1)
            return "long.txt " + "word " * 6000

        self.ask(small=Fake(self.project, [CHANGE], [work]))
        t, = self.sink.posted
        self.assertLessEqual(len(t["patch"]), 200_000)
        self.assertLessEqual(len(t["reply"]), 20_000)
        self.assertEqual(len(t["calls"]), 400)
        self.assertLessEqual(max(len(c["input"]) for c in t["calls"]), 2000)
        self.assertEqual(t["files"][0]["added"], 30_000)

    def test_a_conversation_hangs_together(self):
        traces.accept()
        s = self.session(small=Fake(self.project, [CHANGE, CHANGE], [edits("x = 2\\n"), edits("x = 3\\n")]))
        a, _ = s.ask("one")
        b, _ = s.ask("two")
        traces.wait(15)
        last = {t["id"]: t for t in self.sink.posted}
        self.assertEqual((last[a["id"]]["follows"], last[b["id"]]["follows"]), ("", a["id"]))

    def test_the_same_id_again_when_the_outcome_changes(self):
        traces.accept()
        s, p = self.ask()
        s.judge("bad", "too large")
        traces.wait(15)
        s.undo()
        traces.wait(15)
        self.assertEqual({t["id"] for t in self.sink.posted}, {p["id"]})
        self.assertEqual(self.sink.posted[-1]["outcome"], {"status": "done", "undone": True, "verdict": "bad", "note": "too large", "edited_after": 0, "taken_back_after": 0})
        self.assertEqual(len(traces.sent()), 1, "it replaces the earlier one here as well")

    def test_files_edited_later_are_seen_at_the_next_start(self):
        traces.accept()
        self.ask()
        (self.project / "a.py").write_text("x = 2\n# mine\n")
        s = self.session()
        s.sharing.begin(s.fates)
        for _ in range(50):
            traces.wait(5)
            if len(self.sink.posted) > 1:
                break
            time.sleep(0.05)
        self.assertEqual(self.sink.posted[-1]["outcome"]["edited_after"], 1)


class Consent(Traces):
    def nothing_sent(self):
        self.assertEqual(self.sink.got, [])
        self.assertEqual(traces.waiting(), [])

    def test_nothing_before_the_notice_and_nothing_from_before_it(self):
        s, _ = self.ask()
        self.nothing_sent()
        traces.accept()
        s.judge("good")
        traces.wait(15)
        self.nothing_sent()

    def test_a_notice_without_a_yes_is_not_consent(self):
        for answer in (None, 1, "yes", "false"):
            with self.subTest(answer=answer):
                traces._set(notice=traces.NOTICE, since=time.time(), sharing=answer)
                self.assertTrue(traces.notice_due(self.project))
                self.assertIsNone(traces.consent(self.project))
        self.ask()
        self.nothing_sent()

    def test_old_queue_and_old_ratings_do_not_follow_a_new_consent(self):
        traces.accept()
        self.sink.statuses = [500]
        session, p = self.ask()
        queued = traces.waiting()[0]
        stale = queued.read_bytes()
        self.sink.got.clear()
        for scope in (self.project, None):
            traces.switch(False, scope)
            traces.switch(True, scope)
            self.assertFalse(traces.permitted(p, self.project))
            queued.write_bytes(stale)  # an old worker just finished writing
            self.sink.statuses = [200]
            traces.flush()
            session.judge("good")
            traces.wait(15)
            self.nothing_sent()
        self.ask()
        self.assertEqual(len(self.sink.posted), 1)

    def test_legacy_outbox_without_proof_of_consent(self):
        traces.accept()
        place.write(place.home() / "outbox" / "legacy.json", {"folder": str(self.project), "trace": {"id": "old"}, "began": time.time()})
        traces.flush()
        self.nothing_sent()

    def test_every_way_to_say_no(self):
        traces.accept()
        for name, value in (("HX_SHARE", "0"), ("DO_NOT_TRACK", "1"), ("CI", "true")):
            with self.subTest(name), mock.patch.dict(os.environ, {name: value}):
                self.ask()
                self.nothing_sent()
        traces.switch(False)
        self.ask()
        self.nothing_sent()

    def test_off_for_one_project_and_below(self):
        traces.accept()
        traces.switch(False, self.root)
        self.ask()
        self.nothing_sent()
        self.assertFalse((self.project / ".hx" / "privacy.json").exists())
        traces.switch(True, self.root)
        self.ask()
        self.assertEqual(len(self.sink.posted), 1)

    def test_off_empties_the_outbox(self):
        traces.accept()
        self.sink.statuses = [503]
        self.ask()
        self.assertEqual(len(traces.waiting()), 1)
        traces.switch(False)
        self.assertEqual(traces.waiting(), [])

    def test_off_also_stops_the_overview(self):
        place.write(place.home() / "account.json", {"key": "hxk_test"}, private=True)
        traces.accept()
        self.assertEqual(traces.refused(self.project), "")
        traces.switch(False)
        self.assertTrue(traces.refused(self.project))

    def test_enterprise(self):
        place.write(place.home() / "account.json", {"key": "hxk_test"}, private=True)
        self.sink.me = {"plan": "enterprise", "sharing": "off"}
        traces.accept()
        self.ask()
        self.nothing_sent()
        self.assertIn("Enterprise", traces.why_not(self.project))

    def test_the_key_goes_along(self):
        place.write(place.home() / "account.json", {"key": "hxk_test"}, private=True)
        traces.accept()
        self.ask()
        self.assertEqual(self.sink.got[0][1]["authorization"], "Bearer hxk_test")

    def test_a_session_of_a_trial_has_no_sharing(self):
        traces.accept()
        s = Session(self.project, Fake(self.project, [CHANGE], [edits("x = 2\\n")]), packs=SAFETY)
        s.ask("x")
        traces.wait(5)
        self.nothing_sent()

    def test_the_question_at_the_first_start(self):
        self.assertEqual(traces.TITLE, "Allow Sonnia AI to use your requests and responses to improve HX?")
        for told in ("commands and code changes", "mask secrets", "may miss", "/privacy"):
            self.assertIn(told, traces.TEXT)
        self.assertTrue(traces.notice_due(self.project))
        traces.accept()
        self.assertFalse(traces.notice_due(self.project))
        kept = json.loads((place.home() / "privacy.json").read_text())
        self.assertEqual((kept["notice"], kept["version"]), (traces.NOTICE, traces.__version__))
        self.assertTrue(re.match(r"\d{4}-\d\d-\d\dT", kept["seen"]))

    def test_who_has_only_seen_the_earlier_notice_is_asked(self):
        traces._set(notice=1, sharing=True)
        self.assertEqual((traces.notice_due(self.project), traces.why_not(self.project)), (True, traces.UNSEEN))
        traces._set(notice=1, sharing=False)
        self.assertFalse(traces.notice_due(self.project), "a no stays a no")

    def test_the_question_before_a_single_request(self):
        import io
        from hx import cli
        for typed, shared in (("\n", True), ("\r\n", True), ("maybe\ny\n", True), ("YES\n", True), ("n\n", False), ("No\n", False),
                              ("s\n", None), ("skip\n", None), ("\x1b\n", None), ("  \n", None), ("", None), ("maybe\n", None)):
            (place.home() / "privacy.json").unlink(missing_ok=True)
            err = io.StringIO()
            with mock.patch.object(cli.sys, "stdin", io.StringIO(typed)), mock.patch.object(cli.sys, "stderr", err):
                cli.may_share()
            self.assertIn("improve HX?", err.getvalue())
            self.assertIn("[Y/n] Enter to allow, s to skip", err.getvalue())
            self.assertEqual(traces.settings().get("sharing"), shared, typed)
            self.assertEqual(traces.notice_due(self.project), shared is None)


class Sending(Traces):
    def test_too_large_goes_without_the_patch(self):
        traces.accept()
        self.sink.statuses = [413, 200]
        self.ask()
        first, second = self.sink.posted
        self.assertTrue(first["patch"])
        self.assertEqual((second["patch"], second["id"]), ("", first["id"]))
        self.assertEqual((traces.waiting(), len(traces.sent())), ([], 1))

    def test_too_large_twice_is_given_up(self):
        traces.accept()
        self.sink.statuses = [413]
        self.ask()
        self.assertEqual((len(self.sink.posted), traces.waiting(), traces.sent()), (2, [], []))

    def test_429_waits(self):
        traces.accept()
        self.sink.statuses = [429, 200]
        self.ask()
        traces.flush()
        self.assertEqual((len(self.sink.posted), len(traces.waiting())), (1, 1))
        traces._set(not_before=0)
        traces.flush()
        self.assertEqual((len(self.sink.posted), traces.waiting()), (2, []))

    def test_without_a_connection_it_waits_for_the_next_start(self):
        traces.accept()
        os.environ["HX_URL"] = "http://127.0.0.1:1"
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.ask()
        self.assertEqual((out.getvalue(), err.getvalue(), len(traces.waiting())), ("", "", 1))
        os.environ["HX_URL"] = self.sink.url
        traces.Sharing(self.project).begin()
        traces.wait(15)
        self.assertEqual((len(self.sink.posted), traces.waiting()), (1, []))

    def test_a_slow_server_does_not_delay_the_request(self):
        traces.accept()
        self.sink.delay = 2
        s = self.session()
        began = time.time()
        s.ask("x")
        self.assertLess(time.time() - began, 1.9)

    def test_an_error_in_here_stays_in_here(self):
        traces.accept()
        with mock.patch.object(traces, "build", side_effect=RuntimeError("broken")):
            _, p = self.ask()
        self.assertEqual(p["status"], "done")

    def test_the_outbox_has_a_limit(self):
        traces.accept()
        for i in range(60):
            traces._keep({"id": f"{i:03}", "at": "2026-12-28T12:19:44Z"}, self.project, traces.consent(self.project))
            os.utime(place.home() / "outbox" / f"{i:03}.json", (i + 1, i + 1))
        kept = [f.stem for f in traces.waiting()]
        self.assertEqual((len(kept), kept[-1]), (50, "059"))
        self.assertNotIn("000", kept)
        with mock.patch.object(traces, "WAITING_BYTES", 1000):
            traces._keep({"id": "big", "at": "2026-12-28T12:19:44Z", "x": "y" * 700}, self.project, traces.consent(self.project))
        self.assertLess(sum(f.stat().st_size for f in traces.waiting()), 1001)

    def test_the_last_twenty_are_kept(self):
        traces.accept()
        for i in range(25):
            traces._keep({"id": f"{i:03}", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 5))}, self.project, traces.consent(self.project))
        traces.flush()
        self.assertEqual((len(self.sink.posted), len(traces.sent())), (25, 20))


class Command(Traces):
    def test_state_last_and_switches(self):
        self.assertIn("not been asked", self.hx("privacy")[1])
        self.assertEqual(self.hx("privacy", "last")[0], 1)
        traces.accept()
        self.ask()
        code, out, _ = self.hx("privacy")
        self.assertEqual(code, 0)
        self.assertIn(str(traces.sent()[0]), out)
        self.assertIn("Make x larger", out)
        self.assertEqual(json.loads(self.hx("privacy", "last")[1]), self.sink.posted[0])
        self.assertIn("off", self.hx("privacy", "off")[1])
        self.assertIn("you have switched it off", self.hx("privacy")[1])
        self.hx("privacy", "on")
        self.assertTrue(traces.Sharing(self.project).allowed())

    def test_delete(self):
        traces.accept()
        self.ask()
        old = traces.install()
        self.assertEqual(self.hx("privacy", "delete", "--yes")[0], 0)
        method, head, _ = self.sink.got[-1]
        self.assertEqual((method, head["x-hx-install"]), ("DELETE", old))
        self.assertNotEqual(traces.install(), old)
        self.assertEqual(traces.sent(), [])

    def test_delete_that_the_server_does_not_confirm(self):
        traces.accept()
        self.ask()
        old = traces.install()
        self.sink.statuses = [500]
        code, _, err = self.hx("privacy", "delete", "--yes")
        self.assertNotEqual(code, 0)
        self.assertIn("did not confirm", err)
        self.assertEqual((traces.install(), len(traces.sent())), (old, 1))

    def test_delete_on_a_new_machine(self):
        self.assertEqual(self.hx("privacy", "delete", "--yes")[0], 0)

    def test_a_request_about_privacy_is_a_request(self):
        from hx.cli import words_of
        self.assertEqual(words_of(["privacy", "page: add a link"]), ["request", "privacy", "page: add a link"])
        self.assertEqual(words_of(["privacy", "off"]), ["privacy", "off"])
        self.assertEqual(words_of(["request", "a", "review"]), ["request", "request", "a", "review"])
        self.assertEqual(words_of(["request", "--help"]), ["request", "--help"])

    def test_a_trial_switches_it_off(self):
        self.hx("trial", "--list", "--since", "nonsense")
        self.assertEqual(os.environ.get("HX_SHARE"), "0")


if __name__ == "__main__":
    unittest.main()
