"""Scripted source-proof wire checks; no runtime or source authority is minted."""
import base64
import copy
import hashlib
import importlib
import json
import os
from unittest.mock import patch

from test_native_control_contract import ContractFixture
import test_controlled_runtime as controls_fixture
from test_runtime_component_controls import current
from cf_workflows import admission, dk_pr_fix


def typed_hash(value):
    # Explicit declaration-ordered typed records; fixture paths are ASCII.
    raw = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


class RetainedReader(ContractFixture):
    fixture = controls_fixture.ControlledReader.fixture
    port = controls_fixture.ControlledReader.port
    evidence = controls_fixture.ControlledReader.evidence

    def proof(self, *, prefix=''):
        source = importlib.import_module(self.module.__package__ + '.retained_source')
        files = self.rc.strict_json(self.rc.go_json(current()))
        files['original_action']['workflow'] = prefix + 'workflows/helper.yml'
        captured = self.module.native_controls._files(self.source)
        complete = {prefix + path: row for path, row in captured.items()}
        complete['workspace-agents.yml'] = (0o640, b'captured workspace configuration')
        complete['external-captured/empty'] = (0o600, b'')
        entries = [{'path': 'external-captured', 'kind': 'directory', 'mode': 0o700, 'size': 0}]
        entries.extend({'path': path, 'kind': 'file', 'mode': mode, 'size': len(raw),
                        'sha256': hashlib.sha256(raw).hexdigest()}
                       for path, (mode, raw) in complete.items())
        entries.sort(key=lambda row: row['path'])
        rows = []; aliases = []; mounted = self.module.native_controls._files(self.actions)
        for mount, (mode, raw) in sorted(mounted.items()):
            rows.append({'path': mount, 'mode': mode, 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
            aliases.append({'source_path': prefix + 'workflows/' + mount, 'mount_path': mount})
        mounted_sources = {row['source_path'] for row in aliases}
        proof = {'version': 1, 'kind': 'helper-source-closure-v1', 'execution_authority': 'none',
            'current_run': files, 'capture_identity': '9' * 64,
            'source_manifest': {'version': 1, 'origin_run_id': '',
                'id': typed_hash({'version': 1, 'entries': entries}), 'entries': entries},
            'helper_capture': {'workflow': files['original_action']['workflow'],
                'bundle': {'origin_run_id': files['root_run_id'], 'id': typed_hash(rows), 'files': rows}, 'aliases': aliases},
            'sources': [{'path': row['path'], 'data': base64.b64encode(complete[row['path']][1]).decode()}
                for row in entries if row['kind'] == 'file' and row['path'] not in mounted_sources]}
        return source, proof, mounted

    def test_original_closure_reconstructs_in_memory_and_ignores_unrelated_config_capture(self):
        self.fixture(); source, proof, mounted = self.proof(prefix='packages/unit/')
        expected = self.module.native_controls._files(self.source)
        with patch.object(self.module.native_controls, '_files', side_effect=AssertionError('source-path read')):
            files, association = source._decode(proof, proof['current_run'], self.port(), mounted)
            projected = self.module.native_controls._project_call_manifest(*self.args,
                self.kwargs['original_inputs'], self.module.native_controls._validate_v2(files))
            checked = self.module.native_control_contract._parse_capture_files(files, mounted, self.args[1], projected)
        self.assertEqual(files, expected)
        self.assertEqual(projected, self.projection)
        self.assertEqual(checked['manifest'], self.args[1]['native_control']['manifest'])
        self.assertEqual(association['package_prefix'], 'packages/unit/')
        self.assertEqual(association['execution_authority'], 'none')
        self.assertNotIn('workspace-agents.yml', files)

    def test_authenticated_read_and_controls_use_one_deadline_and_physical_prefix(self):
        self.fixture(); source, proof, mounted = self.proof(prefix='packages/unit/')
        calls = []; before = proof['current_run']; port = self.port()
        def rpc(descriptor, query, deadline):
            calls.append((copy.deepcopy(query), deadline))
            if query['operation'] == 'get_current_run': return copy.deepcopy(before)
            if query['operation'] == 'get_current_source_closure_v1': return copy.deepcopy(proof)
            result = self.evidence(query); result['current_run'] = copy.deepcopy(before)
            return result
        with patch.object(self.rc, '_rpc', side_effect=rpc):
            checked = self.module.inspect_retained(port, *self.args, original_inputs=self.kwargs['original_inputs'],
                                                  _actions_root=self.actions)
        self.assertEqual([query['operation'] for query, end in calls], ['get_current_run',
            'get_current_source_closure_v1', 'inspect_component_controls_v1', 'get_current_run'])
        self.assertEqual(calls[2][0]['component']['workflow'], 'packages/unit/workflows/native.yml')
        self.assertEqual(len({end for query, end in calls}), 1)
        self.assertLessEqual(calls[0][1], port._caller_end_ns / 1_000_000_000)
        self.assertEqual(self.rc.strict_json(checked.source_json)['authenticated_source']['helper_bundle_id'],
                         proof['helper_capture']['bundle']['id'])
        with self.assertRaises(TypeError):
            self.module.inspect_retained(port, *self.args, **self.kwargs)

    def test_closed_inventory_alias_complement_and_owner_injuries_refuse(self):
        self.fixture(); source, proof, mounted = self.proof()
        for injury in ('version', 'kind', 'authority', 'current', 'capture', 'manifest-id', 'manifest-version',
                       'manifest-owner', 'entry-mode', 'entry-bool', 'entry-kind', 'entry-size', 'entry-order',
                       'directory-sha', 'bundle-id', 'bundle-owner', 'bundle-mode', 'alias-order', 'alias-source',
                       'alias-mount', 'alias-duplicate', 'source-order', 'source-missing', 'source-bytes', 'source-null'):
            changed = copy.deepcopy(proof)
            entry = changed['source_manifest']['entries'][-1]
            bundle = changed['helper_capture']['bundle']; aliases = changed['helper_capture']['aliases']
            if injury == 'version': changed['version'] = True
            elif injury == 'kind': changed['kind'] = 'foreign'
            elif injury == 'authority': changed['execution_authority'] = 'execute'
            elif injury == 'current': changed['current_run']['runtime_owner']['generation'] += 1
            elif injury == 'capture': changed['capture_identity'] = 'foreign'
            elif injury == 'manifest-id': changed['source_manifest']['id'] = '0' * 64
            elif injury == 'manifest-version': changed['source_manifest']['version'] = True
            elif injury == 'manifest-owner': changed['source_manifest']['origin_run_id'] = 'a' * 32
            elif injury == 'entry-mode': entry['mode'] = 0o1000
            elif injury == 'entry-bool': entry['mode'] = True
            elif injury == 'entry-kind': entry['kind'] = 'symlink'
            elif injury == 'entry-size': entry['size'] = 33 << 20
            elif injury == 'entry-order': changed['source_manifest']['entries'].reverse()
            elif injury == 'directory-sha': next(row for row in changed['source_manifest']['entries']
                                                if row['kind'] == 'directory')['sha256'] = '0' * 64
            elif injury == 'bundle-id': bundle['id'] = '0' * 64
            elif injury == 'bundle-owner': bundle['origin_run_id'] = 'a' * 32
            elif injury == 'bundle-mode': bundle['files'][0]['mode'] = 0o644
            elif injury == 'alias-order': aliases.reverse()
            elif injury == 'alias-source': aliases[0]['source_path'] = 'foreign'
            elif injury == 'alias-mount': aliases[0]['mount_path'] = '../foreign'
            elif injury == 'alias-duplicate': aliases[-1] = aliases[0]
            elif injury == 'source-order': changed['sources'].reverse()
            elif injury == 'source-missing': changed['sources'].pop()
            elif injury == 'source-bytes': changed['sources'][0]['data'] = 'Zm9yZWlnbg=='
            else: changed['sources'][0]['data'] = None
            # Rehash semantic injuries so a mere stale manifest/bundle identity
            # cannot account for the refusal under test.
            if injury not in ('manifest-id', 'entry-order'):
                changed['source_manifest']['id'] = typed_hash({'version': 1,
                    'entries': changed['source_manifest']['entries']})
            if injury != 'bundle-id': bundle['id'] = typed_hash(bundle['files'])
            with self.subTest(injury=injury), self.assertRaises((ValueError, TypeError)):
                source._decode(changed, proof['current_run'], self.port(), mounted)

    def test_original_expiry_stale_owner_and_mount_drift_never_return_evidence(self):
        self.fixture(); source, proof, mounted = self.proof()
        for injury in ('no-deadline', 'expired', 'stale-owner', 'mounted-drift'):
            port = self.port(carried=injury != 'no-deadline'); calls = []
            def rpc(descriptor, query, deadline):
                calls.append(query)
                if injury in ('no-deadline', 'expired'):
                    raise AssertionError('RPC after missing or expired original deadline')
                if query['operation'] == 'get_current_source_closure_v1': return copy.deepcopy(proof)
                if query['operation'] == 'inspect_component_controls_v1': return self.evidence(query)
                result = current()
                if len(calls) == 4:
                    if injury == 'stale-owner': result['runtime_owner']['generation'] += 1
                    else: (self.actions / 'native.yml').chmod(0o644)
                return result
            if injury == 'expired': port._caller_end_ns = 1
            try:
                with self.subTest(injury=injury), patch.object(self.rc, '_rpc', side_effect=rpc), \
                        self.assertRaises(self.rc.RuntimeUnavailable):
                    self.module.inspect_retained(port, *self.args, original_inputs=self.kwargs['original_inputs'],
                                                  _actions_root=self.actions)
            finally:
                (self.actions / 'native.yml').chmod(0o444)

    def test_original_compiler_consumes_only_sealed_preparation_source_and_keeps_hold(self):
        self.fixture(); source, proof, mounted = self.proof(); calls = []
        def rpc(descriptor, query, deadline):
            calls.append((query, deadline))
            return copy.deepcopy(proof) if query['operation'] == 'get_current_source_closure_v1' else current()
        with patch.object(self.rc, '_rpc', side_effect=rpc):
            context = source.preparation(self.port(operation='prepare'), _actions_root=self.actions)
        self.assertEqual([row[0]['operation'] for row in calls],
                         ['get_current_run', 'get_current_source_closure_v1', 'get_current_run'])
        self.assertEqual(len({row[1] for row in calls}), 1)
        with self.assertRaises(self.rc.RuntimeUnavailable):
            source.ControlledSourceContext({}, {}, 1000.0)
        with self.assertRaises(self.rc.RuntimeUnavailable):
            source.preparation(self.port(operation='claim'), _actions_root=self.actions)
        compiler = importlib.import_module(self.module.__package__ + '.prepare')
        core = importlib.import_module(self.module.__package__ + '.core')
        capture = importlib.import_module(self.module.__package__ + '.capture')
        prepared = self.record([{'model': 'fixture-model', 'reasoning_effort': 'low'}])
        projection = dk_pr_fix.prepared_projection(prepared['prepared'])
        controls = dict(projection['inputs']); controls.pop('request')
        namespace = self.base / 'authenticated-compiler-state'; namespace.mkdir()
        with patch.dict(os.environ, CF_WORKFLOWS_STATE=str(namespace)), \
                patch.object(capture, 'capture', return_value=copy.deepcopy(self.args[0]['snapshot'])), \
                patch.object(self.module.native_controls, '_files', side_effect=AssertionError('full-stage path reopened')):
            result = compiler.prepare(self.repo, projection['request_document'], controls, 'f' * 64, object(),
                                      controlled_source=context)
        plan = core.read_artifact(self.repo, result['plan'])
        task = next(task for task in plan['tasks'] if 'native_control' in task)
        self.assertEqual(task['native_control'], self.args[1]['native_control'])
        self.assertEqual(plan, self.args[0])
        with self.assertRaisesRegex(ValueError, 'authenticated retained source'):
            compiler.prepare(self.repo, projection['request_document'], controls, 'f' * 64,
                             controlled_source={'manifest': 'foreign'})
        object.__setattr__(context, 'deadline', 1.0)  # Deliberate expired-context injury.
        with self.assertRaises(self.rc.RuntimeUnavailable):
            context.project(task, task['agent'], base_assignment='foreign')

    def test_original_task_limit_fits_one_preparation_read_end(self):
        def record(agents):
            prepared = admission.prepare(request=self.request, configuration=None,
                invocation={'options': {'tasks': [{'stage': 'reviews'}], 'finalizers': [],
                    'reviewers': [{'task': 'review', 'agent': agent} for agent in agents],
                    'limits': {'review_cycles': 1}}}, deployment=self.deployment,
                roles=dk_pr_fix.role_catalog(self.clean),
                roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.clean})
            self.assertEqual(prepared['preflight'], 'prepared', prepared)
            self.adapter_assignments = {name: adapter['assignment']
                for name, adapter in prepared['prepared']['adapters'].items()}
            return prepared
        self.record = record
        # The original compiler adds its verifier and fixer within the 40-task
        # limit. Keep their two slots instead of expanding the allowed plan.
        self.fixture([{'model': 'fixture-model', 'reasoning_effort': 'low'}] * 38)
        source, proof, mounted = self.proof()
        def rpc(descriptor, query, deadline):
            return copy.deepcopy(proof) if query['operation'] == 'get_current_source_closure_v1' else current()
        with patch.object(self.rc, '_rpc', side_effect=rpc):
            context = source.preparation(self.port(operation='prepare'), _actions_root=self.actions)
        tasks = [task for task in self.args[0]['tasks'] if 'native_control' in task]
        self.assertEqual(len(self.args[0]['tasks']), 40)
        self.assertEqual(len(tasks), 38)
        for task in tasks:
            projected = context.project(task, task['agent'], base_assignment=self.adapter_assignments[task['skill']])
            self.assertEqual(projected, task['native_control'])
