"""Actual guardian schema and response rules with literal byte/read ports."""
import copy
import hashlib
import io
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (installed helper import path only)
from prfix import capture, core, ordinary_process as process, runtime_controls as rc


RAW = b'pure pin control'


def pin():
    row = {'sha256': hashlib.sha256(RAW).hexdigest(), 'size': len(RAW)}
    return {'version': 1, 'kind': 'cf-ordinary-guardian-pin-v1',
            'protocol': '__agent_workflow_guardian_v1',
            'guardians': {'amd64': row, 'arm64': copy.deepcopy(row)}}


def envelope():
    context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
        'attempt_id': 'fixture-attempt', 'attempt': 1, 'generation': 1,
        'operation_key': 'fixture-operation', 'execution_fingerprint': 'f' * 64}
    owner = {'run_id': 'b' * 32, 'generation': 3}
    return {'protocol': 'action-v1', 'phase': 'execute', 'context': context,
        'runtime_owner': owner, 'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'c' * 64},
        'input': {'operation': 'prepare', 'payload': {}},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 5_000_000_000,
            'scope': {'phase': 'execute', 'context': {key: value for key, value in context.items()
                if key not in ('execution_fingerprint', 'credential_refs')}, 'runtime_owner': copy.deepcopy(owner)}}}


class MemoryGuardian:
    def __init__(self, raw):
        self.stream = io.BytesIO(raw)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stream.close()

    def fileno(self):
        return 73

    def readable(self):
        return True

    def readinto(self, buffer):
        return self.stream.readinto(buffer)


class GuardianPinRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('guardian pin rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        for target, value in (('time.monotonic', 1.0), ('time.monotonic_ns', 1_000_000_000)):
            clock = patch(target, return_value=value)
            clock.start()
            self.addCleanup(clock.stop)

    def guardian(self, value, *, machine='x86_64', system='Linux', valid_file=False):
        resource = Path(process.__file__).with_name('ordinary_guardian.json')
        def read(path):
            self.assertEqual(path, resource)
            return core.canonical(value)
        def descriptor(path, flags):
            self.assertEqual(path, process._GUARDIAN)
            self.assertEqual(flags, process.os.O_RDONLY | process.os.O_NOFOLLOW | process.os.O_CLOEXEC)
            if not valid_file:
                raise AssertionError('invalid guardian pin opened its executable')
            return 73
        with patch.object(Path, 'read_bytes', read), \
                patch.object(process.platform, 'system', return_value=system), \
                patch.object(process.platform, 'machine', return_value=machine), \
                patch.object(process.os, 'open', side_effect=descriptor) as opened, \
                patch.object(process.os, 'fdopen', return_value=MemoryGuardian(RAW)), \
                patch.object(process.os, 'fstat', return_value=SimpleNamespace(
                    st_mode=stat.S_IFREG | 0o555, st_size=len(RAW))):
            result = process._guardian()
            self.assertEqual(opened.call_count, 1)
            return result

    def test_supported_architectures_validate_the_real_pin_and_binary_digest(self):
        for machine in ('x86_64', 'aarch64'):
            with self.subTest(machine=machine):
                self.assertEqual(self.guardian(pin(), machine=machine, valid_file=True), process._GUARDIAN)

    def test_pin_schema_and_both_architecture_records_refuse_before_binary_read(self):
        injuries = [None, [], {}, {**pin(), 'version': True}, {**pin(), 'version': 2},
                    {**pin(), 'kind': 'foreign'}, {**pin(), 'protocol': 'foreign'}, {**pin(), 'extra': True}]
        missing = pin(); missing.pop('protocol'); injuries.append(missing)
        missing = pin(); missing['guardians'].pop('arm64'); injuries.append(missing)
        extra = pin(); extra['guardians']['foreign'] = copy.deepcopy(extra['guardians']['amd64']); injuries.append(extra)
        for arch in ('amd64', 'arm64'):
            for row in (None, [], {}, {'sha256': '0' * 64, 'size': True},
                        {'sha256': '0' * 64, 'size': 0}, {'sha256': '0' * 64, 'size': (16 << 20) + 1},
                        {'sha256': 'g' * 64, 'size': 1}, {'sha256': '0' * 63, 'size': 1},
                        {'sha256': '0' * 64, 'size': 1, 'extra': True}):
                value = pin(); value['guardians'][arch] = row; injuries.append(value)
        for index, value in enumerate(injuries):
            with self.subTest(injury=index), self.assertRaises((ValueError, rc.RuntimeUnavailable)):
                self.guardian(value)

    def test_unsupported_platform_or_architecture_refuses(self):
        for system, machine in (('Darwin', 'x86_64'), ('Linux', 'foreign')):
            with self.subTest(system=system, machine=machine), self.assertRaises(ValueError):
                self.guardian(pin(), system=system, machine=machine)

    def invoke(self, output=None, error=None, *, expired=False):
        request = envelope()
        root = Path('/unit/repository')
        with patch.object(Path, 'resolve', return_value=root), \
                patch.object(capture, '_run_original_helper', return_value=output, side_effect=error) as run:
            if expired:
                def receive(*args):
                    process.time.monotonic.return_value = 4.0
                    return output
                run.side_effect = receive
            return process.invoke('invoke', request, root=root)

    def test_transport_failure_never_synthesizes_effect_free_or_completed_response(self):
        for error in (TimeoutError('original end'), capture.CommandFailed('fixed helper', 125, b'partial')):
            with self.subTest(error=type(error).__name__), self.assertRaises(type(error)) as failure:
                self.invoke(error=error)
            self.assertIs(failure.exception, error)
        self.assertIsNone(capture._READ_END.get())

    def test_response_requires_exact_protocol_phase_valid_json_and_unexpired_end(self):
        valid = b'{"protocol":"action-v1","phase":"execute","result":{"status":"waiting"}}'
        self.assertEqual(self.invoke(valid), {'protocol': 'action-v1', 'phase': 'execute',
                                            'result': {'status': 'waiting'}})
        for output in (b'{', b'[]', b'{"protocol":"foreign","phase":"execute"}',
                       b'{"protocol":"action-v1","phase":"reconcile"}',
                       b'{"protocol":"action-v1","phase":"execute","phase":"execute"}'):
            with self.subTest(output=output), self.assertRaises(ValueError):
                self.invoke(output)
        with self.assertRaisesRegex(ValueError, 'expired'):
            self.invoke(valid, expired=True)
        self.assertIsNone(capture._READ_END.get())
