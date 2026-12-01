"""Original-claim recovery across asynchronous and lost dispatcher responses."""
import copy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import admission, configuration_binding, derived_package, installed_sessions, semantic
from cf_workflows.configuration import SessionPending


class Port:
    def __init__(self):
        self.calls = []
        self.run = None
        self.ready = False
        self.lose = False
        self.result_lose = False
        self.evidence = {'version': 1, 'identity': 'a' * 64, 'bound': True, 'pending': False,
            'admitted': True, 'selected_role': 'native', 'selected_runtime': 'claude-sdk',
            'selection_binding': 'captured-config-only',
            'occurrences': [{'effective_controls': {'model': 'configured-model'}}]}
        self.policy = {'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
             'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []}, 'agent': 'worker-1',
             'invocation_id': 'invocation-1', 'task_attempt_id': 'attempt-1',
             'session_fingerprint': 'f' * 64, 'formatting_tool': True}

    def inspect_plan_pure_v1(self, *, session):
        self.calls.append('pure')
        return copy.deepcopy(self.evidence)

    def inspect_plan(self, *, session):
        self.calls.append('configured')
        return {**self.evidence, 'identity': 'b' * 64, 'selection_binding': 'actual-configured-runner'}

    def lookup_session(self, *, session):
        self.calls.append('lookup')
        return {'found': self.run is not None, **({'retained': self.run} if self.run else {})}

    def start_session(self, *, session):
        self.calls.append('start')
        if self.lose == 'before':
            raise RuntimeError('lost before acknowledgement')
        self.run = {'run_id': 'c' * 32, 'status': 'running'}
        if self.lose:
            raise RuntimeError('lost after effect')
        return self.run

    def session_result(self, *, session, run_id):
        self.calls.append('result')
        if self.result_lose:
            self.result_lose = False
            raise RuntimeError('lost result response')
        return {'version': 1, 'session': self.run, 'plan_identity': session['expected_identity'],
            'ready': self.ready, 'definition_sha256': hashlib.sha256(b'definition').hexdigest(),
            'agent': 'worker-1', 'task_attempt_id': 'attempt-1', 'invocation_id': 'invocation-1',
            'model': 'configured-model', 'policy': self.policy,
            'structured': {'explanation': 'Captured settings.', 'citations': [],
                           'tool_policy': {'grant': {'mode': 'FORGED'}}}}


class Sessions(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.context = {'skill': 'dk-config', 'scope': {'request_id': 'request-1',
            'original_root': str(self.root / 'installed'), 'workspace': str(self.root / 'workspace'),
            'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64}}
        self.task = {'skill': 'cf-workflows:dk-config', 'mode': 'explain', 'provider': admission.CLAUDE_PROVIDER,
                     'claim': 'cfg-explain-original', 'agent': 'native', 'role': 'leaf',
                     'definition_sha256': '4' * 64, 'native': {}, 'readable': {}}
        self.port = Port()
        for target, replacement in (
            ('cf_workflows.installed_sessions.derived_package.stage',
             lambda *args: (str(self.root / 'derived'), {'digest': '5' * 64, 'engine_version': '0.2.5'})),
            ('cf_workflows.installed_sessions.scoped_admission.binding',
             lambda report, **kwargs: {'model': report['occurrences'][0]['effective_controls']['model']}),
            ('cf_workflows.installed_sessions.configuration_binding.check_definition', lambda *a, **k: None),
            ('cf_workflows.installed_sessions.configuration_binding.session_inputs',
             lambda task, roots: {'input': {'assignment': task}}),
            ('cf_workflows.installed_sessions.admission.definition_bytes', lambda *a, **k: b'definition')):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def transport(self, **options):
        transport = installed_sessions.EngineTransport(self.context, self.port, roots={},
            install=self.root / 'installed', retained_root=self.root / 'retained', **options)
        transport.prepare_admission({'local': True})
        return transport

    def test_inspection_stops_before_configured_lifecycle_or_claim_receipt(self):
        transport = self.transport(inspect_only=True)
        with self.assertRaises(SessionPending) as pending:
            transport.native_session(self.task)
        self.assertEqual(pending.exception.status, 'inspected')
        self.assertEqual(self.port.calls, ['pure', 'pure'])
        self.assertFalse((self.root / 'retained/sessions').exists())

    def test_async_result_reopens_original_claim_and_preserves_policy_authority(self):
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        self.port.ready = True
        result = self.transport().native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('configured'), 1)
        self.assertEqual(self.port.calls.count('lookup'), 1)
        self.assertEqual(result['observation']['tool_policy'], self.port.policy)
        self.assertEqual(result['output']['tool_policy']['grant']['mode'], 'FORGED')
        self.assertEqual(result['observation']['claim'], self.task['claim'])

    def test_lost_ack_after_effect_recovers_original_without_start(self):
        self.port.lose = True
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        self.port.ready = True
        self.transport().native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('lookup'), 1)

    def test_lost_result_response_reopens_the_completed_original(self):
        self.port.ready = True
        self.port.result_lose = True
        with self.assertRaisesRegex(RuntimeError, 'lost result response'):
            self.transport().native_session(self.task)
        result = self.transport().native_session(self.task)
        self.assertEqual(result['observation']['session_id'], 'worker-1')
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('result'), 2)

    def test_lost_ack_without_retained_run_remains_hold_after_reopen(self):
        self.port.lose = 'before'
        for _ in range(2):
            with self.assertRaises(SessionPending) as pending:
                self.transport().native_session(self.task)
            self.assertTrue(pending.exception.evidence['uncertain'])
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('configured'), 1)

    def test_changed_claim_content_and_changed_structural_controls_reject_before_start(self):
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        changed = {**self.task, 'instructions': 'Changed original assignment.'}
        with self.assertRaisesRegex(RuntimeError, 'different original content'):
            self.transport().native_session(changed)
        transport = self.transport()
        self.port.evidence['occurrences'][0]['effective_controls']['model'] = 'another-model'
        with self.assertRaisesRegex(RuntimeError, 'controls differ'):
            transport.native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)

    def test_failed_original_is_blocked_on_reopen_without_replacement(self):
        with self.assertRaises(SessionPending):
            self.transport().native_session(self.task)
        for status in ('failed', 'canceled', 'skipped', 'succeeded', 'interrupted'):
            self.port.run['status'] = status
            with self.subTest(status=status):
                with self.assertRaises(RuntimeError) as failure:
                    self.transport().native_session(self.task)
                self.assertNotIsInstance(failure.exception, SessionPending)
        self.assertEqual(self.port.calls.count('start'), 1)
        self.assertEqual(self.port.calls.count('configured'), 1)

    def test_result_policy_attempt_mismatch_rejects_business_forgery(self):
        self.port.ready = True
        self.port.policy['invocation_id'] = 'foreign-invocation'
        with self.assertRaisesRegex(RuntimeError, 'policy identities differ'):
            self.transport().native_session(self.task)
        self.assertEqual(self.port.calls.count('start'), 1)


class DerivedPackages(unittest.TestCase):
    def test_selects_existing_workflow_preserves_host_and_missing_original_holds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'installed'
            (source / 'host').mkdir(parents=True)
            (source / 'host/main.py').write_text('def dispatch(context, engine): pass\n')
            (source / 'workflows').mkdir()
            (source / derived_package.TARGET).write_text('name: unchanged static leaf\n')
            (source / 'agents.yml').write_text('unused deployment template\n')
            (source / 'closure.json').write_text('{}')
            (source / 'plugin.yaml').write_text('schema-version: 1\nname: example\nversion: 1.0.0\n'
                'engine-version: 0.2.5\nhosts: [codex, claude]\nskills:\n  - name: dk-config\n'
                '    path: skills/dk-config/SKILL.md\n    workflow: workflows/config.yml\n'
                '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
                'resources: [agents.yml, closure.json]\n')
            class Engine:
                def package_identity(self, *, root):
                    directory = Path(root)
                    descriptor = (directory / 'plugin.yaml').read_bytes()
                    digest = admission.digest({p.relative_to(directory).as_posix():
                        hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.rglob('*') if p.is_file()})
                    return {'digest': digest, 'host_digest': '2' * 64, 'name': 'example', 'version': '1.0.0',
                        'engine_version': '0.2.5', 'skill': 'dk-config', 'workflow':
                        derived_package.TARGET if descriptor.startswith(b'{') else 'workflows/config.yml'}
            engine = Engine()
            context = {'skill': 'dk-config', 'scope': {'original_root': str(source),
                'original_digest': engine.package_identity(root=str(source))['digest'], 'host_digest': '2' * 64}}
            destination, identity = derived_package.stage(context, engine, root / 'retained')
            self.assertTrue((source / 'agents.yml').is_file())
            self.assertFalse((Path(destination) / 'agents.yml').exists())
            import json
            projected = json.loads((Path(destination) / 'plugin.yaml').read_text())
            self.assertEqual(projected['resources'], ['closure.json'])
            self.assertEqual(projected['skills'][0]['workflow'], derived_package.TARGET)
            from cf_workflows import dk_pr_fix
            self.assertTrue(dk_pr_fix.verify_installation(destination))
            self.assertEqual((Path(destination) / derived_package.TARGET).read_bytes(),
                             (source / derived_package.TARGET).read_bytes())
            self.assertEqual((Path(destination) / 'host/main.py').read_bytes(), (source / 'host/main.py').read_bytes())
            self.assertEqual(derived_package.stage(context, engine, root / 'retained'), (destination, identity))
            import shutil
            shutil.rmtree(destination)
            with self.assertRaisesRegex(ValueError, 'missing'):
                derived_package.stage(context, engine, root / 'retained')


class InstallationSource(unittest.TestCase):
    def test_generated_suffixes_preserve_original_sources_and_reject_changed_role_locally(self):
        with tempfile.TemporaryDirectory() as temporary:
            import json
            root = Path(temporary)
            descriptor = ('schema-version: 1\nname: example\nversion: 1.0.0\nengine-version: 0.2.5\n'
                'hosts: [codex, claude]\nskills:\n  - name: dk-config\n'
                '    path: skills/dk-config/SKILL.md\n    workflow: workflows/config.yml\n'
                '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
                'resources: [workflows/]\n')
            original = {'plugin.yaml': descriptor.encode(), 'skills/dk-config/SKILL.md': b'Original entry.\n',
                        'workflows/agents/leaf.yaml': b'name: leaf\n'}
            for name, content in original.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            (root / 'plugin.yaml').write_text(descriptor.replace('hosts: [codex, claude]', 'hosts: [codex]').replace('resources: [workflows/]',
                                      'resources: [workflows/agents/leaf.yaml, generated.json]'))
            (root / 'skills/dk-config/SKILL.md').write_bytes(original['skills/dk-config/SKILL.md'] + b'Generated route.\n')
            record = {'version': 1, 'files': {name: hashlib.sha256(content).hexdigest()
                                              for name, content in original.items()},
                      'descriptor': descriptor, 'entries': {'skills/dk-config/SKILL.md': 'Original entry.\n'}}
            class Captured:
                def read_asset(self, name):
                    if name != 'host/cf_workflows/source-installation.json':
                        raise AssertionError('undeclared asset read')
                    return json.dumps(record).encode()
                def __getattr__(self, name):
                    raise AssertionError('local installation validation called engine operation ' + name)
            transport = installed_sessions.EngineTransport({'scope': {'workspace': str(root / 'workspace')}},
                                                           Captured(), roots={}, install=root)
            self.assertRegex(transport.verify_installation(), r'^[0-9a-f]{64}$')
            (root / 'workflows/agents/leaf.yaml').write_text('name: forged\n')
            with self.assertRaisesRegex(admission.AdmissionError, 'source file differs'):
                transport.verify_installation()
