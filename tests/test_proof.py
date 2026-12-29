"""The verifier runs a command, the rules judge every requirement separately."""
import json
from unittest.mock import Mock

from base import Case, Fake
from hx.agent import Coder, Outcome, shell
from hx.guard import Guard
from hx.stay import Keeper
from test_guard import OLD, program


def row(name='first', command='show', expect='one', state='met'):
    return dict(what=name, command=command, expect=expect, state=state)


def hand(*rows):
    return dict(requirements=list(rows), left_open='')


class Proof(Case):
    def setUp(self):
        super().setUp()
        self.run_check = Mock(return_value=('one and two', 0))
        self.k = Keeper(self.run_check, lambda: 1200)

    def test_consecutive_identical_checks_share_one_result_not_one_conclusion(self):
        reply = self.k.hand_in(hand(row(), row('second', expect='three')))
        self.assertIn('second', reply)
        self.assertIn('[x] first', self.k.proof())
        self.assertIn('[ ] second', self.k.proof())
        self.assertFalse(self.k.accepted)
        self.run_check.assert_called_once_with('show',150)
        self.assertEqual(self.k.log[-1]['checks'], [1,1])
        self.assertIn('same check as 1',self.k.proof())

    def test_fifteen_claims_allow_fifteen_independent_expectations(self):
        self.run_check.return_value=(' '.join(f'value={i}!' for i in range(15)),0)
        self.assertIsNone(self.k.hand_in(hand(*(row(f'claim {i}', expect=f'value={i}!') for i in range(15)))))
        self.assertTrue(self.k.accepted)
        self.assertEqual(self.k.proof().count('[x]'),15)
        self.assertEqual(self.run_check.call_count,1)

    def test_duplicate_failing_command_cannot_pass(self):
        self.run_check.return_value=('one and two',1)
        self.k.hand_in(hand(row(),row('second',expect='two')))
        self.assertEqual(self.k.proof().count('[ ]'),2)
        self.assertFalse(self.k.accepted)
        self.assertEqual(self.run_check.call_count,1)

    def test_checks_across_different_commands_are_not_shared(self):
        self.run_check.side_effect=[('one',0),('two',0),('not anymore',0)]
        self.k.hand_in(hand(row(),row('second','other','two'),row('third')))
        self.assertEqual(self.run_check.call_count,3)
        self.assertIn('[ ] third',self.k.proof())

    def test_a_later_submission_runs_it_again(self):
        self.run_check.side_effect=[('not yet',0),('one',0)]
        self.assertTrue(self.k.hand_in(hand(row())))
        self.assertIsNone(self.k.hand_in(hand(row())))
        self.assertEqual(self.run_check.call_count,2)

    def test_a_refused_row_breaks_a_series(self):
        self.k.hand_in(hand(row(),row('second',state='refused'),row('third')))
        self.assertEqual(self.run_check.call_count,2)
        self.assertIsNone(self.k.log[0]['ran'][1][0])

    def test_the_same_evidence_goes_to_the_examiner_for_each_claim(self):
        review = Mock(return_value=[])
        self.k.review = review
        self.k.hand_in(hand(row(),row('second',expect='two')))
        self.assertEqual(review.call_args.args[0].count('one and two'),2)
        self.assertEqual(self.run_check.call_count,1)

    def test_excess_or_invalid_requirements_do_not_become_a_shorter_success(self):
        for requirements in ([row()]*15+[row('missing',state='unmet')], [row(),{}], [row(),None], [row(),{'what':'   '}], [row(),{'what':42}], 1, {'first':row()},'bad'):
            with self.subTest(shape=type(requirements).__name__):
                k = Keeper(self.run_check,lambda:1200)
                reply=k.reply(json.dumps({'requirements':requirements}))
                self.assertFalse(k.accepted)
                self.assertIn('requirements', reply)
                self.assertFalse(k.log)
        self.run_check.assert_not_called()

    def test_no_rows_does_not_prove_work(self):
        self.assertTrue(self.k.hand_in(hand()))
        self.assertFalse(self.k.accepted)
        self.run_check.assert_not_called()

    def test_independent_real_execution(self):
        runs = []
        def run(command, timeout):
            runs.append(command)
            return shell(self.project,command,timeout)
        k = Keeper(run,lambda:1200)
        (self.project/'answer').write_text('blue circle\n')
        k.hand_in(hand(row('colour','cat answer','blue'),row('shape','cat answer','circle')))
        self.assertTrue(k.accepted)
        self.assertEqual(runs,['cat answer'])

    def test_reverted_command_is_not_evidence_of_success(self):
        record = self.root/'log'
        coder = Coder(self.project,Fake(self.project),home=record,guard=Guard(self.project,{'mine':program(OLD)},record))
        coder.guard.begin()
        k = Keeper(coder._check,lambda:1200)
        k.hand_in(hand(row('file is ready', 'echo done > migrations/1.sql; cat migrations/1.sql', 'done')))
        self.assertEqual((self.project/'migrations/1.sql').read_text(),'create table a;\n')
        self.assertFalse(k.accepted)
        self.assertIn('[ ] file is ready',k.proof())

    def test_refused_check_is_not_submitted_twice(self):
        record = self.root/'log'
        ask = {'rule':'permission','kind':'ask','on':['command'],'say':'Run it?', 'when':[['is','command.runs',['ls']]]}
        answer = Mock(return_value=False)
        coder=Coder(self.project,Fake(self.project),home=record,guard=Guard(self.project,{'mine':program(ask)},record,ask=answer))
        coder.guard.begin()
        k = Keeper(coder._check,lambda:1200)
        k.hand_in(hand(row('first','ls','a.py'),row('second','ls','migrations')))
        self.assertFalse(k.accepted)
        self.assertEqual(answer.call_count,1)

    def test_a_reminder_is_not_the_answer_to_a_check(self):
        notes = []
        record = self.root/'log'
        reminder = OLD | {'kind':'remind','say':'unique reminder'}
        coder = Coder(self.project,Fake(self.project),home=record,guard=Guard(self.project,{'mine':program(reminder)},record),tell=notes.append)
        coder.guard.begin()
        k = Keeper(coder._check,lambda:1200)
        k.hand_in(hand(row('output matches', 'echo done > migrations/1.sql; echo unrelated', 'unique reminder')))
        self.assertIn('unique reminder',' '.join(notes))
        self.assertFalse(k.accepted)

    def test_bad_submissions_after_review_cannot_fall_back_to_an_earlier_success(self):
        self.k.review = lambda _: ['please address the second requirement']
        self.assertIsNotNone(self.k.hand_in(hand(row())))
        for _ in range(5):
            reply = self.k.reply(json.dumps(hand(row(),{})))
        self.assertIsNone(reply)
        self.assertFalse(self.k.accepted)
        done = Outcome('job','done',0,steps=[dict(step='stay',hands=self.k.log,accepted=self.k.accepted)])
        self.assertIn('not finished',done.unproven)
