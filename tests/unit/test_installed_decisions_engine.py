"""Own public decisions lifecycle with real helpers, native claims and results.

Uses the reviewed source-bound main controller. Its container boundary invokes
the real installed helpers locally; container/image execution and GitHub are
scripted boundaries. The Codex app-server provider is offline and scripted.
"""
from collections import Counter
from contextlib import closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, decisions, dk_pr_fix, installed_recovery, installed_workflow_state, recovery, runtime_package
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import snapshot


INSTRUCTION = 'Use the existing helper lifecycle for this PR.'
DECISION = {'id': 'helper-lifecycle', 'subject': 'Existing helper lifecycle',
    'text': INSTRUCTION, 'status': 'settled', 'scope': 'this PR', 'sources': ['instruction:request']}
ENGINE393 = ('4e7a46f847de4c562e6891e03fbd0555a9e0cdc7',
             '9ce137cdd30db307c163a935290cc6883bba965f5c8e7c1a699e012783cc6d7d')
REPORT_EXTENSION = '''
base_report = report
def report(assignment, workspace):
    assert assignment['task']['kind'] == 'decisions'
    assert assignment['task']['writes'] is False
    assert any(source['id'] == 'instruction:request' and source['authority'] == 'user'
               for source in assignment['decisions']['sources'])
    output = base_report(assignment, workspace)
    value = json.loads(output['deliverables'])
    value['decisions']['decisions'] = [DECISION]
    output['deliverables'] = json.dumps(value)
    return output
'''


class SupportingRootObservation(unittest.TestCase):
    def test_wait_transport_carries_exact_original_binding_end_and_closes(self):
        from test_installed_decisions_engine_runtime import InstalledDecisionsEngine
        root = 'a' * 32
        workflow = {'intent': {'scope': {'original': 'scope'}}, 'expected_identity': 'b' * 64}
        status = {'workflow': {'run_id': root}, 'plan_identity': 'b' * 64,
                  'terminal': True, 'succeeded': True}
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(status).encode()
        workspace = Mock()
        workspace.__truediv__ = Mock(return_value=Mock(read_text=Mock(return_value='/owned/controller.sock')))
        end = time.monotonic_ns() + 10_000_000_000
        with patch('tests.test_installed_decisions_engine.http.client.HTTPConnection', return_value=connection), \
                patch('tests.test_installed_decisions_engine.socket.socket') as sock:
            self.assertEqual(InstalledDecisionsEngine.wait_status(self, workspace,
                {'workflow': workflow}, root, end_ns=end), status)
        args = connection.request.call_args.args
        self.assertEqual(args[:2], ('POST', '/dispatcher/wait-workflow-status'))
        self.assertEqual(json.loads(args[2]), {'workflow': workflow, 'run_id': root})
        control = json.loads(args[3]['Agent-Workflow-Original-Caller-Deadline'])
        self.assertEqual(control['scope'], workflow['intent']['scope'])
        self.assertEqual(control['deadline']['end_ns'], end)
        sock.return_value.connect.assert_called_once_with('/owned/controller.sock')
        connection.close.assert_called_once()

    def test_wait_transport_refuses_foreign_root_and_closes_on_http_error(self):
        from test_installed_decisions_engine_runtime import InstalledDecisionsEngine
        workflow = {'intent': {'scope': {}}, 'expected_identity': 'b' * 64}
        workspace = Mock()
        workspace.__truediv__ = Mock(return_value=Mock(read_text=Mock(return_value='/owned/controller.sock')))
        for http_status, root in ((409, 'a' * 32), (200, 'c' * 32)):
            connection = Mock()
            connection.getresponse.return_value.status = http_status
            connection.getresponse.return_value.read.return_value = json.dumps({'workflow': {'run_id': root},
                'plan_identity': 'b' * 64, 'terminal': True, 'succeeded': True}).encode()
            with patch('tests.test_installed_decisions_engine.http.client.HTTPConnection', return_value=connection), \
                    patch('tests.test_installed_decisions_engine.socket.socket'), self.assertRaises(AssertionError):
                InstalledDecisionsEngine.wait_status(self, workspace, {'workflow': workflow}, 'a' * 32,
                    end_ns=time.monotonic_ns() + 10_000_000_000)
            connection.close.assert_called_once()

    def test_quiet_socket_read_is_bounded_closed_and_has_no_status_authority(self):
        from test_installed_decisions_engine_runtime import InstalledDecisionsEngine
        connection = Mock()
        connection.getresponse.side_effect = socket.timeout('quiet original root')
        workspace = Mock()
        workspace.__truediv__ = Mock(return_value=Mock(read_text=Mock(return_value='/owned/controller.sock')))
        workflow = {'intent': {'scope': {}}, 'expected_identity': 'b' * 64}
        with patch('tests.test_installed_decisions_engine.http.client.HTTPConnection', return_value=connection), \
                patch('tests.test_installed_decisions_engine.socket.socket') as sock:
            self.assertIsNone(InstalledDecisionsEngine.wait_status(self, workspace, {'workflow': workflow},
                'a' * 32, end_ns=time.monotonic_ns() + 120_000_000_000))
        sock.return_value.settimeout.assert_called_once_with(20)
        connection.close.assert_called_once()




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
