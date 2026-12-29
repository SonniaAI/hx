"""Can an otherwise successful command actually show this literal result?"""
import contextlib
import io
import unittest
from unittest.mock import Mock, patch

from base import Case, Fake
from hx import cli
from hx.session import Session
from hx.setup import Setup
from hx.stay import Keeper
from test_agent import JOB, SAFETY, form
from test_proof import hand, row


# Fixed pairs of (what the command printed, what the claim needs). The same
# observations also go through the exact-line and previous-release controls.
HITS = (
    ('0 failed', '0 failed'),
    ('tests: 93 passed, 0 failed in 1.5s', '0 failed'),
    ('10 failed before repair\nretry: 0 failed', '0 failed'),
    ('\n Running jobs...\nDONE.\n', 'done'),
    ('result: ok!', 'OK'),
    ('broken before; OK now', 'ok'),
    ('success: ✓', '✓'),
    ('{"found":true,"value":2}', 'true'),
    ('summary: no errors.\n', 'no errors'),
    ('1.23, 1.23', '1.23'),
    ('total: 118.40 USD', '118.40'),
    ('[size=3.5MB]', '3.5MB'),
    ('signed: -1.6e-4', '-1.6e-4'),
    ('time: +2.1 ms', '+2.1'),
    ('total: 1,200 visitors', '1,200'),
    ('coverage: 99.95%', '99.95%'),
    ('count=23. End', '23'),
    ('a b\nhello\nworld\nc d', 'hello\nworld'),
    ('└─ café: prêt', 'CAFÉ'),
    ('[saved] ./result.json', 'result.json'),
    ('\n  0a\n', '0a'),
    ('a row: x = 2; ok', 'x = 2'),
    ('100 records\nsummary: 10 records', '10 records'),
    ('the status was (pass)', 'pass'),
)
MISSES = (
    ('10 failed', '0 failed'),
    ('100 passed', '10 passed'),
    ('count=210', 'count=2'),
    ('got 11.23', '1.23'),
    ('total: 118.400', '118.40'),
    ('total: 118.40', '118'),
    ('value=0.25', '25'),
    ('value=.75', '75'),
    ('count: -15', '15'),
    ('value: −2.4', '2.4'),
    ('value: +3', '3'),
    ('time: 7e-3 s', '7'),
    ('time: 7e-3 s', '3 s'),
    ('1,200 items', '200 items'),
    ('1,200 items', '1'),
    ('status: broken', 'ok'),
    ('output: incomplete', 'complete'),
    ('tests: bypassed', 'passed'),
    ('status: not_ready', 'ready'),
    ('readymade', 'ready'),
    ('report: 20ms', '20'),
    ('caféine', 'café'),
    ('prefixpass\npass2\npass_3', 'pass'),
    ('1 failed', '0 failed'),
)


def observes(output, expected, code=0):
    checker = Keeper(lambda *_: (output, code), lambda: 3600)
    checker.hand_in(hand(row('claim', expect=expected)))
    return checker.accepted and '[x] claim' in checker.proof()


class Evidence(unittest.TestCase):
    def test_complete_literals(self):
        for output, expected in HITS:
            with self.subTest(output=output, expected=expected):
                self.assertTrue(observes(output, expected))

    def test_fragments_and_other_values_do_not_confirm_a_claim(self):
        for output, expected in MISSES:
            with self.subTest(output=output, expected=expected):
                self.assertFalse(observes(output, expected))

    def test_standalone_signed_and_fractional_numbers(self):
        for output, part in [('1.5', '.5'), ('1e-3', '-3'), ('1e+5', '+5')]:
            self.assertFalse(observes(output, part))
            self.assertTrue(observes('value: ' + part, part))

    def test_real_match_still_needs_a_successful_exit(self):
        self.assertFalse(observes('0 failed', '0 failed', 1))

    def test_separate_decisions_even_when_the_command_is_shared(self):
        run = Mock(return_value=('OK: 10 failed', 0))
        k = Keeper(run, lambda: 3600)
        msg = k.hand_in(hand(row('ran', expect='ok'), row('all passed', expect='0 failed')))
        run.assert_called_once_with('show', 150)
        self.assertIn('[x] ran', k.proof())
        self.assertIn('[ ] all passed', k.proof())
        self.assertIn('same check as 1', k.proof())
        self.assertIn('10 failed', msg)
        self.assertIn('0 failed', msg)
        self.assertFalse(k.accepted)

    def test_unresolved_short_items_count(self):
        for text in ('UI', '税', 'CSV', '1', 'iOS'):
            with self.subTest(text=text):
                k = Keeper(lambda *_: ('one', 0), lambda: 3600)
                msg = k.hand_in(hand(row()) | {'left_open': text})
                self.assertFalse(k.accepted)
                self.assertIn(text, msg)
                self.assertIn('Left open: ' + text, k.proof())

    def test_an_explicit_empty_remainder_is_still_accepted(self):
        for item in ('', None, '  ', 'n/a', 'None.', 'nothing'):
            with self.subTest(item=item):
                k = Keeper(lambda *_: ('one', 0), lambda: 3600)
                k.hand_in(hand(row()) | {'left_open': item})
                self.assertTrue(k.accepted)

    def test_invalid_evidence_never_runs_part_of_the_form(self):
        for bad in (dict(command=['show']), dict(command=42), dict(expect=True), dict(expect=['0']), dict(command='abc\0test')):
            with self.subTest(bad=bad):
                run = Mock(return_value=('one', 0))
                k = Keeper(run, lambda: 3600)
                msg = k.hand_in(hand(row(), row('another', command='other') | bad))
                run.assert_not_called()
                self.assertFalse(k.accepted)
                self.assertIn('form', msg.lower())

    def test_non_text_left_open_is_not_an_empty_remainder(self):
        run = Mock(return_value=('one', 0))
        k = Keeper(run, lambda: 3600)
        k.hand_in(hand(row()) | {'left_open': False})
        run.assert_not_called()
        self.assertFalse(k.accepted)

    def test_only_a_number_can_answer_the_reviewer(self):
        run = Mock(return_value=('one', 0))
        review = Mock(return_value=['check again'])
        k = Keeper(run, lambda: 3600, review)
        self.assertIn('check again', k.hand_in(hand(row())))
        self.assertIsNotNone(k.hand_in(hand(row() | {'remark': True})))
        self.assertFalse(k.accepted)
        self.assertIsNone(k.hand_in(hand(row() | {'remark': 1})))
        self.assertTrue(k.accepted)
        review.assert_called_once()


class RealCommands(Case):
    bad = ('all tests pass', 'met', 'cat summary.txt', '0 failed')
    good = ('all tests pass', 'met', 'cat final.txt', '0 failed')

    def setUp(self):
        super().setUp()
        (self.project/'summary.txt').write_text('Test summary: 10 failed\n')
        (self.project/'final.txt').write_text('Test summary: 0 failed\n')

    def test_stale_false_positive_is_not_a_completed_job(self):
        agent = Fake(self.project, [JOB], [[form(self.bad)] * 4])
        _, done = Session(self.project, agent, packs=SAFETY).ask('Verify that all tests pass')
        self.assertIn('[ ] all tests pass', done.text)
        self.assertIn('not finished', done.unproven)

    def test_a_corrected_form_can_finish(self):
        agent = Fake(self.project, [JOB], [[form(self.bad), form(self.good)]])
        _, done = Session(self.project, agent, packs=SAFETY).ask('Verify that all tests pass')
        self.assertEqual(len(agent.said), 2)
        self.assertIn('[x] all tests pass', done.text)
        self.assertIn('cat final.txt', done.text)
        self.assertFalse(done.unproven)

    def test_unfinished_status_reaches_print_mode(self):
        Setup(Fake(self.project).spec).write()
        agent = Fake(self.project, [JOB], [[form(self.bad)] * 4])
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, 'engine', return_value=agent), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = cli.main(['-p', '--folder', str(self.project), '--alone', 'Verify that all tests pass'])
        self.assertEqual(status, 1)
        self.assertIn('[ ] all tests pass', out.getvalue())
        self.assertIn('not finished', err.getvalue())
