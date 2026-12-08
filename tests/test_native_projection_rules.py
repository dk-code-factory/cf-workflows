"""Native projection decisions over literal tasks and acquired source records.

Package reconstruction and the compiler's real source joins remain integration
checks. No value here represents native execution or accepted evidence.
"""
import copy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cf_workflows import admission, derived_package, dk_pr_fix

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                       'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
import prfix
from prfix import app, native_controls as consumer, prepare


class AssetsReached(BaseException):
    """Catalog validation reached subsequent materialization."""


class OriginalStateReached(BaseException):
    """The original ordering reached the first state operation."""


def projection_values(requested=None):
    requested = {'reasoning_effort': 'low'} if requested is None else requested
    task = {'id': 'task_' + 'a' * 24, 'kind': 'review', 'writes': False, 'skill': 'review',
            'definition': 'reviewer', 'definition_digest': 'b' * 64, 'assignment': 'Review exact scope.',
            'agent': copy.deepcopy(requested)}
    control = {'version': 1, 'binding': 'c' * 64, 'base_role': 'reviewer', 'base_sha256': 'b' * 64,
               'requested': copy.deepcopy(requested), 'selector': 'reviewer',
               'definition_path': 'workflows/agents/reviewer.yaml', 'definition_sha256': 'd' * 64}
    base_assignment = 'Original adapter assignment.'
    manifest = {'key': 'e' * 64, 'bindings': [{'task': 'review-original', 'occurrence': task['id'],
                'adapter': 'review', 'assignment_sha256': hashlib.sha256(base_assignment.encode()).hexdigest(),
                'native_control': control}]}
    task['native_control'] = {**copy.deepcopy(control), 'manifest': manifest['key'], 'task': 'review-original',
                             'assignment_sha256': hashlib.sha256(task['assignment'].encode()).hexdigest()}
    return task, manifest, base_assignment


def prepared_values(agent=None):
    task = {'id': 'review-original'}
    if agent is not None: task['agent'] = copy.deepcopy(agent)
    record = {'tasks': [task], 'stages': [{'groups': [['review-original']]}], 'profiles': {}}
    return {'preflight': 'prepared', 'structural': 'pending', 'semantic': None,
            'prepared': record, 'prepared_digest': admission.preparation_digest(record)}


def role_values(agent):
    prepared = prepared_values(agent)
    files = {path: (0o644, ('name: "' + role + '"\ndescription: "Independent role"\n'
                 'instructions: "Review only."\n').encode()) for role, path in dk_pr_fix.ROLES.items()}
    prepared['prepared']['catalog'] = {role: {'root': dk_pr_fix.INSTALL_ROOT, 'path': path,
        'sha256': hashlib.sha256(files[path][1]).hexdigest()} for role, path in dk_pr_fix.ROLES.items()}
    prepared['prepared_digest'] = admission.preparation_digest(prepared['prepared'])
    return prepared, files


class NativeProjectionRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('native projection attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        # The stager's fixed import is this real implementation, already loaded.
        fixed = patch.dict(sys.modules, {'_cf_native_control_source': prfix,
                           '_cf_native_control_source.native_controls': consumer})
        fixed.start(); self.addCleanup(fixed.stop)

    def test_original_selection_preserves_closed_agent_and_identity_inputs(self):
        call = {'task': 'review', 'instructions': 'Check the original scope', 'required': False, 'options': {},
                'agent': {'model': 'requested-model', 'reasoning_effort': 'low'}}
        self.assertEqual(prepare._selection(call), call)
        for agent in ({}, {'model': 'requested-model'}, {'reasoning_effort': 'high'}):
            selected = {'task': 'review', 'agent': agent}
            self.assertEqual(prepare._selection(selected), selected)
        self.assertEqual(prepare._selection('review'), {'task': 'review'})

    def test_selection_refuses_control_characters_and_unknown_agent_fields(self):
        for agent in ({'model': 'm\x7f'}, {'unknown': 'x'}):
            with self.subTest(agent=agent), self.assertRaises(ValueError):
                prepare._selection({'task': 'review', 'agent': agent})
        requested = {'model': 'requested', 'reasoning_effort': 'low'}
        result = consumer.agent(requested); requested['model'] = 'changed'
        self.assertEqual(result['model'], 'requested')

    def test_projection_preserves_empty_model_only_and_effort_values_and_detaches_marker(self):
        for requested in ({}, {'model': 'requested'}, {'reasoning_effort': 'high'}):
            task, manifest, base = projection_values(requested)
            result = consumer._project_task(task, requested, manifest, base_assignment=base)
            self.assertEqual(result, task['native_control'])
            self.assertEqual(consumer._validate_task_manifest(task, manifest), result)
            result['requested']['foreign'] = True
            self.assertEqual(manifest['bindings'][0]['native_control']['requested'], requested)

    def test_task_request_base_occurrence_marker_and_assignment_changes_refuse(self):
        task, manifest, base = projection_values()
        self.assertEqual(consumer._validate_task_manifest(task, manifest), task['native_control'])
        for injury in ('request', 'base', 'occurrence', 'marker', 'missing-agent', 'missing-marker',
                       'empty-marker', 'assignment', 'requested', 'writes', 'kind', 'definition', 'adapter'):
            bad = copy.deepcopy(task)
            if injury == 'request': bad['agent'] = {'model': 'different'}
            elif injury == 'base': bad['definition_digest'] = '0' * 64
            elif injury == 'occurrence': bad['id'] = 'task_' + '0' * 24
            elif injury == 'marker': bad['native_control']['binding'] = '0' * 64
            elif injury == 'missing-agent': bad.pop('agent')
            elif injury == 'missing-marker': bad.pop('native_control')
            elif injury == 'empty-marker': bad['native_control'] = {}
            elif injury == 'assignment': bad['assignment'] += '\nforeign input'
            elif injury == 'requested': bad['agent']['reasoning_effort'] = 'high'
            elif injury == 'writes': bad['writes'] = True
            elif injury == 'kind': bad['kind'] = 'fix'
            elif injury == 'definition': bad['definition'] = 'leaf'
            else: bad['skill'] = 'foreign'
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                consumer._validate_task_manifest(bad, manifest)
        for changed in ({**manifest, 'bindings': []},
                        {**manifest, 'bindings': manifest['bindings'] * 2}):
            with self.assertRaises(ValueError): consumer._project_task(task, task['agent'], changed)
        with self.assertRaises(ValueError):
            consumer._project_task(task, task['agent'], manifest, base_assignment=base + 'foreign')

    def test_marker_failures_and_mounted_unmarked_tasks_hold_before_any_dispatch(self):
        task, manifest, _ = projection_values()
        automatic = {'id': 'finding_verification', 'kind': 'verification'}
        with patch.object(consumer.os.path, 'lexists', return_value=True), \
                patch.object(consumer, 'validate_package', return_value=manifest), \
                patch.object(app, '_snapshot', side_effect=AssertionError('snapshot before HOLD')):
            for injury in ('valid', 'missing-agent', 'missing-marker', 'empty-marker', 'assignment',
                           'requested', 'both-removed', 'automatic'):
                bad = copy.deepcopy(task)
                if injury == 'missing-agent': bad.pop('agent')
                elif injury == 'missing-marker': bad.pop('native_control')
                elif injury == 'empty-marker': bad['native_control'] = {}
                elif injury == 'assignment': bad['assignment'] += '\nforeign input'
                elif injury == 'requested': bad['agent']['reasoning_effort'] = 'high'
                elif injury == 'both-removed': bad.pop('agent'); bad.pop('native_control')
                elif injury == 'automatic': bad = automatic
                message = 'controlled execution remains HOLD' if injury in ('valid', 'both-removed', 'automatic') else 'native control'
                with self.subTest(injury=injury), self.assertRaisesRegex(ValueError, message):
                    app.prepare_claim(Path('/unit/workspace'), object(), object(), {'tasks': [bad]}, {'task': bad['id']})

    def test_absent_controls_do_not_acquire_source_or_create_state(self):
        with patch.object(consumer, '_files', side_effect=AssertionError('source acquisition without controls')):
            self.assertIsNone(derived_package.stage_native_controls(prepared_values(), '/unit/source', '/unit/retained'))

    def test_unsupported_effort_refuses_before_source_materialization(self):
        prepared, files = role_values({'reasoning_effort': 'low'})
        role_path = dk_pr_fix.ROLES['reviewer']
        files[role_path] = (0o644, files[role_path][1] + b'reasoning-effort: "low"\n')
        base_hash = hashlib.sha256(files[role_path][1]).hexdigest()
        record = prepared['prepared']
        record['catalog']['reviewer']['sha256'] = base_hash
        record['tasks'][0].update(definition='reviewer', kind='review', writes=False, adapter='review',
                                  definition_sha256=base_hash)
        record['adapters'] = {'review': {'definition': 'reviewer'}}
        recipe = {'schema_version': 2, 'kind': 'native_control_materialization',
            'effort_operations': derived_package.NATIVE_CONTROL_OPERATIONS,
            'model_operations': derived_package.NATIVE_MODEL_OPERATIONS,
            'deadline_operations': derived_package.NATIVE_DEADLINE_OPERATIONS}
        workflow = {'jobs': {'initial': {'steps': [{'with': {'agent': {'definitions':
            {role: 'agents/' + role + '.yaml' for role in admission.ADMITTED_ROLES}}}}]}}}
        graph = {}
        for name, document in (('workflows/native.yml', workflow), (derived_package.NATIVE_CONTROL_RECIPE, recipe)):
            raw = admission.canonical(document); files[name] = (0o644, raw)
            graph[name] = {'document': document, 'sha256': hashlib.sha256(raw).hexdigest()}
        files['skill-graph.json'] = (0o644, admission.canonical(graph))
        files['closure.json'] = (0o644, admission.canonical({'files':
            {name: hashlib.sha256(raw).hexdigest() for name, (_, raw) in files.items()}}))
        positive = derived_package._native_control_assets(record, files)
        self.assertEqual(positive['assets'], {})
        self.assertEqual(positive['bindings'][0]['native_control']['requested'], {'reasoning_effort': 'low'})
        self.assertEqual(positive['bindings'][0]['native_control']['selector'], 'reviewer')
        for effort in ('max', 'ultra'):
            prepared = prepared_values({'reasoning_effort': effort})
            # Selection accepts a requested provider effort; this source recipe
            # then refuses efforts it cannot materialize, before reading files.
            self.assertEqual(consumer.agent({'reasoning_effort': effort}), {'reasoning_effort': effort})
            with self.assertRaisesRegex(ValueError, 'unsupported effort'):
                derived_package._native_control_assets(prepared['prepared'], {})
        self.assertIsNone(derived_package._native_control_assets(prepared_values({})['prepared'], {}))

    def test_stage_rejects_noncanonical_overlap_before_source_or_state(self):
        prepared = prepared_values({'reasoning_effort': 'low'})
        with patch.object(consumer, '_files', side_effect=AssetsReached):
            with self.assertRaises(AssetsReached):
                derived_package.stage_native_controls(prepared, '/unit/source', '/unit/retained')
            for destination in ('/unit/source', '/unit/source/inside', '/unit',
                                '/unit/foreign/../source', 'relative'):
                with self.subTest(destination=destination), self.assertRaises(ValueError):
                    derived_package.stage_native_controls(prepared, '/unit/source', destination)

    def test_all_five_source_roles_bind_empty_and_model_only_controls(self):
        # Upstream source acquisition/installation validation supply already
        # validated bytes; this stage's own catalog/role decisions stay real.
        for agent in ({}, {'model': 'requested'}):
            prepared, files = role_values(agent)
            with patch.object(consumer, '_files', return_value=files), \
                    patch.object(dk_pr_fix, 'verify_installation', return_value=None), \
                    patch.object(derived_package, '_native_control_assets', side_effect=AssetsReached) as next_rule:
                with self.assertRaises(AssetsReached):
                    derived_package.stage_native_controls(prepared, '/unit/source', '/unit/retained')
                next_rule.reset_mock()
                for role in dk_pr_fix.ROLES:
                    for field, value in (('root', 'foreign'), ('path', 'workflows/agents/foreign.yaml'),
                                         ('sha256', '0' * 64)):
                        changed = copy.deepcopy(prepared)
                        changed['prepared']['catalog'][role][field] = value
                        changed['prepared_digest'] = admission.preparation_digest(changed['prepared'])
                        with self.subTest(agent=agent, role=role, field=field), self.assertRaisesRegex(ValueError, 'native control.*role'):
                            derived_package.stage_native_controls(changed, '/unit/source', '/unit/retained')
                next_rule.assert_not_called()

    def test_nested_adapter_options_do_not_change_original_state_order(self):
        controls = {'tasks': [{'task': 'review', 'options': {'agent': {'unrelated': True}}}], 'finalizers': []}
        request = {'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Review this exact scope.'}
        definitions = {role: {'path': path, 'sha256': 'a' * 64} for role, path in dk_pr_fix.ROLES.items()}
        with patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, **kwargs: path), \
                patch.object(prepare, 'state_directory', side_effect=OriginalStateReached) as state, \
                patch.object(prepare, 'Ledger', side_effect=AssertionError('state must precede Ledger')):
            with self.assertRaises(OriginalStateReached):
                prepare.prepare(Path('/unit/workspace'), request, controls, 'f' * 64, object(), definitions)
            state.assert_called_once_with(Path('/unit/workspace'), create=True)
