"""Large check logs: never invent the beginning of a word or a number."""
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock

from hx.agent import shell
from hx.models import Stopped
from hx.stay import Keeper, OUTPUT_LIMIT, Tail, confirms, retained
from test_proof import hand, row


def at_cut(prefix, text):
    return retained(bytearray(prefix.encode() + text.encode().ljust(OUTPUT_LIMIT)))


class Capture(unittest.TestCase):
    def test_complete_and_cropped_have_distinct_boundaries(self):
        for n in (OUTPUT_LIMIT - 1, OUTPUT_LIMIT):
            output = retained(bytearray(b'0 failed'.ljust(n)))
            self.assertNotIsInstance(output, Tail)
            self.assertTrue(confirms(output, '0 failed'))
        for before, text in [('1', '0 failed'), ('no', 'thing'), ('-', '42'), ('−', '42'), ('15.', '50'), ('1,', '200'), ('1e', '-3'), ('x', '_job'), ('é', 'crit')]:
            self.assertFalse(confirms(at_cut(before, text), text), (before, text))
            self.assertTrue(confirms(at_cut(before, text + '; later: ' + text), text))

    def test_lookbehind_sees_through_the_crop(self):
        self.assertFalse(confirms(at_cut('1', ',200'), '200'))
        self.assertTrue(confirms(at_cut('x', ',200'), '200'))
        self.assertFalse(confirms(at_cut('9', '3'), '93'))  # cannot claim omitted data
        self.assertTrue(confirms(at_cut(':', '3'), '3'))

    def test_utf8_partial_code_point_is_not_a_new_boundary(self):
        for p in ('é', '試', '𝕐', '🙂'):
            for cut in range(1,len(p.encode())):
                with self.subTest(p=p,cut=cut):
                    out = retained(bytearray((p+'OK').encode().ljust(OUTPUT_LIMIT+cut)))
                    self.assertTrue(out.startswith('OK'))
                    self.assertEqual(confirms(out, 'ok'), not p.isalnum())

    def test_saved_evidence_contains_flags_not_more_output(self):
        run = Mock(return_value=(at_cut('not part of the log 1', '0 failed; finished'), 0))
        k = Keeper(run, lambda: 3600)
        msg = k.hand_in(hand(row('tests', expect='0 failed'),row('ended',expect='finished')))
        run.assert_called_once()
        record = k.log[-1]
        self.assertEqual(record['checks'], [1,1])
        self.assertEqual(record['evidence'], [{'cut':True,'matched':m,'shortened':True} for m in (False,True)])
        self.assertNotIn('part of the log', json.dumps(record))
        self.assertTrue(all(len(tail) <= 300 for code,tail in record['ran']))
        self.assertIn('output limit', k.proof())
        self.assertIn('Narrow the check', msg)
        self.assertIn('[ ] tests', k.proof())
        self.assertIn('[x] ended', k.proof())

    def test_the_log_can_be_shorter_even_without_a_capture_limit(self):
        k = Keeper(lambda *_: ('ready\n'+'x'*300,0), lambda: 3600)
        self.assertIsNone(k.hand_in(hand(row(expect='ready'))))
        self.assertEqual(k.log[-1]['evidence'], [{'cut':False,'matched':True,'shortened':True}])
        self.assertNotIn('output limit', k.proof())

    def test_failed_run_never_proves_the_point(self):
        k = Keeper(lambda *_: (at_cut(' ', 'finished'), 2), lambda: 3600)
        k.hand_in(hand(row(expect='finished')))
        self.assertTrue(k.log[0]['evidence'][0]['matched'])
        self.assertFalse(k.accepted)

    def test_drain_before_wait_and_keep_the_final_summary(self):
        out,code = shell(Path.cwd(), 'head -c 2000000 /dev/zero; echo finished >&2; exit 3', 10)
        self.assertIsInstance(out,Tail)
        self.assertEqual((code,len(out)), (3, OUTPUT_LIMIT))
        self.assertTrue(out.endswith('finished\n'))

    def test_output_closed_before_exit(self):
        self.assertEqual(shell(Path.cwd(), 'echo first; exec >&- 2>&-; sleep 0.1; exit 7', 5), ('first\n',7))
        self.assertEqual(shell(Path.cwd(), 'exec >&- 2>&-; sleep 6', 1), ('',124))

    def test_cancel_a_continuous_producer(self):
        stopped = threading.Event()
        timer = threading.Timer(0.1,stopped.set);timer.start()
        try:
            with self.assertRaises(Stopped):
                shell(Path.cwd(), 'yes busy', 5, stopped)
        finally:
            timer.cancel()
