"""Deadline rejection before the fault proxy creates paths, sockets or threads."""
import unittest
from unittest.mock import patch

from tests.test_issue_finalizer_transport import fault


class FinalizerTransportRules(unittest.TestCase):
    def test_invalid_or_expired_original_end_refuses_before_any_transport_effect(self):
        with patch.object(fault.time, 'monotonic_ns', return_value=100), \
                patch.object(fault, 'Path', side_effect=AssertionError('deadline refusal touched a path')), \
                patch.object(fault.socketserver, 'ThreadingUnixStreamServer',
                             side_effect=AssertionError('deadline refusal opened a socket')), \
                patch.object(fault.threading, 'Thread', side_effect=AssertionError('deadline refusal started a thread')):
            for end in (None, True, False, 100.0, '101', -1, 0, 99, 100, 2**63):
                with self.subTest(end=end), self.assertRaisesRegex(ValueError, 'existing original caller end'):
                    with fault.lose_finalizer_response('/actual', '/proxy', '/evidence', '/marker', caller_end_ns=end):
                        self.fail('invalid caller end entered transport')
