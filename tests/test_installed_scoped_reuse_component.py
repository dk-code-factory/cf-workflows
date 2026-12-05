"""Pure handoff/phase contracts; two actual phases require later authorization."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import signal
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yaml

from tests import installed_scoped_reuse_fixture as fixture
from tests.installed_scoped_reuse_component import Owner, ScopedPhase, artifact, identity, read, rows, save


def load(name):
    spec = importlib.util.spec_from_file_location('scoped_' + name, fixture.FIXTURE / (name + '.py'))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


class ScopedReuseContracts(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='scoped-contract-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name); self.root.chmod(0o700)
        self.nonce = 'a' * 64

    def seed(self):
        owner = Owner(self.root / 'owned', 'seed', self.nonce)
        artifact = owner.path / 'artifact'; artifact.write_text('immutable')
        seed = {'paths': {'artifact': identity(artifact)},
                'artifacts': {'artifact': fixture.original.digest(artifact.read_bytes())}}
        save(owner.path / 'seed.json', seed); save(owner.path / 'status.json', {'status': 'SEEDED'})
        return owner, fixture.original.digest((owner.path / 'seed.json').read_bytes())

    def test_owner_refuses_missing_seed_reinitialization_wrong_nonce_and_replaced_artifact(self):
        with self.assertRaises(FileNotFoundError): Owner(self.root / 'absent', 'reuse', self.nonce, 'b' * 64)
        owner, fingerprint = self.seed()
        with self.assertRaises(FileExistsError): Owner(owner.path, 'seed', self.nonce)
        for nonce, expected in (('b' * 64, fingerprint), (self.nonce, 'c' * 64)):
            with self.assertRaises(ValueError): Owner(owner.path, 'reuse', nonce, expected)
        path = owner.path / 'artifact'; path.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'artifact changed'): Owner(owner.path, 'reuse', self.nonce, fingerprint)
        self.assertEqual(read(owner.path / 'status.json'), {'status': 'SEEDED'})
        for reference in ('/outside.json', '../outside.json', 'artifacts/not-a-hash.json'):
            with self.assertRaisesRegex(ValueError, 'artifact reference'): artifact(owner.path, reference)

    def test_owner_rejects_live_address_symlink_and_failed_seed(self):
        owner, fingerprint = self.seed()
        directory = owner.path / 'workspace/.agent-workflow'; directory.mkdir(parents=True)
        address = directory / 'controller.address'; address.touch()
        with self.assertRaisesRegex(ValueError, 'stopped'): Owner(owner.path, 'reuse', self.nonce, fingerprint)
        address.unlink(); owner.failed()
        with self.assertRaisesRegex(ValueError, 'clean seed'): Owner(owner.path, 'reuse', self.nonce, fingerprint)
        link = self.root / 'link'; link.symlink_to(owner.path, target_is_directory=True)
        with self.assertRaises(ValueError): Owner(link, 'reuse', self.nonce, fingerprint)

    def test_reuse_uses_same_database_inode_and_exact_rows_without_cloning(self):
        owner, fingerprint = self.seed()
        path = owner.path / 'state.sqlite'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE accepted(id TEXT, record BLOB)')
            db.execute('INSERT INTO accepted VALUES(?,?)', ('original', b'exact original bytes'))
        expected = rows(path); inode = identity(path)
        reused = Owner(owner.path, 'reuse', self.nonce, fingerprint)
        self.assertEqual(reused.path, owner.path)
        self.assertEqual(identity(path), inode); self.assertEqual(rows(path), expected)
        self.assertEqual(expected['accepted'][0]['record'], {'blob_hex': b'exact original bytes'.hex()})

    def test_configuration_delta_is_only_unused_role_model_and_strict_graph_is_one_field(self):
        fixture.check_contract()
        configuration = {'agents': {'native': {'model': 'selected'}, 'unused': {'model': 'unused-seed-model'}},
                         'execution': {'network': 'none'}}
        changed = fixture.change_unused(configuration)
        self.assertEqual(configuration['agents']['unused']['model'], 'unused-seed-model')
        changed['agents']['unused']['model'] = 'unused-seed-model'
        self.assertEqual(changed, configuration)
        for malformed in ({'agents': {}}, {'agents': {'unused': {'model': 'already-changed'}}}):
            with self.assertRaises((ValueError, KeyError)): fixture.change_unused(malformed)

    def test_strict_staging_preserves_original_native_guard_and_all_claim_forwarding(self):
        project = fixture.stage(self.root / 'project', self.root / 'namespace')
        for name in fixture.original.ORIGINALS:
            self.assertEqual((project / 'workflows' / name).read_bytes(),
                             (fixture.original.package.ROOT / 'workflows' / name).read_bytes())
        graph = yaml.safe_load((project / 'workflows/f03c-minigraph.yml').read_text())
        self.assertEqual(graph, fixture.strict_graph())
        self.assertIs(read(project / 'host/fixed-input.json')['scoped_reuse'], True)
        task = yaml.safe_load((project / 'workflows/f03c-task.yml').read_text())['jobs']
        self.assertEqual(task['native']['if'], '${{ needs.claim.outputs.result.invoke }}')
        self.assertEqual(task['claim']['with']['payload']['turns'], '${{ inputs.turns }}')

    def test_candidate_covers_complete_delivery_and_removes_only_declared_routing(self):
        from tests import dk_pr_fix
        from prfix import initial_candidate
        assignment = {'format': 'format', 'claim': 'original', 'invocation': 1,
            'task': {'assignment': 'inspect', 'definition': 'leaf', 'runtime_fingerprint': 'A', 'extension': {'x': 1}},
            'snapshot': {'full': 'snapshot'}, 'instructions': 'original', 'settings': {'full': 'settings'},
            'findings': [], 'verified_existing_fixes': {}, 'payload': {}, 'authorization': {}, 'report_contract': 'typed'}
        first = initial_candidate.render(assignment, turns=8)
        changed = copy.deepcopy(assignment)
        changed.update(claim='other', invocation=2); changed['task']['runtime_fingerprint'] = 'B'
        self.assertEqual(first, initial_candidate.render(changed, turns=8))
        self.assertNotIn('claim', first['task_input']); self.assertNotIn('invocation', first['task_input'])
        for key in ('snapshot', 'instructions', 'settings', 'findings', 'payload', 'authorization', 'report_contract'):
            changed = copy.deepcopy(assignment); changed[key] = {'changed': key}
            self.assertNotEqual(first, initial_candidate.render(changed, turns=8))

    def test_native_prompt_preserves_original_base_schema_and_exact_engine_appendix(self):
        component = ScopedPhase.__new__(ScopedPhase); component.case = self
        component.installed = self.root / 'installed'
        (component.installed / 'workflows').mkdir(parents=True)
        original = fixture.original.package.ROOT / 'workflows/native.yml'
        (component.installed / 'workflows/native.yml').write_bytes(original.read_bytes())
        schema = yaml.safe_load(original.read_text())['schemas']['task-report']
        candidate = {'prompt': 'Inspect the exact original assignment.', 'turns': 8}
        # Independent expected packet, matching the actual native AgentTaskInput:
        # the engine records output instructions before its later typed-input suffix.
        appendix = ('Structured output contract:\n'
            '- Return only valid JSON.\n'
            '- Do not wrap the JSON in markdown.\n'
            '- Do not include prose before or after the JSON.\n'
            '- The JSON must match this schema:\n' +
            json.dumps(schema, sort_keys=True, indent=2, ensure_ascii=False) + '\n')
        native = {'prompt': candidate['prompt'] + '\n\n' + appendix, 'turns': 8,
                  'output': {'format': 'json', 'schema': schema}}
        component.assert_native_prompt(native, candidate)
        changes = {
            'base': {'prompt': native['prompt'].replace('exact original', 'different', 1)},
            'base_only': {'prompt': candidate['prompt']},
            'missing_appendix': {'prompt': candidate['prompt'] + '\n\n'},
            'duplicate_appendix': {'prompt': native['prompt'] + appendix},
            'extra_suffix': {'prompt': native['prompt'] + 'extra'},
            'prose': {'prompt': native['prompt'].replace('only valid JSON', 'any text', 1)},
            'schema': {'output': {'format': 'json', 'schema': {'type': 'string'}}},
            'repair': {'output': {**native['output'], 'repair_attempts': 1}},
            'turns': {'turns': 7},
        }
        changed_schema = copy.deepcopy(schema); changed_schema['additionalProperties'] = True
        changes['matching_changed_schema_and_prompt'] = {
            'output': {'format': 'json', 'schema': changed_schema},
            'prompt': native['prompt'].replace('"additionalProperties": false',
                                               '"additionalProperties": true', 1)}
        for name, change in changes.items():
            with self.subTest(name=name), self.assertRaises(AssertionError):
                component.assert_native_prompt({**native, **change}, candidate)

    def test_action_observation_binds_actual_child_coordinates_to_new_root(self):
        workspace = self.root / 'workspace'; state = workspace / '.agent-workflow'; state.mkdir(parents=True)
        with sqlite3.connect(state / 'state.db') as db:
            db.execute('CREATE TABLE runs(record BLOB)'); db.execute('CREATE TABLE action_attempts(record BLOB)')
            for value in ({'id': 'new', 'origin_run_id': 'new', 'workflow_ref': 'workflows/f03c-minigraph.yml'},
                          {'id': 'child-new', 'origin_run_id': 'new'}, {'id': 'child-old', 'origin_run_id': 'old'}):
                db.execute('INSERT INTO runs VALUES(?)', (json.dumps(value).encode(),))
            for value in ({'context': {'run_id': 'child-new'}}, {'context': {'run_id': 'child-old'}}):
                db.execute('INSERT INTO action_attempts VALUES(?)', (json.dumps(value).encode(),))
        component = ScopedPhase.__new__(ScopedPhase); component.workspace = workspace; component.case = self
        component.receipt = {'last_dispatch': {'run_id': 'new'}}
        _, selected = component.observed()
        self.assertEqual(selected, [{'context': {'run_id': 'child-new'}}])

    def test_host_phases_use_distinct_authenticated_reservations_and_no_replacement_start(self):
        host = load('host'); workspace = self.root / 'workspace'; workspace.mkdir()
        scope = {'workspace': str(workspace), 'original_root': '/fixed-installed'}
        class Engine:
            def __init__(inner): inner.starts = []; inner.inspect = 0; inner.lost = False
            def read_asset(inner, _): return json.dumps({'request_reference': 'requests/fixed.json', 'scoped_reuse': True})
            def package_identity(inner, **_): return {'digest': 'c' * 64}
            def inspect_workflow_pure_v1(inner, **_): return {'bound': True, 'identity': 'd' * 64}
            def inspect_workflow(inner, **_):
                inner.inspect += 1
                return {'bound': True, 'identity': str(inner.inspect) * 64, 'selection_binding': 'actual-configured-runner',
                        'selected_role': 'native', 'selected_runtime': 'codex-app-server@0.172.0'}
            def start_workflow(inner, **kwargs):
                inner.starts.append(kwargs)
                if inner.lost: raise TimeoutError('lost start')
                return {'run_id': str(len(inner.starts)) * 32}
            def lookup_workflow(inner, **_): return {'found': False}
            def workflow_status(inner, **_): return {'terminal': True}
        engine = Engine()
        def dispatch(phase): return host.dispatch({'skill': fixture.SKILL, 'request': {'fixture_version': 1, 'phase': phase}, 'scope': scope}, engine)
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(self.root / 'state')}):
            for request in ({'fixture_version': True, 'phase': 'seed'}, {'fixture_version': 1, 'phase': 'other'}):
                with self.assertRaises(ValueError): host.dispatch({'skill': fixture.SKILL, 'request': request, 'scope': scope}, engine)
            self.assertNotEqual(dispatch('seed')['run_id'], dispatch('reuse')['run_id'])
            self.assertEqual(engine.inspect, 2)
            reservations = sorted((self.root / 'state').glob('f03c-dispatch/*/*/reservation.json'))
            self.assertEqual([p.parent.name for p in reservations], ['reuse', 'seed'])
            for path in reservations: self.assertIs(read(path)['attempted'], True)
            self.assertEqual(dispatch('reuse'), {'status': 'waiting', 'uncertain': True})
            self.assertEqual(len(engine.starts), 2)

    def test_strict_endpoint_observes_delivery_digest_without_claim_or_invocation(self):
        endpoint = load('codex_app_server')
        (self.root / 'source.txt').write_text('source'); (self.root / '.fixture-observations').mkdir()
        instance = endpoint.Endpoint(self.root); instance.state = 'turn'
        assignment = {'payload_contract': fixture.CONTRACT, 'task': {'id': 'actual-task', 'skill': 'assess-scope',
            'definition': 'leaf', 'kind': 'scope', 'writes': False, 'checklist': [{'id': 'actual-check'}]}}
        schema = {'required': ['complete', 'checklist', 'findings', 'evidence', 'blockers', 'dispositions',
            'changes', 'commit_message', 'operations', 'audience', 'deliverables'], 'additionalProperties': False}
        def frame(value): return {'id': 1, 'method': 'turn/start', 'params': {'threadId': instance.thread,
            'input': [{'type': 'text', 'text': '\n\nTask input (JSON):\n' + json.dumps(value)}], 'outputSchema': schema}}
        instance.handle(frame(assignment))
        observation = read(self.root / '.fixture-observations/codex-turns.jsonl')
        self.assertNotIn('claim', observation); self.assertNotIn('invocation', observation)
        self.assertEqual(observation['input_sha256'], fixture.original.digest(fixture.canonical(assignment)))
        instance.state = 'turn'
        with self.assertRaisesRegex(ValueError, 'routing'): instance.handle(frame({**assignment, 'claim': 'forged'}))

    def test_failure_cleanup_never_promotes_seed_and_preserves_owned_files(self):
        owner, _ = self.seed(); component = ScopedPhase.__new__(ScopedPhase)
        component.owner = owner; component.base = owner.path; component.workspace = owner.path / 'workspace'
        component.workspace.mkdir(); component.phase = 'seed'; component.case = self
        component.controller = None; component.completed = False; component.receipt = {}
        component.evidence = self.root / 'evidence'; component.evidence.mkdir()
        component.previous_handler = signal.getsignal(signal.SIGALRM)
        component.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        component.leftovers = Mock(return_value=[])
        component.cleanup_short_tmp = Mock(side_effect=lambda: component.receipt.update(short_tmp={'removed': True}))
        for phase in ('seed', 'reuse'):
            component.phase = phase
            component.finish()
            self.assertEqual(read(owner.path / 'status.json'), {'status': 'FAILED'})
            self.assertTrue((owner.path / 'artifact').exists())
            self.assertFalse(read(component.evidence / 'receipt.json')['completed'])
        component.leftovers.side_effect = TimeoutError('bounded failed shutdown')
        with self.assertRaisesRegex(TimeoutError, 'bounded failed shutdown'): component.finish()
        self.assertEqual(read(owner.path / 'status.json'), {'status': 'FAILED'})
        self.assertTrue(owner.path.exists())

    def cleanup_component(self, name='owned'):
        owner = Owner(self.root / name, 'seed', self.nonce)
        component = ScopedPhase.__new__(ScopedPhase)
        component.owner = owner; component.base = owner.path; component.case = self
        component.workspace = owner.path / 'workspace'; component.workspace.mkdir()
        component.evidence = self.root / (name + '-receipt'); component.evidence.mkdir()
        component.controller = None; component.completed = True; component.phase = 'reuse'
        component.receipt = {}; component.leftovers = Mock(return_value=[])
        component.cleanup_short_tmp = Mock(side_effect=lambda: component.receipt.update(short_tmp={'removed': True}))
        component.previous_handler = signal.getsignal(signal.SIGALRM)
        component.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        return component

    def test_nonempty_installation_snapshot_survives_actual_seed_json_roundtrip(self):
        from scripts import run_test_pieces as runner
        from tests.installed_scoped_reuse_component import digest, snapshot
        component = self.cleanup_component()
        component.installed = component.base / 'relocated installation'; component.installed.mkdir()
        nested = component.installed / 'nested'; nested.mkdir(mode=0o755)
        (nested / 'helper.py').write_text('immutable helper bytes'); (nested / 'helper.py').chmod(0o644)
        configuration = {'agents': {'unused': {'model': 'unused-seed-model'}}}
        (component.workspace / 'agents.yml').write_text(yaml.safe_dump(configuration))
        cli = component.base / 'engine/agent-workflow'; cli.parent.mkdir(); cli.write_bytes(b'never executed')
        image = self.root / 'image-receipt.json'; image.write_text('{}')
        original = snapshot(component.installed); self.assertIsInstance(original['nested/helper.py'], tuple)
        seed = {'source': runner.source_identity(Path(__file__).resolve().parents[1]),
            'installation': original, 'environment': {}, 'namespace': str(component.base / 'namespace'),
            'podman': 'never-executed', 'image': 'never-started', 'configuration': configuration,
            'engine_cli_sha256': digest(cli.read_bytes()), 'image_receipt_sha256': digest(image.read_bytes())}
        save(component.base / 'seed.json', seed); component.owner.seed = read(component.base / 'seed.json')
        self.assertIsInstance(component.owner.seed['installation']['nested/helper.py'], list)
        component.environment = {}; component.short_tmp = self.root / 'short'
        with patch.dict(os.environ, {'CF_F03C_IMAGE_RECEIPT': str(image)}): component.prepare()
        # This is the exact final comparison inherited from Minigraph.execute.
        # Exercise it without a controller, accepted runtime or native work.
        self.assertEqual(snapshot(component.installed), component.original)
        self.assertEqual(yaml.safe_load((component.workspace / 'agents.yml').read_text()), fixture.change_unused(configuration))
        (nested / 'helper.py').chmod(0o755)
        with patch.dict(os.environ, {'CF_F03C_IMAGE_RECEIPT': str(image)}), self.assertRaises(AssertionError): component.prepare()
        (nested / 'helper.py').chmod(0o644)
        (nested / 'helper.py').write_text('mutated')
        with patch.dict(os.environ, {'CF_F03C_IMAGE_RECEIPT': str(image)}), self.assertRaises(AssertionError): component.prepare()

    def test_cleanup_refreshes_B_dispatch_evidence_without_changing_A_receipts(self):
        from tests.installed_session_component import Leaf
        component = self.cleanup_component()
        del component.leftovers
        component.environment = {'XDG_STATE_HOME': str(component.base / 'state')}
        journals = component.base / 'state/f03c-dispatch/fixed'
        (journals / 'seed').mkdir(parents=True); (journals / 'seed/attempt.json').write_text('A actual reservation')
        with patch.object(Leaf, 'leftovers', return_value=[]):
            component.leftovers()  # B preflight copies A evidence first.
            frozen_A = self.root / 'A-evidence'; import shutil
            shutil.copytree(component.evidence / 'dispatch-evidence', frozen_A)
            (journals / 'reuse').mkdir(); (journals / 'reuse/attempt.json').write_text('B actual reservation')
            component.leftovers()  # Final cleanup must refresh the existing target.
        self.assertEqual((component.evidence / 'dispatch-evidence/fixed/seed/attempt.json').read_text(), 'A actual reservation')
        self.assertEqual((component.evidence / 'dispatch-evidence/fixed/reuse/attempt.json').read_text(), 'B actual reservation')
        self.assertFalse((frozen_A / 'fixed/reuse').exists())

    def test_completed_B_receipt_failure_retains_original_authority_and_marks_failed(self):
        component = self.cleanup_component()
        authority = component.base / 'accepted.sqlite'; authority.write_bytes(b'original accepted authority')
        inode = identity(authority)
        def failed_receipt(path, value):
            if path.name == 'receipt.json': raise OSError('B final comparison write failed')
            save(path, value)
        with patch('tests.installed_scoped_reuse_component.save', side_effect=failed_receipt):
            with self.assertRaisesRegex(OSError, 'B final comparison'): component.finish()
        self.assertEqual(identity(authority), inode)
        self.assertEqual(authority.read_bytes(), b'original accepted authority')
        self.assertEqual(read(component.base / 'status.json'), {'status': 'FAILED'})
        self.assertIs(signal.getsignal(signal.SIGALRM), component.previous_handler)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), component.previous_alarm)

    def test_changed_or_replaced_owner_never_masks_primary_error_or_bypasses_alarm_restoration(self):
        for replacement in (False, True):
            component = self.cleanup_component('replacement' if replacement else 'mode-change')
            if replacement:
                component.base.rename(self.root / 'retained-original')
                component.base.mkdir(mode=0o700)
                (component.base / 'status.json').write_text('foreign replacement untouched')
            else: component.base.chmod(0o755)
            primary = TimeoutError('primary bounded cleanup failure')
            component.leftovers.side_effect = primary
            with self.assertRaises(TimeoutError) as caught: component.finish()
            self.assertIs(caught.exception, primary)
            receipt = read(component.evidence / 'receipt.json')
            self.assertFalse(receipt['completed']); self.assertIn('ValueError', receipt['owner_failure'])
            self.assertIs(signal.getsignal(signal.SIGALRM), component.previous_handler)
            self.assertEqual(signal.getitimer(signal.ITIMER_REAL), component.previous_alarm)
            if replacement: self.assertEqual((component.base / 'status.json').read_text(), 'foreign replacement untouched')

    def test_interrupted_B_deletion_keeps_root_private_marks_survivors_failed_and_restores_alarm(self):
        component = self.cleanup_component()
        (component.workspace / 'partial').write_text('successfully removed before interruption')
        (component.workspace / 'survivor').write_text('retained survivor')
        def interrupted(path):
            self.assertTrue(read(component.evidence / 'receipt.json')['completed'])
            self.assertEqual(identity(path, True)[-1], 0o700)
            (component.workspace / 'partial').unlink()
            raise TimeoutError('interrupted authorized deletion')
        with patch('tests.installed_scoped_reuse_component.shutil.rmtree', side_effect=interrupted):
            with self.assertRaisesRegex(TimeoutError, 'interrupted authorized'): component.finish()
        self.assertEqual(identity(component.base, True)[-1], 0o700)
        self.assertEqual(read(component.base / 'status.json'), {'status': 'FAILED'})
        self.assertEqual((component.workspace / 'survivor').read_text(), 'retained survivor')
        self.assertFalse(read(component.evidence / 'receipt.json')['completed'])
        self.assertIs(signal.getsignal(signal.SIGALRM), component.previous_handler)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), component.previous_alarm)

    def test_seed_receipt_failure_invalidates_promotion_after_verified_shutdown(self):
        owner, _ = self.seed(); component = ScopedPhase.__new__(ScopedPhase)
        component.owner = owner; component.base = owner.path; component.case = self
        component.workspace = owner.path / 'workspace'; component.namespace = owner.path / 'namespace'
        component.installed = owner.path / 'installed'; component.evidence = self.root / 'receipt'
        for directory in (component.workspace / '.agent-workflow', component.workspace / 'bridge',
                          component.namespace / 'runs', component.installed, component.evidence, owner.path / 'engine'):
            directory.mkdir(parents=True, exist_ok=True)
        from tests.installed_scoped_reuse_component import digest
        for path in (component.workspace / '.agent-workflow/state.db', component.workspace / 'bridge/codex_app_server.py',
                     component.namespace / 'runs' / (digest(fixture.REQUEST['logical_run'].encode()) + '.sqlite')):
            path.write_bytes(b'pure placeholder, never opened as engine authority')
        component.controller = None; component.completed = True; component.phase = 'seed'
        component.retained = {}; component.receipt = {}; component.leftovers = Mock(return_value=[])
        component.cleanup_short_tmp = Mock(side_effect=lambda: component.receipt.update(short_tmp={'removed': True}))
        component.previous_handler = signal.getsignal(signal.SIGALRM); component.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        def failed_receipt(path, value):
            if path.name == 'receipt.json': raise OSError('injected receipt persistence failure')
            save(path, value)
        with patch('tests.installed_scoped_reuse_component.save', side_effect=failed_receipt):
            with self.assertRaisesRegex(OSError, 'receipt persistence'): component.finish()
        self.assertEqual(read(owner.path / 'status.json'), {'status': 'FAILED'})


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_SCOPED_REUSE_RUN') == 'seed',
                     'explicit seed-only actual authorization and owned prerequisites required')
class ScopedSeed(unittest.TestCase):
    def test_strict_seed_acceptance(self):
        component = ScopedPhase(self, 'seed'); component.prepare(); component.execute()


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_SCOPED_REUSE_RUN') == 'reuse',
                     'explicit reuse-only actual authorization and verified seed hash required')
class ScopedReuse(unittest.TestCase):
    def test_original_claim_scoped_hit(self):
        component = ScopedPhase(self, 'reuse'); component.prepare(); component.execute()
