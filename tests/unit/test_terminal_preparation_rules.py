"""Fixed terminal qualification refusal before all provider and engine work."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission
from tests import public_feedback_terminal_preparation as terminal

CASES = ('read-claude', 'reply-codex', 'reply-claude')


class TerminalPreparationRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('terminal policy attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.value = {'engine_tuple': None, 'cases': {name: {'runtime_binding': None} for name in CASES}}
        self.read = Mock(side_effect=lambda: admission.canonical(self.value))
        port = patch.object(terminal, 'BINDING', SimpleNamespace(read_bytes=self.read))
        port.start()
        self.addCleanup(port.stop)

    def test_each_driver_refuses_before_provider_image_engine_or_start(self):
        for cls in (terminal.ReadClaudeTerminal, terminal.ReplyCodexTerminal, terminal.ReplyClaudeTerminal):
            with self.subTest(host=cls.__name__), patch.object(cls, 'prepare_provider',
                    side_effect=AssertionError('provider touched')):
                with self.assertRaisesRegex(ValueError, 'exact reviewed engine/image/package terminal qualification binding pending'):
                    cls.__new__(cls).prepare()
        with self.assertRaisesRegex(ValueError, 'one original generated-host terminal case'):
            terminal.require_qualification('arbitrary-host')
        self.assertEqual(self.read.call_count, 4)

    def test_populated_tuple_still_requires_original_source_qualification(self):
        self.value['engine_tuple'] = {'identity': 'original'}
        for name in CASES:
            self.value['cases'][name]['runtime_binding'] = {'identity': 'original'}
        for name in CASES:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'source-frozen terminal producer/consumer qualification remains pending'):
                terminal.require_qualification(name)
