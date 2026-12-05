"""Private O1 journal protocol, real filesystem and canonical prepare; SCRIPTED engine ports.

No public ISSUE root, accepted row, native run or real package admission is created.
"""
from collections import Counter
import copy
import hashlib
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from test_admission import Fixture
from test_installed_plans import report
from cf_workflows import admission, derived_package, dk_pr_fix, installed_plans
from cf_workflows import installed_workflows, package, recovery, runtime_package

ENTRY = 'dk-issue-alternatives'
TARGET = 'workflows/issue-alternatives-repository.yml'


class ScriptedEngine:
    """Closed metadata ports only. No actual engine inspection or native acceptance."""
    def __init__(self, case):
        self.case = case
        self.calls = Counter()
        self.started = []
        self.lost_ack, self.found = False, True

    def package_identity(self, *, root):
        self.calls['package'] += 1
        self.case.assertEqual(root, self.case.port.workflow['intent']['derived_root'])
        return copy.deepcopy(self.case.port.identity)

    def inspect_workflow(self, *, workflow):
        self.calls['configured'] += 1
        _, original = self.case.journal._read(self.case.port)
        self.case.assertFalse(original['attempted'])
        return {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
                'selection_binding': 'actual-configured-runner', 'selected_role': 'selected',
                'selected_runtime': installed_plans.CODEX_RUNTIME, 'identity': '4' * 64}

    def projection(self, workflow):
        scope = workflow['intent']['scope']
        return {'version': 1, 'run_id': '5' * 32, 'status': 'succeeded',
            'package': copy.deepcopy(self.case.port.identity),
            'provenance': {'version': 1, 'request_id': scope['request_id'],
                'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': ENTRY, 'purpose': 'workflow'}}

    def start_workflow(self, *, workflow):
        self.calls['start'] += 1
        pointer, original = self.case.journal._read(self.case.port)
        self.case.assertTrue(original['attempted'])
        self.case.assertEqual(original['workflow'], workflow)
        self.case.assertEqual(pointer, self.case.journal._H.pointer(original))
        self.case.assertEqual(self.case.journal._H.request_digest(pointer['namespace'],
            original['issue']['request_reference']), original['issue']['request_document_sha256'])
        self.started.append(copy.deepcopy(workflow))
        if self.lost_ack:
            raise RuntimeError('SCRIPTED lost start acknowledgement')
        return self.projection(workflow)

    def lookup_workflow(self, *, workflow):
        self.calls['lookup'] += 1
        self.case.assertEqual(workflow, self.started[0])
        return {'found': True, 'retained': self.projection(workflow)} if self.found else {'found': False}

    def workflow_status(self, *, workflow, run_id):
        self.calls['status'] += 1
        return {'version': 1, 'workflow': self.projection(workflow),
                'plan_identity': workflow['expected_identity'], 'terminal': True, 'succeeded': True}

    def read_workflow_result(self, *, workflow, run_id):
        self.calls['result'] += 1
        return {**self.workflow_status(workflow=workflow, run_id=run_id), 'ready': True,
                'outputs': {'complete': False, 'ready': False, 'provisional': True, 'analysis': 'SCRIPTED'}}


class JournalFixture(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.home = self.base / 'state'
        environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.home)})
        environment.start(); self.addCleanup(environment.stop)
        self.request = {'repository': 'github.com/owner/repo', 'instructions': 'Compare the whole issue.',
                        'authorizations': {}, 'logical_run': 'original_issue'}
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.prepared = admission.prepare(request=self.request, configuration=None, invocation=None,
            deployment=self.deployment, roles=self.roles, roots=self.roots)
        self.assertEqual(self.prepared['preflight'], 'prepared', self.prepared)
        self.projection = dk_pr_fix.prepared_projection(self.prepared['prepared'], repository_only=True)
        files, _ = derived_package._files(self.install)
        source = admission.digest({name: [mode, hashlib.sha256(data).hexdigest()]
                                  for name, (mode, data) in files.items()})
        scope = {'version': 1, 'skill': ENTRY, 'request_id': 'original', 'workspace': str(self.repo),
                 'original_root': str(self.install), 'original_digest': source, 'host_digest': '2' * 64,
                 'request_digest': admission.digest(self.request)}
        self.context = {'version': 1, 'skill': ENTRY, 'scope': scope, 'request': {'inputs': {
            'schema_version': 1, 'kind': 'cf-workflows-admission', 'request': self.request,
            'deployment': self.deployment, 'configuration': None, 'phase': 'run'}}}
        self.engine = ScriptedEngine(self)
        # Function-local non-test fixture keeps the catalog ancestry closed.
        class PrivateIssue(installed_workflows._PublicWorkflowTransport):
            _entry, _scope_error = ENTRY, 'private ISSUE fixture only'

            def _outputs(self, result):
                return copy.deepcopy(result['outputs'])
        # OLD genuinely refuses its unsupported private ISSUE contract here.
        # No claim that OLD reaches the later journal-before-send assertion.
        self.port = PrivateIssue(self.context, self.engine, roots=self.roots, install=self.install)
        from cf_workflows import installed_issue_journal
        self.journal = installed_issue_journal

    def reserve(self):
        self.original = self.journal.reserve(self.port, self.projection)
        return self.original

    def bind_scripted_metadata(self):
        """Canonical local preparation + closed SCRIPTED metadata, never an admitted row/root."""
        original = self.reserve()
        inputs = copy.deepcopy(self.projection['inputs']); inputs['owner_nonce'] = original['issue']['nonce']
        scope = self.context['scope']
        key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                                'skill': ENTRY, 'target': TARGET})
        descriptor = package.parse_descriptor((self.install / 'plugin.yaml').read_bytes())
        self.port.identity = {'digest': '8' * 64, 'host_digest': scope['host_digest'],
            'name': admission.SUITE, 'version': descriptor['version'],
            'engine_version': descriptor['engine-version'], 'skill': ENTRY, 'workflow': TARGET}
        self.port.workflow = {'intent': {'scope': copy.deepcopy(scope),
            'derived_root': str(self.port.retained_root / 'packages' / key),
            'derived_digest': self.port.identity['digest'], 'inputs': inputs,
            'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}}}
        pure = report(original_package_digest=scope['original_digest'], derived_package_digest='8' * 64,
            host_digest=scope['host_digest'], request_digest=scope['request_digest'],
            workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            config_sha256='7' * 64, inputs_digest=installed_plans.inputs_digest(inputs),
            boundaries=[{'coordinate': TARGET + '/prepare/prepare', 'kind': 'container',
                         'identity': '3' * 64, 'status': 'pending_execution_admission'}], occurrences=[])
        pure['identity'] = admission.digest(pure)
        self.port.pure = pure
        self.port.prepared_digest = self.prepared['prepared_digest']
        self.port.workflow['expected_pure_identity'] = pure['identity']
        self.prepared['state'] = {'namespace': original['issue']['namespace'],
            'request': self.projection['request_reference'], 'request_document': self.projection['request_document']}

    def bytes(self):
        pointer, original = self.journal._read(self.port)
        return pointer, original, self.journal._H.content(pointer['namespace'], pointer['attempt_ref']), \
            self.journal._H.content(self.port.retained_root, self.journal._index_relative(self.port))


class OriginalJournal(JournalFixture):
    def test_reply_contract_tracks_the_canonical_helper_implementation(self):
        import json
        import dk_pr_fix  # Installed helper import setup, shared with the original reply fixture.
        from prfix.core import digest
        from prfix.prepare import _helper_manifest

        fixture = Path(__file__).parent / 'fixtures/public_entry_reply'
        contract_bytes = (fixture / 'contract.json').read_bytes()
        contract = json.loads(contract_bytes)
        manifest = json.loads((fixture / 'manifest.json').read_bytes())
        self.assertEqual(contract['implementation'],
                         digest(_helper_manifest(package.ROOT / 'workflows/helpers')))
        self.assertEqual(manifest['files']['contract.json'], hashlib.sha256(contract_bytes).hexdigest())
        self.assertEqual(self.engine.calls, Counter())

    def test_original_is_durable_before_one_send_and_lost_ack_is_lookup_only(self):
        self.bind_scripted_metadata()
        reserved = copy.deepcopy(self.original)
        self.assertEqual(self.reserve(), reserved)
        self.engine.lost_ack = True
        self.assertTrue(self.port.execute(self.prepared)['uncertain'])
        before = self.bytes()
        self.engine.found = False
        self.assertTrue(self.port.resume()['uncertain'])
        self.engine.found = True
        self.assertEqual(self.port.resume()['status'], 'settled')
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['configured'], 1)
        self.assertEqual(self.engine.calls['lookup'], 2)
        self.assertEqual(before[1]['issue'], reserved['issue'])

    def test_under_lock_existing_attempt_wins_over_stale_preparation(self):
        self.bind_scripted_metadata()
        self.assertIsNone(self.port.resume())
        self.engine.lost_ack = True
        self.assertTrue(self.port.execute(self.prepared)['uncertain'])
        calls = self.engine.calls.copy()
        self.port.prepared_digest = '9' * 64
        self.port.workflow['intent']['inputs']['turns'] += 1
        # The under-lock existing attempted record must replace this stale local
        # proposal before configured inspection; the original lookup is unchanged.
        self.assertEqual(self.port.execute(self.prepared)['status'], 'settled')
        self.assertEqual(self.engine.calls['configured'], calls['configured'])
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['lookup'], calls['lookup'] + 1)


class OriginalHolds(JournalFixture):
    def test_missing_or_tampered_original_request_refuses_before_all_engine_ports(self):
        self.bind_scripted_metadata(); self.port.execute(self.prepared)
        pointer, original, journal_bytes, index_bytes = self.bytes()
        path = Path(pointer['namespace']) / original['issue']['request_reference']
        raw = path.read_bytes()
        for injury in ('missing', 'tampered'):
            with self.subTest(injury=injury):
                if injury == 'missing': path.unlink()
                else: path.write_bytes(raw + b' ')
                before = self.engine.calls.copy()
                for call in (self.port.resume, lambda: self.port.execute(self.prepared)):
                    with self.assertRaises((ValueError, OSError)): call()
                self.assertEqual(self.engine.calls, before)
                self.assertEqual(self.journal._H.content(pointer['namespace'], pointer['attempt_ref']), journal_bytes)
                self.assertEqual(self.journal._H.content(self.port.retained_root,
                    self.journal._index_relative(self.port)), index_bytes)
                path.write_bytes(raw); path.chmod(0o600)
        self.assertEqual(self.port.resume()['status'], 'settled')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_partial_pair_foreign_input_and_unsafe_record_never_remint(self):
        self.reserve(); pointer, original, raw, index = self.bytes()
        path = self.port.retained_root / self.journal._index_relative(self.port)
        for injury in ('missing', 'mode', 'hardlink', 'foreign_input'):
            with self.subTest(injury=injury):
                if injury == 'missing': path.unlink()
                elif injury == 'mode': path.chmod(0o644)
                elif injury == 'hardlink': os.link(path, self.base / 'index-link')
                else: self.port.context['request']['inputs']['phase'] = 'foreign'
                before = self.engine.calls.copy()
                with self.assertRaises((ValueError, OSError)):
                    self.journal.reserve(self.port, self.projection)
                self.assertEqual(self.engine.calls, before)
                self.assertEqual(self.journal._H.content(pointer['namespace'], pointer['attempt_ref']), raw)
                if injury == 'missing': path.write_bytes(index); path.chmod(0o600)
                elif injury == 'mode': path.chmod(0o600)
                elif injury == 'hardlink': (self.base / 'index-link').unlink()
                else: self.port.context['request']['inputs']['phase'] = 'run'
        self.assertEqual(self.reserve(), original)
        self.assertEqual(self.engine.calls, Counter())


    def test_closed_reader_refuses_unsafe_bytes_types_and_paths_without_ports(self):
        self.reserve(); pointer, original, raw, index = self.bytes()
        path = self.port.retained_root / self.journal._index_relative(self.port)
        foreign = self.base / 'foreign-record'; foreign.write_bytes(index)
        for injury in ('duplicate_json', 'noncanonical', 'unknown_field', 'bool_version',
                       'oversized', 'linked', 'fifo', 'directory_mode'):
            with self.subTest(injury=injury):
                if injury == 'duplicate_json': path.write_bytes(b'{"schema_version":1,"schema_version":1}')
                elif injury == 'noncanonical': path.write_bytes(index + b'\n')
                elif injury == 'unknown_field': path.write_bytes(self.journal._H.canonical({**pointer, 'foreign': True}))
                elif injury == 'bool_version': path.write_bytes(self.journal._H.canonical({**pointer, 'schema_version': True}))
                elif injury == 'oversized': path.write_bytes(b'x' * ((1 << 20) + 1))
                elif injury == 'linked': path.unlink(); path.symlink_to(foreign)
                elif injury == 'fifo': path.unlink(); os.mkfifo(path, 0o600)
                else: self.port.retained_root.chmod(0o755)
                with self.assertRaises((ValueError, OSError)):
                    self.journal._read(self.port)
                self.assertEqual(self.engine.calls, Counter())
                self.port.retained_root.chmod(0o700)
                path.unlink(); path.write_bytes(index); path.chmod(0o600)
        self.assertEqual(self.bytes()[2:], (raw, index))

    def test_held_parent_detects_directory_swap_before_and_after_leaf_open(self):
        self.reserve(); pointer, original, raw, index = self.bytes()
        root = Path(pointer['namespace']); relative = pointer['attempt_ref']
        original_open = os.open
        for phase in ('before', 'after'):
            with self.subTest(phase=phase):
                parent = root / 'issue-original-attempts'; saved = parent.with_name('owned-saved')
                replaced = False
                def replace():
                    nonlocal replaced
                    parent.rename(saved); parent.mkdir(mode=0o700)
                    path = parent / Path(relative).name; path.write_bytes(raw); path.chmod(0o600)
                    replaced = True
                def opening(name, *args, **kwargs):
                    leaf = name == Path(relative).name and 'dir_fd' in kwargs
                    if leaf and phase == 'before': replace()
                    descriptor = original_open(name, *args, **kwargs)
                    if leaf and phase == 'after': replace()
                    return descriptor
                try:
                    with patch.object(self.journal._H.os, 'open', opening):
                        with self.assertRaises(ValueError): self.journal._H.read(root, relative)
                    self.assertTrue(replaced)
                    self.assertEqual(self.engine.calls, Counter())
                finally:
                    if replaced: shutil.rmtree(parent); saved.rename(parent)
                self.assertEqual(self.bytes()[2:], (raw, index))


class OriginalRecovery(JournalFixture):
    def test_reserved_original_backup_restore_and_attempted_package_absence_stays_hold(self):
        self.reserve(); before = self.bytes()
        namespace = Path(before[0]['namespace'])
        workspace = hashlib.sha256(str(self.repo).encode()).hexdigest()
        self.journal.audit_graph(self.home / 'cf-workflows/installed-sessions', {workspace: namespace})
        manifest = recovery.backup(self.home, self.base / 'backup', install=self.install)
        self.assertTrue(any('issue-original-attempts/' in p for p in manifest['files']))
        shutil.rmtree(self.home)
        recovery.restore(self.base / 'backup', self.home, install=self.install)
        self.assertEqual(self.bytes(), before)
        self.bind_scripted_metadata(); self.port.execute(self.prepared)
        # The real public descriptor/issue root is deliberately absent until G.
        # Original complete package validation MUST reject rather than bless the
        # scripted metadata used above as actual engine/package qualification.
        with self.assertRaises((ValueError, OSError)):
            recovery.backup(self.home, self.base / 'no-attempted-package', install=self.install)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_symbolic_graph_rejects_orphan_and_foreign_index_without_engine_ports(self):
        self.reserve(); pointer, original, raw, index = self.bytes()
        namespace = Path(pointer['namespace']); workspace = hashlib.sha256(str(self.repo).encode()).hexdigest()
        path = self.port.retained_root / self.journal._index_relative(self.port)
        before = self.engine.calls.copy(); path.unlink()
        with self.assertRaises(ValueError):
            self.journal.audit_graph(self.home / 'cf-workflows/installed-sessions', {workspace: namespace})
        path.write_bytes(index); path.chmod(0o600)
        with self.assertRaises(ValueError):
            self.journal.audit_graph(self.home / 'cf-workflows/installed-sessions', {'0' * 64: namespace})
        self.assertEqual(self.engine.calls, before)
        self.assertEqual(self.bytes()[2:], (raw, index))
