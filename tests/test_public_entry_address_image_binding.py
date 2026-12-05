"""Finite source/evidence/witness contracts; no generated-host runtime in unit tests."""
import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix
from tests import public_entry_address_fixture as original
from tests.ci_grant_witness import identity, closed_schedule
from tests.public_entry_address_component import AddressCodexTerminal
from tests.public_entry_address_image_component import (AddressImageCodexTerminal, AddressImageFixture,
    CASE, FIXTURE, commands)
from tests import public_entry_address_image_prerequisite as prerequisite
from tests.test_ci_grant_witness import Fixture as WitnessFixture
from tests.test_public_entry_address_image import stub, WORLD
from tests.test_public_entry_address_runtime import HelperFixture, endpoint_module

import action
from prfix import capture
from prfix.core import STATE_ENV, read_artifact, state_directory
from prfix.prepare import _validate_commit_identity

EVIDENCE = Path(__file__).parent / 'fixtures/public_entry_address_image_prerequisite'


class OwnedHelper(HelperFixture):
    """Existing helper operations with canonical state and only a low-level gh port."""
    def __init__(self, root, case):
        self.fixture_writer = threading.Lock()
        self.base = Path(root); self.workspace = self.base / 'workspace'; self.workspace.mkdir()
        original.seed(self.workspace)
        for key, value in (('user.name', 'F03c Fixture'), ('user.email', 'fixture@example.invalid'), ('commit.gpgsign', 'false')):
            subprocess.run(['git', 'config', '--local', key, value], cwd=self.workspace, check=True, timeout=2)
        (self.workspace / '.fixture-observations').mkdir(mode=0o700)
        self.state_home = self.base / 'state-home'
        self.namespace = dk_pr_fix.state_namespace(self.state_home, self.workspace)
        self.namespace.mkdir(mode=0o700, parents=True)
        self.environment = patch.dict(os.environ, {STATE_ENV: str(self.namespace)})
        self.environment.start()
        state_directory(self.workspace, create=True)
        self.provider = capture.GitHub(self.workspace); self.actions = []; self.number = 0
        self.protocol, self.read_protocol, self.hold = endpoint_module()
        self.modules = patch.dict(sys.modules, {'hold_protocol': self.hold, 'read_terminal': self.read_protocol})
        self.modules.start(); self.original_run = capture.run
        self.port = patch.object(capture, 'run', side_effect=self.command); self.port.start()
        self.case = case; self.raw_calls = []
        try:
            request = {**original.REQUEST, 'logical_run': 'address-contract'}
            raw = admission.canonical(request); ref = 'requests/' + original.digest(raw) + '.json'
            (self.namespace / 'requests').mkdir(); (self.namespace / ref).write_bytes(raw)
            snap = self.operation('snapshot_request', {'request': ref})
            self.prepared = self.operation('prepare', {'snapshot': snap['snapshot'], 'controls': {
                'tasks': original.SKILLS, 'finalizers': [], 'reviewers': [],
                'adapters': self.protocol.CONTRACT['adapters'], 'turns': 8}})
            self.plan_ref = self.prepared['plan']; self.plan = read_artifact(self.workspace, self.plan_ref)
            self.ledger = self.namespace / 'runs' / (original.digest(b'address-contract') + '.sqlite')
        except BaseException:
            self.close()
            raise

    def command(self, root, argv, data=None, *, env=None, **bounds):
        if argv[:1] == ['git']:
            return self.original_run(root, argv, data, env=env, **bounds)
        if root != self.workspace or argv[:1] != ['gh']:
            raise AssertionError('unexpected command port')
        if not hasattr(self, 'witness'):
            # Finite collector linkage only: no engine constructor/accepted engine SQL.
            c = AddressImageCodexTerminal.__new__(AddressImageCodexTerminal)
            c.case = self.case; c.base = self.base; c.base_identity = identity(self.base.lstat())
            c.workspace = self.workspace; c.namespace = self.namespace
            c.environment = {'XDG_STATE_HOME': str(self.state_home)}
            c.evidence = self.base / 'evidence'; c.evidence.mkdir(mode=0o700)
            c.evidence_identity = identity(c.evidence.lstat())
            c.receipt = {}; c.reservation = None; c.witnesses = []; c.final_attempted = False
            c.eligible = False; c.preserve_reason = None; c.deadline = time.monotonic() + 10
            c.cleanup_end = c.stopped_end = None
            descriptor = self.workspace / '.fixture-observations/scenario.json'
            descriptor.write_bytes((FIXTURE / (CASE + '.descriptor.json')).read_bytes()); descriptor.chmod(0o444)
            self.case.assertEqual(admission.load_json((self.namespace / dk_pr_fix.STATE_MARKER).read_bytes()),
                                  {'format': dk_pr_fix.STATE_FORMAT})
            self.case.assertFalse((self.namespace / 'fixture-observations').exists())
            print('ADDRESS_RESERVATION_BEFORE_FIRST_GH', self.namespace, flush=True)
            c.reserve_fixture_witness(CASE, commands())
            self.witness = c
        with self.fixture_writer:
            self.raw_calls.append({'argv': argv, 'data': (data or b'').decode()})
            return stub.execute(argv[1:], data or b'', descriptor=self.witness.reservation['descriptor'],
                                manifests=FIXTURE, log=self.witness.reservation['log'])


class AddressImageBinding(WitnessFixture):
    def setUp(self):
        super().setUp()
        self.root = Path(self.storage.name) / 'owned'; self.root.mkdir(mode=0o700)

    def helper(self, name):
        root = self.root / name; root.mkdir(mode=0o700)
        h = OwnedHelper(root, self); self.addCleanup(h.close)
        return h

    def test_actual_image_seed_has_local_identity_without_changing_original_commits(self):
        environment = {'PATH': os.defpath, 'HOME': str(self.root / 'empty-home'),
            'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
            'GIT_CONFIG_COUNT': '0', 'GIT_CONFIG_PARAMETERS': '', 'GIT_TEMPLATE_DIR': '',
            'LANG': 'C.UTF-8', 'LC_CTYPE': 'C.UTF-8'}
        reference, workspace = self.root / 'reference', self.root / 'actual-image'
        def git(root, *argv, success=True):
            result = subprocess.run(['git', *argv], cwd=root, env=environment,
                                    capture_output=True, timeout=2)
            if success:
                self.assertEqual(result.returncode, 0, result.stderr)
            return result
        def history(root, commits):
            return {'head': git(root, 'rev-parse', 'HEAD').stdout,
                'tree': git(root, 'rev-parse', 'HEAD^{tree}').stdout,
                'status': git(root, 'status', '--porcelain').stdout,
                'commits': {name: git(root, 'cat-file', 'commit', commits[name]).stdout
                            for name in ('base', 'head')},
                'source': (root / 'source.txt').read_bytes()}
        with patch.dict(os.environ, environment, clear=True):
            expected = original.seed(reference)
            before = history(reference, expected)
            self.assertEqual(git(reference, 'config', '--global', '--get', 'user.name',
                                 success=False).returncode, 1)
            with self.assertRaisesRegex(ValueError, 'repository-local Git user.name and user.email'):
                _validate_commit_identity(reference)
            with patch.object(original, 'seed', wraps=original.seed) as seeded:
                actual = AddressImageFixture.seed(workspace)
            self.assertEqual(actual, expected)
            self.assertEqual(history(workspace, actual), before)
            self.assertEqual(before['status'], b'')
            # This real writing-helper guard fails with the old runtime seed.
            self.assertIsNone(_validate_commit_identity(workspace))
            seeded.assert_called_once_with(workspace)
            for key, value in (('user.name', b'F03c Fixture'),
                               ('user.email', b'fixture@example.invalid')):
                self.assertEqual(git(workspace, 'config', '--local', '--get', key).stdout.strip(), value)
                self.assertEqual(git(workspace, 'config', '--global', '--get', key,
                                     success=False).returncode, 1)
            self.assertEqual(history(workspace, actual), before)
            print('ADDRESS_IMAGE_SEED_IDENTITY ' + json.dumps({
                'commits': actual, 'head': before['head'].decode().strip(),
                'tree': before['tree'].decode().strip(), 'tracked_status': '',
                'commit_bodies': {key: value.decode() for key, value in before['commits'].items()},
                'validator': 'genuine original helper passed', 'global_identity': 'absent',
                'original_seed_calls': seeded.call_count}, sort_keys=True))

    def test_fixed_eight_file_evidence_and_consumer_source_binding(self):
        directory = self.root / 'prerequisite'; directory.mkdir(mode=0o700)
        for name in prerequisite.EVIDENCE:
            path = directory / name; path.write_bytes((EVIDENCE / name).read_bytes()); path.chmod(0o600)
        facts = prerequisite.content_prerequisite(directory, Path(__file__).parents[1])
        self.assertEqual(len(facts['content_files']), 8); self.assertFalse(facts['application_runtime_qualified'])
        documents = {name: admission.load_json((directory / name).read_bytes()) for name in prerequisite.EVIDENCE}
        injuries = [
            ('phase-B-receipt.json', lambda v: v.update(status='PASS_SEVEN_FILES_CONTENT_ONLY')),
            ('phase-B-receipt.json', lambda v: v['content']['files'].pop('/fixture/address/address-empty-v1.json')),
            ('phase-B-receipt.json', lambda v: v.update(image_id='sha256:' + '0' * 64)),
            ('phase-B-receipt.json', lambda v: v.update(owned_CID='1' * 64)),
            ('phase-B-receipt.json', lambda v: v.update(application_runtime_qualification=True)),
            ('phase-A-receipt.json', lambda v: v['source'].update(commit='0' * 40)),
            ('phase-A-receipt.json', lambda v: v.update(config_sha256='0' * 64)),
            ('phase-A-receipt.json', lambda v: v.update(automatic_retries=1)),
            ('phase-A-receipt.json', lambda v: v['cleanup_evidence']['external_after']['ids'].pop()),
            ('root-phase-A-acceptance.json', lambda v: v.update(receipt_sha256='0' * 64)),
            ('root-phase-B-acceptance.json', lambda v: v.update(application_runtime_qualified=True)),
            ('root-phase-B-acceptance.json', lambda v: v.update(actual_CID_absent_after_rm=False)),
            ('podman-info.json', lambda v: v['host'].update(serviceIsRemote=True)),
            ('producer-binding.json', lambda v: v['context_files'].update(extra={})),
        ]
        for name, mutate in injuries:
            bad = copy.deepcopy(documents); mutate(bad[name])
            with self.subTest(name=name), self.assertRaises(ValueError):
                prerequisite._checked_facts(bad, Path(__file__).parents[1])
        path = directory / 'phase-B-receipt.json'; original_bytes = path.read_bytes()
        path.write_bytes(original_bytes + b' ')
        with self.assertRaisesRegex(ValueError, 'evidence hash'): prerequisite.content_prerequisite(directory, Path(__file__).parents[1])
        path.write_bytes(original_bytes); path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'private evidence mode'): prerequisite.content_prerequisite(directory, Path(__file__).parents[1])
        path.chmod(0o600); (directory / 'extra').touch()
        with self.assertRaisesRegex(ValueError, 'seven exact evidence files'): prerequisite.content_prerequisite(directory, Path(__file__).parents[1])
        self.assertEqual(AddressImageFixture.public_request()['inputs']['deployment']['execution']['image'], prerequisite.REFERENCE)
        self.assertEqual(AddressImageFixture.public_request()['inputs']['request'], original.REQUEST)
        self.assertEqual(AddressImageFixture.check_contract(), original.check_contract())
        self.assertEqual(AddressImageCodexTerminal.__mro__[1:5], (AddressCodexTerminal,
            __import__('tests.public_entry_read_component', fromlist=['ReadCodexTerminal']).ReadCodexTerminal,
            __import__('tests.ci_grant_witness', fromlist=['WitnessBoundary']).WitnessBoundary,
            __import__('tests.installed_feedback_component', fromlist=['FeedbackBoundary']).FeedbackBoundary))

    def test_address_reservation_precedes_first_genuine_helper_read_and_closed_stopped_disposition(self):
        h = self.helper('causal'); accepted = h.complete(); c = h.witness
        raw = c.reservation['log'].read_bytes()
        print('ADDRESS_GENUINE_REQUESTS', json.dumps(h.raw_calls, sort_keys=True))
        print('ADDRESS_GENUINE_LOG', raw.decode()); print('ADDRESS_GENUINE_ACCEPTED', json.dumps(accepted, sort_keys=True))
        self.assertEqual(len(accepted), 3); self.assertTrue(all(v['complete'] for v in accepted))
        closed_schedule([tuple(r['argv'][1:]) for r in h.raw_calls], list(commands()),
                        h.witness.witness_schedule())
        self.assertEqual([r['accepted'] for r in map(admission.load_json, raw.splitlines())], [True] * 155 + [False])
        c.cleanup_end = c.stopped_end = time.monotonic() + 1
        c.finalize_witness()
        self.assertTrue(c.eligible, c.receipt); self.assertFalse(c.reservation['log'].exists())
        self.assertEqual((c.evidence / 'fixture-gh-stopped-01.jsonl').read_bytes(), raw)
        self.assertTrue((c.evidence / 'fixture-gh-disposition.json').is_file())
        with sqlite3.connect(h.ledger) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT count(*) FROM claims WHERE state="complete"').fetchone()[0], 3)
        self.assertFalse(h.completion['ready']); self.assertTrue(h.completion['complete'])

    def test_nondefault_binding_keeps_original_three_roles_and_exact_156_request_witness(self):
        h = self.helper('full'); accepted = h.complete(); raw = h.witness.reservation['log'].read_bytes()
        print('ADDRESS_FULL_REQUESTS', json.dumps(h.raw_calls, sort_keys=True)); print('ADDRESS_FULL_LOG', raw.decode())
        self.assertEqual(len(h.raw_calls), 156); self.assertEqual(len(raw.splitlines()), 156)
        self.assertEqual(sum(bool(r['data']) and json.loads(r['data']) == WORLD['decision_issues_graphql']['input'] for r in h.raw_calls), 22)
        self.assertEqual([t['skill'] for t in h.plan['tasks']], original.SKILLS)
        self.assertEqual([t['definition'] for t in h.plan['tasks']], ['leaf'] * 3)
        self.assertEqual([t['writes'] for t in h.plan['tasks']], [False, False, True])
        self.assertEqual(h.plan['authorizations'], {}); self.assertEqual(h.plan.get('validation_commands', []), [])
        self.assertTrue(all(v['complete'] for v in accepted)); self.assertFalse(h.completion['ready'])
        self.assertIn('unlisted fixture request', h.completion['blockers'])
        self.assertEqual(h.witness.verdict(h.witness.snapshot_witness('live')), raw)
        with sqlite3.connect(h.ledger) as db:
            for table in ('publication_intents', 'publication_events', 'publication_effects', 'local_commits'):
                self.assertEqual(db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
        self.assertEqual((h.workspace / 'source.txt').read_text(), 'one fixture change\n')

    def test_primary_error_unknown_entries_and_default_binding_preserve_owned_evidence(self):
        h = self.helper('injured'); h.complete(); c = h.witness; log = c.reservation['log']; raw = log.read_bytes()
        (log.parent / 'unknown').write_bytes(b'original unknown')
        c.cleanup_end = c.stopped_end = time.monotonic() + 1; c.finalize_witness()
        self.assertFalse(c.eligible); self.assertEqual(log.read_bytes(), raw)
        self.assertEqual((log.parent / 'unknown').read_bytes(), b'original unknown')
        parent = self
        class FailingCase(unittest.TestCase):
            def runTest(inner):
                component = parent.make(inner); component.work_failed = True
                (component.reservation['log'].parent / 'unknown').write_bytes(b'original unknown')
                inner.fail('original primary sentinel')
        result = unittest.TestResult()
        with self.no_runtime(): FailingCase().run(result)
        self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
        self.assertIn('original primary sentinel', result.failures[0][1])
        default = self.components[-1]
        self.assertTrue(default.base.exists()); self.assertTrue(default.reservation['log'].is_file())
        self.assertFalse(default.temp.allowed)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'separate exact address-image runtime authorization required')
class InstalledPublicAddressImageRuntime(unittest.TestCase):
    def test_codex_original_three_roles_terminal_and_lookup_with_address_image(self):
        component = AddressImageCodexTerminal(self); component.prepare(); component.execute()
