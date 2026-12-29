from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import time
import unittest
from unittest import mock

from base import Case, Fake, bash
from hx import account, place, traces
from hx.account import AccountError
from hx.session import Session
from test_agent import CHANGE, SAFETY

PROGRAM = {"language": 1, "pack": "yours", "things": [], "strata": [], "locks": []}


class Server:
    """answers: (method, path) -> [a dictionary or (status, dictionary), ...], the last one stays"""

    def __init__(self, answers) -> None:
        self.answers, self.asked = answers, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size)
                outer.asked.append((self.command, self.path, body.decode(), self.headers.get("Authorization")))
                got = outer.answers.get((self.command, self.path), [(404, {"error": "not there"})])
                x = got.pop(0) if len(got) > 1 else got[0]
                status, x = x if isinstance(x, tuple) else (200, x)
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "http://127.0.0.1:1/")
                self.end_headers()
                self.wfile.write(json.dumps(x).encode())

            do_GET = do_POST = do_PUT = do_DELETE = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class Accounts(Case):
    def server(self, answers) -> Server:
        s = Server(answers)
        self.addCleanup(s.server.server_close)
        self.addCleanup(s.server.shutdown)
        os.environ["HX_URL"] = s.url
        return s

    def signed_in(self, **more) -> None:
        place.write(place.home() / "account.json", {"key": "hxk_test", **more}, private=True)

    def test_connecting(self):
        s = self.server({("POST", "/v1/connect"): [{"code": "ABCD-EFGH", "token": "t", "url": "https://hx.example/app/connect?code=ABCD-EFGH", "wait": 1, "until": 60}],
                         ("POST", "/v1/connect/key"): [(202, {"waiting": True}), {"key": "hxk_new", "email": "a@example.org", "plan": "pro"}], ("GET", "/v1/rules"): [{"packs": [{"name": "yours", "program": PROGRAM}], "plan": "pro"}]})
        opened, said = [], []
        account.connect(said.append, opened.append)
        self.assertEqual(opened, ["https://hx.example/app/connect?code=ABCD-EFGH"])
        self.assertIn("ABCD-EFGH", said[0])
        path = place.home() / "account.json"
        self.assertEqual((place.read(path)["key"], oct(path.stat().st_mode)[-3:]), ("hxk_new", "600"))
        self.assertEqual(s.asked[-1][3], "Bearer hxk_new")
        self.assertEqual(list(account.packs([], True)), ["coding.safety", "yours"])

    def test_without_an_account_nothing_is_sent(self):
        s = self.server({})
        account.fresh(print)
        session = Session(self.project, Fake(self.project, [CHANGE], [lambda job: "ok"]), packs=account.packs([], True))
        session.ask("x")
        self.assertEqual(s.asked, [])

    def test_what_is_sent_holds_no_text_and_no_names(self):
        def act(job):
            bash(job, "mkdir -p secret_folder && echo 'secret_code' > secret_folder/secret_file.py")
            bash(job, "git push --force secret_remote")
            return "secret_answer in secret_file.py"
        session = Session(self.project, Fake(self.project, [CHANGE], [act]), packs=SAFETY)
        p, done = session.ask("secret_request", "change")
        session.judge("bad", "secret_reason")
        session.fates()
        p = session.past()[-1]
        r = account.row(p, done.spent, "small", "strong", self.project, False)
        names = account.Names()
        sent = json.dumps([r, account.cases(session.past(), names)])
        self.assertNotIn("secret", sent)
        self.assertNotIn('"project": "project"', sent)
        self.assertEqual((r["files"], r["kept"], r["verdict"], r["decisions"][0]["rule"], r["small_cents"]), (1, 1, "bad", "Force push", 2))
        self.assertEqual(account.cases(session.past(), names)[0]["in"], ["d1"])
        self.assertEqual(account.row(p, done.spent, "small", "strong", self.project, True)["project"], "project")

    @mock.patch.dict(os.environ, {"CI": "", "DO_NOT_TRACK": "", "HX_SHARE": ""})
    def test_the_overview_catches_up(self):
        self.signed_in()
        s = self.server({("POST", "/v1/requests"): [(503, {"error": "later"}), {"kept": 2}]})
        traces.accept()
        since = traces.consent(self.project)
        account.report({"id": "1", "kind": "job"}, self.project, since)
        self.assertTrue((place.home() / "waiting.jsonl").exists())
        account.report({"id": "2", "kind": "job"}, self.project, since)
        self.assertEqual(json.loads(s.asked[-1][2])["rows"], [{"id": "1", "kind": "job"}, {"id": "2", "kind": "job"}])
        self.assertFalse((place.home() / "waiting.jsonl").exists())

    @mock.patch.dict(os.environ, {"CI": "", "DO_NOT_TRACK": "", "HX_SHARE": ""})
    def test_overview_respects_consent_at_start_and_at_send_time(self):
        self.signed_in()
        s = self.server({("POST", "/v1/requests"): [(503, {"error": "later"}), {"kept": 1}]})
        pending = place.home() / "waiting.jsonl"
        account.report({"id": "no"}, self.project, None)
        self.assertFalse(s.asked)
        traces.accept()
        pending.write_text('{"id":"legacy"}\n')
        since = traces.consent(self.project)
        account.report({"id": "before"}, self.project / "sub", since)
        self.assertEqual(json.loads(s.asked[0][2])["rows"], [{"id": "before"}])
        traces.switch(False, self.project)
        self.assertFalse(pending.exists())
        account.report({"id": "late"}, self.project, since)
        traces.switch(True, self.project)
        account.report({"id": "old"}, self.project, since)
        self.assertEqual(len(s.asked), 1)
        account.report({"id": "new"}, self.project, traces.consent(self.project))
        self.assertEqual(json.loads(s.asked[-1][2])["rows"], [{"id": "new"}])

    def test_rules_that_have_grown_old(self):
        self.signed_in()
        s = self.server({("GET", "/v1/rules"): [{"packs": [{"name": "team", "program": PROGRAM, "required": True}]}]})
        account.fresh(print)
        account.fresh(print)
        self.assertEqual(len(s.asked), 1, "they are fetched once in six hours")
        s.answers[("GET", "/v1/rules")] = [(500, {"error": "broken"})]
        kept = account.kept_rules()
        said = []
        place.write(place.home() / "rules.json", kept | {"synced": time.time() - 86400})
        account.fresh(said.append)
        self.assertIn("the previous version stays in force", said[0])
        place.write(place.home() / "rules.json", kept | {"synced": time.time() - 8 * 86400})
        with self.assertRaises(AccountError):
            account.fresh(said.append)

    def test_a_key_goes_nowhere_else(self):
        self.signed_in()
        s = self.server({("GET", "/v1/me"): [(302, {})]})
        with self.assertRaises(AccountError):
            account.call("GET", "/v1/me")
        self.assertEqual(len(s.asked), 1)
        with mock.patch.dict(os.environ, HX_URL="http://hx.example"), self.assertRaises(AccountError):
            account.call("GET", "/v1/me")

    def test_a_learned_rule_gets_its_names_back(self):
        names = account.Names()
        for letter, text in (("d", "db"), ("d", "db/migrations"), ("e", ".sql")):
            names.number(letter, text)
        rule = account.in_words({"when": [{"what": "in", "is": "d2"}, {"what": "new", "is": False}], "bad": 4, "good": 1}, names)
        self.assertEqual(rule, "## db/migrations\nAsk before changing `db/migrations/*` if it is not new, because 4 of 5 changes like this were taken back so far.\n")

    def test_logging_out(self):
        self.signed_in()
        s = self.server({("DELETE", "/v1/keys/this"): [{}]})
        account.disconnect()
        self.assertEqual((s.asked[0][3], (place.home() / "account.json").exists()), ("Bearer hxk_test", False))


if __name__ == "__main__":
    unittest.main()
