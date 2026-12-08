"""Native-loss association, state and command policies over literal memory ports."""
from contextlib import contextmanager
import copy
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests import onboard_native_loss_component as source
from tests import test_installed_onboard_native_loss_engine_runtime as prepared


class MemoryRows:
    def __init__(self, rows): self.rows = rows
    def __iter__(self): return iter(self.rows)
    def fetchall(self): return self.rows
    def fetchone(self): return self.rows[0]


def literal_native():
    identity, plan = 'b' * 64, 'c' * 64
    return {'identity': identity, 'entry': 'workflows/configure-onboard.yml',
        'engine': {'plan_sha256': plan, 'source_sha256': identity,
                   'build': {'commit': 'a' * 40, 'dirty': 'false'}},
        'selection': {'workspace': '/memory/workspace', 'native_role': 'native', 'envelope': {
            'request_id': 'dispatch-session-' + 'd' * 64,
            'package': {'binding': {'skill': 'dk-repo-onboard', 'workflow': 'workflows/configure-onboard.yml',
                                   'digest': 'e' * 64}}}}}


def literal_association():
    request_id, correlation = 'public-onboard', 'retained-correlation'
    admission_id = 'dispatch-session-' + hashlib.sha256(json.dumps([request_id, correlation], separators=(',', ':')).encode()).hexdigest()
    scope = {'request_id': request_id, 'skill': 'dk-repo-onboard', 'workspace': '/memory/workspace',
             'request_digest': 'a' * 64, 'original_digest': 'b' * 64, 'host_digest': 'c' * 64}
    dispatch = {'version': 1, 'skill': scope['skill'], 'request_id': request_id, 'admission_id': admission_id,
        'correlation_key': correlation, 'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
        'native_role': 'native', 'purpose': 'workflow', 'result_workflow': 'workflows/configure-onboard.yml',
        'result_job': 'onboard', 'result_step': 0}
    binding = {'dispatch': dispatch, 'digest': 'd' * 64}
    capture = {'root': 'e' * 32, 'workspace': scope['workspace'], 'request_id': admission_id,
               'binding': binding, 'native_plan_sha256': 'f' * 64}
    outer = {'kind': 'installed_outer_request', 'schema_version': 1, 'scope': copy.deepcopy(scope)}
    session = {'kind': 'installed_session_request', 'schema_version': 1, 'attempted': True,
        'session': {'intent': {'scope': copy.deepcopy(scope), 'derived_digest': binding['digest']},
                    'expected_identity': 'f' * 64, 'expected_pure_identity': 'f' * 64,
                    **{key: dispatch[key] for key in ('correlation_key', 'native_role', 'purpose',
                                                     'result_workflow', 'result_job', 'result_step')}}}
    return capture, request_id, outer, session


class MemoryRules(unittest.TestCase):
    def setUp(self):
        for owner, name in ((Path, 'read_text'), (Path, 'read_bytes'), (subprocess, 'Popen'),
                            (subprocess, 'run'), (sqlite3, 'connect')):
            self.enterContext(patch.object(owner, name, new=lambda *args, **kwargs: self.fail('unexpected I/O')))


class NativeLossRules(MemoryRules):
    def test_public_internal_admission_scope_and_root_association_rules(self):
        baseline = literal_association()
        self.assertEqual(source.public_association(*baseline)['root'], 'e' * 32)
        for injury in ('foreign-internal', 'missing-admission', 'mixed-admission', 'foreign-public',
                'mixed-public-scope', 'mixed-session-scope', 'foreign-provenance', 'missing-provenance',
                'foreign-plan', 'foreign-derived', 'attempted', 'dispatch-version', 'result-job'):
            current, request_id, outer, session = copy.deepcopy(baseline)
            dispatch = current['binding']['dispatch']
            if injury == 'foreign-internal': current['request_id'] = 'dispatch-session-' + '0' * 64
            elif injury == 'missing-admission': dispatch.pop('admission_id')
            elif injury == 'mixed-admission': dispatch['admission_id'] = current['request_id'] = 'dispatch-session-' + '0' * 64
            elif injury == 'foreign-public': dispatch['request_id'] = 'foreign'
            elif injury == 'mixed-public-scope': outer['scope']['request_id'] = 'foreign'
            elif injury == 'mixed-session-scope': session['session']['intent']['scope']['host_digest'] = '0' * 64
            elif injury == 'foreign-provenance': dispatch['source_digest'] = '0' * 64
            elif injury == 'missing-provenance': dispatch.pop('workspace_digest')
            elif injury == 'foreign-plan': session['session']['expected_identity'] = '0' * 64
            elif injury == 'foreign-derived': session['session']['intent']['derived_digest'] = '0' * 64
            elif injury == 'attempted': session['attempted'] = 1
            elif injury == 'dispatch-version': dispatch['version'] = 2
            else: session['session']['result_job'] = 'foreign'
            with self.subTest(injury=injury), self.assertRaises((AssertionError, KeyError)):
                source.public_association(current, request_id, outer, session)

    def test_ordinary_native_record_requires_public_entry_source_identity_and_role(self):
        original = literal_native()
        actual = source.ordinary_record(original, 'c' * 64)
        self.assertEqual(actual['binding']['skill'], 'dk-repo-onboard')
        for injury in ('boundary', 'identity', 'entry', 'role', 'workflow', 'plan'):
            changed = copy.deepcopy(original)
            if injury == 'boundary': changed['selection']['envelope']['boundary_identity'] = 'foreign'
            elif injury == 'identity': changed['identity'] = '0' * 64
            elif injury == 'entry': changed['selection']['envelope']['package']['binding']['skill'] = 'dk-pr-fix'
            elif injury == 'workflow': changed['selection']['envelope']['package']['binding']['workflow'] = 'workflows/main.yml'
            elif injury == 'plan': changed['engine']['plan_sha256'] = '0' * 64
            else: changed['selection']['native_role'] = 'foreign'
            with self.subTest(injury=injury), self.assertRaises(AssertionError):
                source.ordinary_record(changed, 'c' * 64)

    def test_remaining_uses_original_end_caps_each_command_and_refuses_expiry_or_wrong_types(self):
        self.assertEqual(source.remaining(300, 271), 29)
        self.assertEqual(source.remaining(300, 1), 30)
        self.assertEqual(source.remaining(300, 299.5), .5)
        self.assertEqual(source.remaining(300, 1, 10), 10)
        for end, now, maximum in ((300, 300, 30), (300, 301, 30), (300, 1, 31),
                (300, 1, 0), (True, 0, 30), (300, True, 30), ('300', 1, 30)):
            with self.subTest(end=end, now=now, maximum=maximum), self.assertRaises(AssertionError):
                source.remaining(end, now, maximum)

    @contextmanager
    def literal_source(self):
        input_path = source.ROOT / 'literal/input.py'
        raw = b'literal closed source bytes'
        value = {'format': 'cf-completed-onboard-native-total-loss-current-source-v1',
                 'runtime_qualified': False, 'runtime_approved': False, 'release_qualified': False,
                 'cli': None, 'engine': None, 'tuple': None, 'receipt': None,
                 'sources': {'literal/input.py': hashlib.sha256(raw).hexdigest()}}
        documents = {source.MANIFEST: json.dumps(value).encode(), input_path: raw}
        with patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda path: documents[path]), \
             patch.object(Path, 'resolve', autospec=True, side_effect=lambda path: path), \
             patch.object(Path, 'is_file', return_value=True):
            yield value, documents

    def test_closed_source_and_qualification_hold_preserve_all_authority_flags(self):
        with self.literal_source() as (original, documents):
            self.assertEqual(source.closed_source(), original)
            for environment in ({}, {'CF_ONBOARD_NATIVE_TOTAL_LOSS_COMPONENT': '1', 'CF_PLAN_ENGINE': '/foreign'}):
                with self.subTest(environment=environment), self.assertRaisesRegex(RuntimeError, 'HOLD'):
                    source.qualify(environment)
            for field in ('format', 'runtime_qualified', 'runtime_approved', 'release_qualified', 'cli', 'engine', 'tuple', 'receipt'):
                changed = copy.deepcopy(original); changed[field] = 'foreign'
                documents[source.MANIFEST] = json.dumps(changed).encode()
                with self.subTest(field=field), self.assertRaises(AssertionError): source.closed_source()
            documents[source.MANIFEST] = json.dumps(original).encode()
            documents[source.ROOT / 'literal/input.py'] += b' changed'
            with self.assertRaisesRegex(AssertionError, 'closed input changed'): source.closed_source()

    def test_actual_constructor_holds_before_state_timer_or_process(self):
        with self.literal_source(), \
             patch.dict(os.environ, {'CF_ONBOARD_NATIVE_TOTAL_LOSS_COMPONENT': '1', 'CF_PLAN_ENGINE': '/foreign'}, clear=True), \
             patch.object(tempfile, 'TemporaryDirectory') as directory, \
             patch.object(signal, 'setitimer') as timer, \
             patch.object(subprocess, 'run') as command, patch.object(subprocess, 'Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError, 'HOLD'):
                prepared.InstalledOnboardNativeLossEngine.setUp(SimpleNamespace())
            directory.assert_not_called(); timer.assert_not_called()
            command.assert_not_called(); spawn.assert_not_called()

    def test_command_verbs_timeout_response_and_retention_use_original_end(self):
        case = SimpleNamespace(cli='/fixed-cli', environment={'FIXTURE': 'literal'}, alarm_started=100)
        with patch.object(Path, 'resolve', autospec=True, side_effect=lambda path: path):
            engine = source.StockRecoveryEngine(case, Path('/memory/workspace'))
        records = []
        engine.retain = lambda record: records.append(copy.deepcopy(record))
        for stdout, code in ((b'{"database":"original"}', 0), (b'not-json', 0), (b'{"error":"refused"}', 1)):
            result = subprocess.CompletedProcess(['/fixed-cli', 'backup'], code, stdout, b'actual diagnostic')
            with self.subTest(code=code, stdout=stdout), patch.object(source.time, 'monotonic', return_value=371), \
                 patch.object(source.subprocess, 'run', return_value=result) as command:
                if code:
                    with self.assertRaises(AssertionError): engine.command('backup', '/backup')
                elif stdout == b'not-json':
                    with self.assertRaises(json.JSONDecodeError): engine.command('backup', '/backup')
                else: self.assertEqual(engine.command('backup', '/backup'), {'database': 'original'})
                self.assertEqual(command.call_args.kwargs['timeout'], 29)
                self.assertEqual(command.call_args.args[0], ['/fixed-cli', 'backup', '--workspace', '/memory/workspace', '/backup'])
                self.assertEqual(records[-1]['original_local_end'], 400)
                self.assertEqual(records[-1]['stdout'], stdout.decode())
                self.assertEqual(records[-1]['returncode'], code)
        partial = subprocess.TimeoutExpired(['/fixed-cli', 'backup'], 29, output=b'partial', stderr=b'timed out')
        with patch.object(source.time, 'monotonic', return_value=371), \
             patch.object(source.subprocess, 'run', side_effect=partial):
            with self.assertRaises(subprocess.TimeoutExpired) as caught: engine.command('backup', '/backup')
            self.assertIs(caught.exception, partial)
        self.assertEqual((records[-1]['timed_out'], records[-1]['stdout'], records[-1]['stderr']), (True, 'partial', 'timed out'))
        with patch.object(source.time, 'monotonic', return_value=400), patch.object(source.subprocess, 'run') as command:
            with self.assertRaisesRegex(AssertionError, 'expired'): engine.command('backup', '/backup')
            command.assert_not_called()
        with patch.object(source.subprocess, 'run') as command:
            with self.assertRaisesRegex(AssertionError, 'no resume'): engine.command('resume', 'original')
            command.assert_not_called()
        self.assertEqual(engine.end, 400)


def literal_retained_records():
    unknown = dict.fromkeys(('input_tokens', 'cached_input_tokens', 'output_tokens', 'cost_usd'))
    run = {'id': 'a' * 32, 'origin_run_id': 'a' * 32, 'status': 'succeeded',
           'execution_generation': 1, 'native_plan_owner': 'original-owner', 'native_plan_sha': 'c' * 64,
           'normalized_usage': {**unknown, 'complete': False, 'cost_complete': False,
                                'invocations': 1, 'incomplete_invocations': 1}}
    capture = {'native_plan': {'sha256': 'c' * 64, 'source': {'origin_run_id': run['id']},
               'record': {'origin_run_id': run['id']}, 'occurrence': {'origin_run_id': run['id']}}}
    worker = {'id': 'worker-1', 'run_id': run['id'], 'session_id': 'session-1',
              'status': 'closed', 'task_turns': 8, 'remaining_turns': 7}
    attempt = {'id': 'attempt-1', 'run_id': run['id'], 'status': 'succeeded', 'number': 1}
    invocation = {'worker_id': worker['id'], 'task_attempt_id': attempt['id'], 'origin_run_id': run['id'],
                  'session_id': worker['session_id'], 'finished': True}
    observation = {**unknown, 'final': True, 'complete': False}
    return run, capture, worker, attempt, invocation, observation


class CapturedStateRules(MemoryRules):
    def test_retained_record_associations_completion_closed_turns_and_unknown_usage(self):
        for injury in ('valid', 'open', 'budget', 'unknown', 'invocation', 'attempt', 'foreign-root',
                       'private-owner', 'not-completed', 'schema', 'known-normalized', 'unfinished-invocation'):
            run, capture, worker, attempt, invocation, observation = literal_retained_records()
            if injury == 'open': worker['status'] = 'idle'
            if injury == 'budget': worker['remaining_turns'] = 8
            if injury == 'unknown': observation['cost_usd'] = 0
            if injury == 'invocation': invocation['task_attempt_id'] = 'foreign'
            if injury == 'attempt': attempt['number'] = 2
            if injury == 'foreign-root': run['origin_run_id'] = 'foreign'
            if injury == 'private-owner': run['native_plan_owner'] = 'foreign'
            if injury == 'not-completed': run['status'] = 'waiting'
            if injury == 'known-normalized': run['normalized_usage']['input_tokens'] = 0
            if injury == 'unfinished-invocation': invocation['finished'] = False
            tables = {'runs': [('a' * 32, 'succeeded', 'a' * 32, 1, 'original-owner', json.dumps(run), json.dumps(capture))],
                      'workers': [(json.dumps(worker),)], 'attempts': [(json.dumps(attempt),)],
                      'usage_invocations': [(json.dumps(invocation),)], 'usage_observations': [(json.dumps(observation),)]}
            def execute(sql):
                if sql == 'PRAGMA user_version': return MemoryRows([(14 if injury == 'schema' else 15,)])
                if sql.startswith('SELECT name FROM sqlite_master'): return MemoryRows([(name,) for name in sorted(tables)])
                if sql.startswith('SELECT * FROM "'): return MemoryRows(tables[sql.split('"')[1]])
                if sql == 'SELECT id,status,origin_id,generation,owner,record,snapshot FROM runs': return MemoryRows(tables['runs'])
                if sql.startswith('SELECT record FROM '): return MemoryRows(tables[sql.rsplit(' ', 1)[-1]])
                raise AssertionError(sql)
            database = SimpleNamespace(execute=execute, close=Mock())
            with self.subTest(injury=injury), \
                 patch.object(Path, 'resolve', autospec=True, side_effect=lambda path: path), \
                 patch.object(sqlite3, 'connect', return_value=database) as connect:
                if injury == 'valid':
                    result = source.retained(Path('/memory/control.db'))
                    self.assertEqual(result['root'], 'a' * 32)
                    self.assertEqual((result['consumed_turns'], result['remaining_turns']), (1, 7))
                    self.assertEqual(result['unknown_usage'], observation)
                    self.assertEqual(set(result['tables']), set(tables))
                else:
                    with self.assertRaises(AssertionError): source.retained(Path('/memory/control.db'))
                self.assertEqual(connect.call_args.args, ('file:///memory/control.db?mode=ro',))
                database.close.assert_called_once()

    def test_ordinary_capture_asset_reference_origin_entry_size_hash_and_public_record(self):
        state = Path('/memory/engine')
        for injury in ('valid', 'source-origin', 'record-id', 'entry-path', 'entry-kind', 'size', 'hash', 'boundary'):
            root = 'a' * 32
            record = literal_native()
            if injury == 'boundary': record['selection']['envelope']['boundary_identity'] = 'foreign'
            raw = json.dumps(record).encode()
            reference = {'origin_run_id': root, 'id': 'd' * 64,
                         'entries': [{'path': 'native-plan.json', 'kind': 'file', 'size': len(raw),
                                      'sha256': hashlib.sha256(raw).hexdigest()}]}
            native = {'sha256': 'c' * 64, 'record': reference,
                      'source': {'origin_run_id': root}, 'occurrence': {'origin_run_id': root}}
            if injury == 'source-origin': native['source']['origin_run_id'] = 'foreign'
            if injury == 'record-id': reference['id'] = 'not-a-digest'
            if injury == 'entry-path': reference['entries'][0]['path'] = '../native-plan.json'
            if injury == 'entry-kind': reference['entries'][0]['kind'] = 'symlink'
            if injury == 'size': reference['entries'][0]['size'] += 1
            if injury == 'hash': reference['entries'][0]['sha256'] = '0' * 64
            path = state / 'assets' / root / reference['id'] / 'files/native-plan.json'
            database = SimpleNamespace(execute=Mock(return_value=MemoryRows([(root, json.dumps({'native_plan': native}))])), close=Mock())
            with self.subTest(injury=injury), patch.object(sqlite3, 'connect', return_value=database), \
                 patch.object(Path, 'resolve', autospec=True, side_effect=lambda value: value), \
                 patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda value: raw if value == path else self.fail(str(value))):
                if injury == 'valid':
                    result = source.ordinary_capture(state)
                    self.assertEqual(result['root'], root)
                    self.assertEqual(result['record_sha256'], hashlib.sha256(raw).hexdigest())
                    self.assertEqual(result['binding']['skill'], 'dk-repo-onboard')
                else:
                    with self.assertRaises(AssertionError): source.ordinary_capture(state)
                database.close.assert_called_once()
