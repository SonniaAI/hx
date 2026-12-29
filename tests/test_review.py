"""A review that did not take place is never reported as one that found nothing."""
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

from base import Case, Fake, bash
from hx import cli
from hx.models import Claude, Spec, closed
from hx.remarks import read
from hx.session import Session, report
from hx.setup import Setup
from test_agent import CHANGE, JOB, SAFETY, edits, form, remark
from test_terminal import EDIT, Interface

EMPTY = '{"points": []}'
GOOD = ("greets", "met", "cat out.txt", "hello")
FIXED = ("negative ones", "met", "cat out.txt", "hello", 1)


def found(*points) -> str:
    return json.dumps({"points": list(points)})


class Silent(Fake):
    """a reviewer whose service says why it does not answer"""

    def __init__(self, folder, why: str) -> None:
        super().__init__(folder, name="strong")
        self.why = why

    def ask(self, *a, **k):
        self.asked.append(a)
        self.trouble = self.why
        return None, {"in": 0, "cached": 0, "out": 0, "dollars": 0.0}


class Reading(unittest.TestCase):
    def test_only_an_empty_list_finds_nothing(self):
        self.assertEqual(read({"points": []}, 8), ([], 0))
        for reply in ({}, {"findings": [remark("a", 4)]}, {"points": None}, {"points": "none"}, {"points": {"point": "a"}}, {"points": [None, 7, {"why": "x"}, {"point": " "}, {"point": ["a"]}, ""]}):
            self.assertIsNone(read(reply, 8), reply)

    def test_an_entry_that_cannot_be_read_does_not_hide_the_others(self):
        points, lost = read({"points": [None, {"kind": "input"}, remark("a", 4), "b"]}, 8)
        self.assertEqual(([p["point"] for p in points], lost), (["a", "b"], 2))
        self.assertEqual(len(read({"points": [remark(str(i), 4) for i in range(20)]}, 14)[0]), 14)


class Closed(unittest.TestCase):
    def test_what_a_further_attempt_does_not_change(self):
        for why in ("You've hit your session limit · resets 3pm (UTC)", "You've hit your weekly limit · resets Dec 31, 3pm (UTC)", "You've hit your monthly spend limit · /usage-credits to raise it", "Claude AI usage limit reached|1767200000",
                    "5-hour limit reached ∙ resets 3pm", "Credit balance is too low", "Invalid API key · Please run /login", "OAuth token has been revoked", "API Error: 403 forbidden", "Your organization has been disabled.",
                    "There's an issue with the selected model (x).", "Individual quota reached. Resets in 3h", "403 user_blocked: Your access has been restricted", "api.meta.ai refused the request (HTTP 403): Your access has been restricted.",
                    "api.openai.com did not accept the API key (HTTP 401): wrong.", "the service says the account has no credit or quota left (HTTP 402): none.", "the ChatGPT sign-in is no longer valid (x); run `hx login`",
                    "This content was flagged for possible cybersecurity risk. If this seems wrong, try rephrasing your request.", "Invalid prompt: your prompt was flagged as potentially violating our usage policy."):
            self.assertTrue(closed(why), why)

    def test_a_crowded_moment_passes(self):
        for why in ("API Error: Server is temporarily limiting requests (not your usage limit) · Rate limited", 'API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}', "API Error: Request timed out.",
                    "api.openai.com is limiting requests from this account (HTTP 429), still after retrying for 60s: Rate limit reached for x on tokens per min (TPM).", "api.openai.com is failing (HTTP 503): try later.",
                    "No answer from api.openai.com: connection reset.", "Quota exceeded for metric 'Requests per minute'", "Claude Code returned no answer. "):
            self.assertFalse(closed(why), why)


class Missing(Case):
    def session(self, small, reviewer, **more):
        return Session(self.project, small, reviewer, packs=SAFETY, **more)

    def job(self, *turns):
        def act(job):
            bash(job, "echo hello > out.txt")
            return list(turns)
        return Fake(self.project, [JOB], [act])

    def test_a_reply_without_a_list_of_findings_is_asked_for_once_more(self):
        for replies, calls, unread in ((["{}", "{}", EMPTY], 2, True), (["Looks good to me.", EMPTY], 2, False), ([EMPTY], 1, False)):
            told: list[str] = []
            reviewer = Fake(self.project, replies, name="strong")
            p, done = self.session(Fake(self.project, [CHANGE], [edits(f"x = {len(told)}{calls}{unread:d}\\n")]), reviewer, tell=told.append).ask("x")
            self.assertEqual((len(reviewer.asked), bool(done.unread), "No findings" in told), (calls, unread, not unread), told)
            self.assertAlmostEqual(p["dollars"], 0.01 + 0.02 + 0.01 * calls, msg="an unusable reply was paid for as well")
        self.assertNotIn("owed", [k for k, v in p.data.items() if k == "owed" and v])

    def test_the_real_program_with_a_used_up_plan(self):
        program = self.root / "bin" / "claude"
        program.parent.mkdir()
        program.write_text(f"#!{sys.executable}\nimport json, sys\nopen({str(self.root / 'count')!r}, 'a').write('x')\nsys.stdin.read()\nprint(json.dumps(dict(type='result', subtype='success', is_error=True, result=\"You've hit your weekly limit · resets Dec 31, 3pm (UTC)\", usage={{}})))\n")
        program.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{program.parent}:{os.environ['PATH']}"}):
            p, done = self.session(self.job(form(GOOD)), Claude(Spec("claude", "opus"), self.project)).ask("Write out.txt with hello")
        self.assertEqual((self.root / "count").read_text(), "x", "a used-up plan is asked once")
        self.assertIn("Claude Code: You've hit your weekly limit · resets Dec 31, 3pm (UTC)), so nobody has checked this job", done.unread)
        self.assertIsNone(p["dollars"], "a price that nobody reported is not zero")

    def test_a_job_without_its_review_says_so_and_can_have_it_later(self):
        small, silent = self.job(form(GOOD)), Silent(self.project, "fatal: usage limit reached")
        s = self.session(small, silent)
        p, done = s.ask("Write out.txt with hello")
        self.assertEqual((len(silent.asked), done.unproven, p["status"], p["owed"]), (1, "", "done", "review"))
        self.assertIn("- [x] greets", done.text, "what is proven stays proven")
        self.assertIn("(usage limit reached), so nobody has checked this job for missing requirements. `hx -p --resume` asks again.", "\n".join(report(p, done)))
        self.assertIn("no review", p.line())
        reviewer = Fake(self.project, [found(remark("negative ones", 4, "requirement"))], name="strong")
        later = self.session(self.job(form(GOOD), form(GOOD, FIXED)), reviewer)
        later.small.answers = []
        p, done = later.resume()
        self.assertEqual((len(reviewer.asked), done.unread, done.unproven, p["owed"]), (1, "", "", ""))
        self.assertIn("An earlier attempt", later.small.jobs[0].question)
        self.assertIsNone(later.resume(), "nothing is missing any more")

    def test_a_change_without_its_review_can_have_it_later(self):
        for again in ("review", "resume"):
            p, done = self.session(Fake(self.project, [CHANGE], [edits("x = 2\\n")]), Silent(self.project, "fatal: not signed in")).ask("x")
            self.assertEqual((p["owed"], (self.project / "a.py").read_text()), ("review", "x = 2\n"))
            self.assertIsNone(self.session(Fake(self.project), None).resume(), "without a reviewer nobody can be asked")
            reviewer = Fake(self.project, [found(remark("negative ones", 4))], name="strong")
            s = self.session(Fake(self.project, [], [edits("x = 3\\n", "completed")]), reviewer)
            got, done = getattr(s, again)()
            self.assertIn("+x = 2", reviewer.asked[0][1])
            self.assertEqual((got.at, done.text, done.unread, got["owed"]), (p.at, "completed", "", ""), again)
            self.assertIsNone(getattr(s, again)(), "it has been reviewed now")

    def test_the_reviewer_hears_of_what_he_does_not_see(self):
        def act(job):
            bash(job, "mkdir web; echo 'x = 2' > a.py; seq 30000 > data.txt; seq 2000 | sed 's/^/lock /' | tee yarn.lock > web/package-lock.json")
            return "Changed a.py, data.txt, yarn.lock and web/package-lock.json."
        reviewer = Fake(self.project, [EMPTY], name="strong")
        p, done = self.session(Fake(self.project, [CHANGE], [act]), reviewer).ask("x")
        question = reviewer.asked[0][1]
        self.assertIn("+x = 2\n", question)
        self.assertNotIn("+lock 7", question)
        self.assertNotIn("+29999", question)
        self.assertIn("```\n\nToo long to show here, but changed as well: data.txt\n\nAlso changed, and not shown because tools write these files: web/package-lock.json, yarn.lock", question)
        self.assertIn("This is too long for one review. The reviewer has not read all of it: data.txt.", report(p, done))
        reviewer = Fake(self.project, [EMPTY], name="strong")
        _, done = self.session(Fake(self.project, [CHANGE], [lambda job: bash(job, "seq 40000 > data.txt") or "Longer: data.txt"]), reviewer).ask("x")
        self.assertIn("+30002\n", reviewer.asked[0][1], "a single long file is shown as far as it fits")
        self.assertIn("Too long to show here completely, but changed as well: data.txt", reviewer.asked[0][1])
        self.assertLess(len(reviewer.asked[0][1]), 71_000)

    def test_findings_that_nobody_had_time_for(self):
        reviewer = Fake(self.project, [found(remark("negative ones crash.", 4), remark("maybe", 1))], name="strong")
        small = Fake(self.project, [CHANGE], [edits("x = 2\\n"), edits("x = 3\\n", "completed")])
        p, done = self.session(small, reviewer, hours=0.2).ask("x")
        self.assertEqual(done.unresolved, "The time was up, so 1 accepted finding is still open: negative ones crash.")
        self.assertIn("unfinished", p.line())
        p, done = self.session(small, None).resume()
        self.assertEqual((done.text, done.unresolved, p["owed"]), ("completed", "", ""))

    def test_a_finding_without_an_answer_is_listed(self):
        reviewer = Fake(self.project, [found(remark("negative ones crash", 4, "requirement"))], name="strong")
        _, done = self.session(self.job(*[form(GOOD)] * 6), reviewer).ask("Write out.txt with hello")
        self.assertEqual(done.unproven, "The job is not finished: nothing shows how 1 finding of the reviewer stands.")
        self.assertIn("- [x] greets", done.text)
        self.assertIn("- [ ] negative ones crash (found by the reviewer, nothing shows how it stands)", done.text)

    def test_what_a_rule_skips_is_not_missing(self):
        reviewer = Fake(self.project, [], name="strong")
        p, done = self.session(self.job(form(GOOD)), reviewer, hours=0.2).ask("Write out.txt with hello")
        self.assertEqual((reviewer.asked, done.unread, p["owed"]), ([], "", ""))
        self.assertIn("Not reviewed: the time was nearly up.", report(p, done))
        small = Fake(self.project, [CHANGE.replace("}", ', "spelled_out": "yes"}')], [edits("x = 2\\n")])
        p, done = self.session(small, reviewer).ask("x")
        self.assertIn("Not reviewed · rule “Small edit”.", report(p, done))
        self.assertEqual(done.unread, "")

    def test_the_exit_code(self):
        for reviewer, words, code in ((None, ("--alone",), 0), (Fake(self.project, [EMPTY], name="strong"), (), 0), (Silent(self.project, "fatal: not signed in"), (), 1)):
            for small in (Fake(self.project, [CHANGE], [edits(f"x = {code + 5}{len(words)}\\n")]), self.job(form(GOOD))):
                Setup(small.spec, reviewer.spec if reviewer else None).write()
                if reviewer:
                    reviewer.answers = [EMPTY]
                err = io.StringIO()
                with mock.patch.object(cli, "engine", lambda spec, *_: reviewer if spec.model == "strong" else small), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    self.assertEqual(cli.main(["-p", "--folder", str(self.project), *words, "Do it"]), code, err.getvalue())


class Screen(Interface):
    def test_review_asks_again_after_a_silent_reviewer(self):
        silent = Silent(self.project, "fatal: usage limit reached")
        self.open(CHANGE, EDIT, "Made it two.", reviewer=silent)
        said = self.say("Please make x two in the file a.py")
        self.assertIn("(usage limit reached), so this change has not been", " ".join(said.split()))
        self.assertIn("asks again", said)
        silent.ask = lambda *a, **k: (EMPTY, {"in": 1, "cached": 0, "out": 1, "dollars": 0.0})
        said = self.say("/review")
        self.assertIn("No findings", said)
        self.assertNotIn("usable answer", said)
        self.assertIn("There is no change without a review", self.say("/review"))

    def test_a_job_shows_what_the_reviewer_has_found(self):
        reviewer = Fake(self.project, [found(remark("negative ones crash", 4, "requirement"))], name="strong")
        self.open(JOB, {"bash": "echo hello > out.txt"}, form(GOOD), form(GOOD), form(GOOD, FIXED), reviewer=reviewer)
        said = self.say("Bring the folder to the state that out.txt says hello and prove it with a command")
        self.assertIn("• negative ones crash", said)
        self.assertIn("1 finding of the reviewer still needs evidence", said)


if __name__ == "__main__":
    unittest.main()
