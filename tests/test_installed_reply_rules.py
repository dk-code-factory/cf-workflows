"""Installed reply policy and binding rules use values and narrow record/result ports."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import (admission, derived_package, dk_pr_feedback, dk_pr_fix, installed_admission,
    installed_plans, installed_recovery, installed_semantics, installed_workflow_state, installed_workflows,
    scoped_admission)

ENTRY, WORKFLOW = 'dk-pr-feedback-reply', 'workflows/feedback-reply.yml'
GRANTS = {'reply': {'request_id': 'reply-original', 'instruction': 'Answer the affected feedback.', 'source': 'chat:reply'},
          'resolve_thread': {'request_id': 'resolve-original', 'instruction': 'Resolve fully answered threads.',
                             'source': 'chat:resolve'}}


def context():
    return {'version': 1, 'skill': ENTRY, 'scope': {'version': 1, 'skill': ENTRY, 'request_id': 'original',
        'workspace': '/unit/repository', 'original_root': '/unit/install', 'original_digest': '1' * 64,
        'host_digest': '2' * 64, 'request_digest': '3' * 64}, 'request': {'inputs': {
        'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'run',
        'request': {'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Answer the affected feedback.',
                    'authorizations': {}}, 'configuration': None,
        'deployment': {'controller': {'run-timeout': '2h'},
            'execution': {'mode': 'container', 'image': 'fixture/helper@sha256:' + 'a' * 64},
            'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}}}}}


def reservation():
    ctx = context()
    scope = ctx['scope']
    root = Path('/unit/state/installed-sessions') / installed_recovery.request_key(scope)
    key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                            'skill': ENTRY, 'target': WORKFLOW})
    inputs = {'request': 'requests/' + 'a' * 64 + '.json', 'limits': {}, 'permissions': {}, 'ci': {},
              'merge_method': 'squash', 'accounts': [], 'settings': {}, 'resources': [], 'turns': 8}
    identity = {'digest': '4' * 64, 'host_digest': scope['host_digest'], 'name': admission.SUITE,
                'version': '1.2.3', 'engine_version': '2.3.4', 'skill': ENTRY, 'workflow': WORKFLOW}
    pure = {'version': 1, 'kind': 'dispatcher-plan-pure-v1', 'selection_binding': 'captured-config-only',
        'execution_authority': 'none', 'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
        'policy_revision': scoped_admission.POLICY_REVISION, 'bound': True, 'pending': True, 'admitted': False,
        'selected_role': 'selected', 'selected_runtime': installed_plans.CODEX_RUNTIME,
        'original_package_digest': scope['original_digest'], 'derived_package_digest': identity['digest'],
        'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'identity': '5' * 64, 'config_sha256': '6' * 64, 'sources_digest': '7' * 64,
        'inputs_digest': installed_plans.inputs_digest(inputs),
        'boundaries': [{'coordinate': WORKFLOW + '/feedback/prepare', 'kind': 'container',
                        'identity': '8' * 64, 'status': 'pending_execution_admission'}], 'occurrences': []}
    workflow = {'intent': {'scope': copy.deepcopy(scope), 'derived_root': str(root / 'packages' / key),
        'derived_digest': identity['digest'], 'inputs': inputs,
        'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}}, 'expected_pure_identity': pure['identity']}
    configured = {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
        'selection_binding': 'actual-configured-runner', 'selected_role': 'selected',
        'selected_runtime': installed_plans.CODEX_RUNTIME, 'identity': '9' * 64}
    record = {'schema_version': 1, 'kind': 'installed_workflow_request', 'attempted': True,
        'binding': {'scope': copy.deepcopy(scope), 'prepared_digest': 'a' * 64,
                    'request_inputs_digest': admission.digest(ctx['request']['inputs']),
                    'identity': identity, 'pure': pure, 'workflow': copy.deepcopy(workflow)},
        'configured': configured, 'workflow': {**workflow, 'expected_identity': configured['identity']}}
    return root, scope, key, record


def transport():
    port = object.__new__(installed_workflows.FeedbackReplyTransport)
    port.context = context()
    port.contract = installed_workflow_state.contract(ENTRY)
    port.identity = reservation()[3]['binding']['identity']
    port.engine = Mock(spec=['read_workflow_result', 'read_workflow_gates'])
    return port


def projection(port, status='succeeded'):
    scope = port.context['scope']
    return {'version': 1, 'run_id': 'b' * 32, 'status': status, 'package': copy.deepcopy(port.identity),
        'provenance': {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
            'skill': ENTRY, 'purpose': 'workflow'}}


def result(port, outputs=None, status='succeeded', ready=True):
    value = {'version': 1, 'workflow': projection(port, status), 'plan_identity': '9' * 64,
             'terminal': status in ('succeeded', 'failed', 'canceled', 'skipped'), 'succeeded': status == 'succeeded',
             'ready': ready}
    if ready:
        value['outputs'] = outputs if outputs is not None else {'complete': True, 'provisional': False}
    return value


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('installed reply rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class AuthorityRules(IsolatedRules):
    def prepare(self, actions=(), enabled=(), *, configured=(), prohibited=()):
        ctx = context()['request']['inputs']
        request = {**ctx['request'], 'authorizations': {action: GRANTS[action] for action in actions}}
        configuration = None
        if configured or prohibited:
            configuration = {'schema_version': 1, 'kind': 'configuration', 'suite': admission.SUITE, 'revision': 'rev-1',
                'resources': [], 'scopes': [{'id': 'all', 'selector': {'kind': 'personal', 'id': 'me'},
                    'permissions': {action: True for action in configured}, 'options': {'prohibitions': list(prohibited)},
                    'prompts': [], 'skills': [], 'preferences': []}],
                'admission': {'structural': 'pending', 'semantic': None, 'request_id': None, 'context_digest': None,
                              'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}
        role_bytes = {role + '.yaml': f'name: "{role}"\ndescription: "Role"\ninstructions: "Follow the assignment."\n'.encode()
                      for role in admission.ADMITTED_ROLES}
        roles = {role: {'root': 'roles', 'path': role + '.yaml',
                        'sha256': hashlib.sha256(role_bytes[role + '.yaml']).hexdigest()} for role in admission.ADMITTED_ROLES}
        roots = {'repository': '/unit/repository', 'roles': '/unit/roles'}
        checks = admission._prepare_checks(request=request, configuration=configuration,
            invocation={'permissions': {action: True for action in enabled}, 'options': dk_pr_feedback.preset(ENTRY)},
            deployment=ctx['deployment'], roles=roles, roots=roots, defaults=None)
        try:
            demand = next(checks)
            while True:
                kind = demand[0]
                if kind in ('roles', 'resources'):
                    reader = admission._role_checks if kind == 'roles' else admission._resource_checks
                    reads = reader(demand[1], roots, demand[2])
                    try:
                        read = next(reads)
                        while True:
                            read = reads.send(role_bytes[read[1]])
                    except StopIteration as complete:
                        response = complete.value
                elif kind == 'guidance':
                    response = {'files': {}, 'symlinks': {}}
                else:
                    self.assertEqual(kind, 'bootstrap')
                    response = {'role': admission.VALIDATOR_ROLE, 'sha256': 'f' * 64, 'structural': 'accepted',
                                'semantic': None, 'bootstrap': True, 'skills': [], 'prompts': []}
                demand = checks.send(response)
        except StopIteration as complete:
            return complete.value

    def test_reply_resolution_grants_and_projection_remain_independent(self):
        for actions in ((), ('reply',), ('resolve_thread',), ('reply', 'resolve_thread')):
            with self.subTest(actions=actions):
                record = self.prepare(actions, actions)
                port = transport()
                port._check_prepared(record)
                projected = dk_pr_fix.prepared_projection(record)
                self.assertEqual(projected['request_document']['authorizations'], {a: GRANTS[a] for a in actions})
                self.assertEqual({k for k, v in projected['inputs']['permissions'].items() if v},
                                 {dict(reply='reply_to_feedback', resolve_thread='resolve_threads')[a] for a in actions})

    def test_configured_permissions_without_original_grants_supply_no_authority(self):
        record = self.prepare(configured=tuple(GRANTS))
        for action in GRANTS:
            permission = record['effective_permissions'][action]
            self.assertTrue(permission['enabled'])
            self.assertFalse(permission['authorized'])
            self.assertFalse(permission['effective'])
        self.assertEqual(dk_pr_fix.prepared_projection(record)['request_document']['authorizations'], {})

    def test_disabled_permissions_and_configured_prohibitions_refuse_each_grant(self):
        for action in GRANTS:
            with self.subTest(action=action):
                record = self.prepare((action,))
                with self.assertRaisesRegex(admission.AdmissionError, 'not enabled'):
                    transport()._check_prepared(record)
                with self.assertRaisesRegex(admission.AdmissionError, 'prohibition'):
                    self.prepare((action,), (action,), prohibited=(action,))

    def test_transport_guard_refuses_foreign_authority_and_custom_inputs(self):
        record = self.prepare()
        port = transport()
        port._check_prepared(record)
        foreign = copy.deepcopy(record)
        foreign['effective_permissions']['push']['effective'] = True
        with self.assertRaisesRegex(admission.AdmissionError, 'only reply and resolve_thread'):
            port._check_prepared(foreign)
        for changed in ({**record, 'semantic_required': True},
                        {**record, 'custom': {**record['custom'], 'skills': ['lint-skill']}}):
            with self.assertRaisesRegex(admission.AdmissionError, 'no custom inputs'):
                port._check_prepared(changed)


class EntryRules(IsolatedRules):
    def call(self, *, authorizations=None, invocation=None, options=None):
        ctx = context()['request']['inputs']
        port = Mock()
        value = dk_pr_feedback.preflight(ENTRY, request={**ctx['request'], 'authorizations': authorizations or {}},
            deployment=ctx['deployment'], repository=Path('/unit/repository'), transport=port,
            invocation=invocation, options=options)
        self.assertEqual(port.mock_calls, [])
        return value

    def test_foreign_authority_and_forged_or_custom_invocations_refuse(self):
        cases = ({'authorizations': {'push': GRANTS['reply']}}, {'invocation': {'permissions': {'push': True}}},
                 {'invocation': {'options': {'tasks': []}}}, {'invocation': {'adapters': {}}},
                 {'invocation': {'tasks': [{'stage': 'responses'}]}},
                 {'invocation': {'skills': [{'id': 'lint-skill'}]}})
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assertEqual(self.call(**arguments)['preflight'], 'rejected')

    def test_custom_blank_nonboolean_unknown_options_refuse(self):
        self.assertEqual(dk_pr_feedback.check_options(ENTRY, {'resolve_answered_threads': False})[
            'resolve_answered_threads'], {'value': False, 'source': 'invocation'})
        for options in ({'reply_prompt': 'custom'}, {'reply_prompt': ' '}, {'resolve_answered_threads': 1},
                        {'resolve_answered_threads': 'true'}, {'unknown': True}):
            with self.subTest(options=options):
                self.assertEqual(self.call(options=options)['preflight'], 'rejected')

    def test_false_resolution_option_accepts_reply_and_refuses_resolution_grant(self):
        options = {'resolve_answered_threads': False, 'reply_prompt': admission.REPLY_PROMPT}
        # A valid invocation reaches the downstream structural-admission port, with the real reply preset.
        with patch.object(dk_pr_fix, 'preflight', return_value={'preflight': 'rejected'}) as downstream:
            self.call(authorizations={'reply': GRANTS['reply']}, options=options)
        self.assertEqual(downstream.call_args.kwargs['invocation']['options'], dk_pr_feedback.preset(ENTRY))
        refused = self.call(authorizations=GRANTS, options=options)
        self.assertIn('resolve_answered_threads is false', refused['error']['message'])

    def test_forged_entry_controls_and_missing_result_api_refuse(self):
        ctx = context()
        ctx['request']['inputs']['entry_inputs'] = {'controls': {'turns': 1}}
        with self.assertRaisesRegex(admission.AdmissionError, 'native controls'):
            installed_admission.dispatch(ctx, Mock())
        with self.assertRaisesRegex(admission.AdmissionError, 'workflow-result API'):
            installed_workflows.dispatch(context(), Mock(spec=[]))


class ResultRules(IsolatedRules):
    def test_boolean_completion_and_provisional_pairs_preserve_meaning(self):
        port = transport()
        for complete, provisional in ((False, False), (False, True), (True, False)):
            with self.subTest(complete=complete, provisional=provisional):
                supplied = result(port, {'complete': complete, 'provisional': provisional})
                self.assertEqual(port._outputs(supplied), {'complete': complete, 'provisional': provisional})
                port.engine.read_workflow_result.return_value = supplied
                actual = port.observe({'expected_identity': '9' * 64}, projection(port))
                self.assertEqual(actual['status'], 'complete' if complete else 'settled')
                self.assertEqual((actual['complete'], actual['provisional']), (complete, provisional))
                self.assertNotIn('ready', actual)
                self.assertNotIn('clean_review', actual)

    def test_extra_missing_integer_string_and_incompatible_outputs_refuse(self):
        port = transport()
        port._outputs(result(port))
        invalid = [{'complete': True}, {'provisional': False}, {'complete': True, 'provisional': False, 'ready': True},
                   {'complete': 1, 'provisional': False}, {'complete': True, 'provisional': 0},
                   {'complete': 'true', 'provisional': False}, {'complete': False, 'provisional': 'false'},
                   {'complete': True, 'provisional': True}]
        for outputs in invalid:
            with self.subTest(outputs=outputs), self.assertRaises(admission.AdmissionError):
                port._outputs(result(port, outputs))

    def test_run_package_provenance_plan_and_lifecycle_must_match(self):
        port = transport()
        original = result(port)
        workflow = {'expected_identity': '9' * 64}
        self.assertEqual(port._observation(original, workflow, 'b' * 32, result=True), original)
        mutations = [lambda v: v.update(plan_identity='7' * 64), lambda v: v['workflow'].update(run_id='8' * 32),
            lambda v: v['workflow']['package'].update(workflow='workflows/main.yml'),
            lambda v: v['workflow']['package'].update(skill='dk-pr-feedback-read'),
            lambda v: v['workflow']['package'].update(digest='9' * 64),
            lambda v: v['workflow']['package'].update(host_digest='9' * 64),
            *[lambda v, field=field: v['workflow']['provenance'].update({field: '9' * 64})
              for field in ('source_digest', 'workspace_digest', 'request_digest', 'host_digest')],
            lambda v: v['workflow']['provenance'].update(skill='dk-pr-feedback-read'),
            lambda v: v.update(terminal=False), lambda v: v.update(succeeded=False), lambda v: v.update(unexpected=True)]
        for mutate in mutations:
            with self.subTest(mutate=mutate), self.assertRaises(admission.AdmissionError):
                changed = copy.deepcopy(original)
                mutate(changed)
                port._observation(changed, workflow, 'b' * 32, result=True)

    def test_running_gates_and_terminal_unreadable_omit_application_outputs(self):
        port = transport()
        workflow = {'expected_identity': '9' * 64}
        for status, expected in (('running', 'waiting'), ('canceled', 'blocked')):
            with self.subTest(status=status):
                port.engine.read_workflow_result.return_value = result(port, status=status, ready=False)
                port.engine.read_workflow_gates.return_value = {'version': 1, 'session': projection(port, status),
                    'plan_identity': workflow['expected_identity'], 'gates': []}
                actual = port.observe(workflow, projection(port, status))
                self.assertEqual(actual['status'], expected)
                self.assertNotIn('outputs', actual['workflow_result'])
                self.assertNotIn('complete', actual)
        self.assertEqual(port.engine.read_workflow_gates.call_count, 1)

    def test_gate_binding_must_name_the_original_workflow_and_scope(self):
        port = transport()
        workflow = {'expected_identity': '9' * 64}
        gates = {'version': 1, 'session': projection(port, 'running'), 'plan_identity': '9' * 64, 'gates': []}
        port.engine.read_workflow_gates.side_effect = lambda **args: copy.deepcopy(gates)
        self.assertEqual(port._workflow_gates(workflow, 'b' * 32), gates)
        gates['session']['provenance']['skill'] = 'dk-pr-feedback-address'
        with self.assertRaises(admission.AdmissionError):
            port._workflow_gates(workflow, 'b' * 32)


class ReservationRules(IsolatedRules):
    def test_retained_runtime_definition_output_and_capture_fields_must_match(self):
        root, scope, key, original = reservation()
        self.assertEqual(installed_workflow_state.validate(original, root, scope), (key, root))
        mutations = [lambda v: v['configured'].update(selected_runtime='replacement'),
            lambda v: v['binding']['pure'].update(sources_digest='7' * 64, identity='8' * 64),
            lambda v: (v['binding']['pure']['boundaries'][0].update(identity='7' * 64),
                       v['binding']['pure'].update(identity='8' * 64)),
            lambda v: v['binding']['pure'].update(outputs_digest='7' * 64),
            lambda v: v['workflow']['intent']['inputs'].update(tasks=[]),
            lambda v: v['workflow']['intent'].update(derived_root='/unit/foreign')]
        for mutate in mutations:
            with self.subTest(mutate=mutate), self.assertRaises((admission.AdmissionError, ValueError)):
                changed = copy.deepcopy(original)
                mutate(changed)
                installed_workflow_state.validate(changed, root, scope)

    def test_configured_refusal_and_oversized_reservation_cannot_be_promoted(self):
        root, scope, key, original = reservation()
        pure = original['binding']['pure']
        selected = original['configured']
        self.assertEqual(installed_workflow_state.configured(selected, pure), selected)
        with self.assertRaises(admission.AdmissionError):
            installed_workflow_state.configured({**selected, 'bound': False}, pure)
        with self.assertRaisesRegex(admission.AdmissionError, 'byte bound'):
            installed_workflow_state.bounded({'padding': 'x' * (installed_workflow_state.MAX_RECORD_BYTES + 1)})


class RecoveryRules(IsolatedRules):
    def audit_records(self, outer, workflow, receipt):
        root, scope, key, _ = reservation()
        values = {root / 'outer-request.json': outer, root / 'workflows' / (root.name + '.json'): workflow}
        if receipt is not None:
            values[root / 'packages' / (key + '.json')] = receipt
        # The audit's real cross-record and scope checks run. Only file enumeration,
        # existence and bounded record acquisition are replaced by literal values.
        def paths(path, pattern):
            return iter(candidate for candidate in values if candidate.parent == path and candidate.match(pattern))
        with patch.object(Path, 'glob', paths), patch.object(Path, 'exists', lambda path: path in values), \
                patch.object(Path, 'is_dir', return_value=False), \
                patch.object(derived_package, 'read', side_effect=lambda path: copy.deepcopy(values[path])):
            return installed_recovery.audit(root)

    def records(self):
        root, scope, key, record = reservation()
        outer = {'schema_version': 1, 'kind': 'installed_outer_request', 'scope': scope}
        receipt = {'schema_version': 1, 'key': key, 'identity': copy.deepcopy(record['binding']['identity'])}
        return outer, record, receipt

    def test_receipt_workflow_skill_host_key_and_digest_substitutions_refuse(self):
        outer, record, receipt = self.records()
        self.audit_records(outer, record, receipt)
        mutations = [lambda v: v['identity'].update(workflow='workflows/feedback-read.yml'),
            lambda v: v['identity'].update(workflow='workflows/feedback-address.yml'),
            lambda v: v['identity'].update(workflow='workflows/main.yml'),
            *[lambda v, skill=skill: v['identity'].update(skill=skill)
              for skill in ('dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-fix', 'unknown')],
            lambda v: v['identity'].update(host_digest='a' * 64), lambda v: v['identity'].update(digest='a' * 64),
            lambda v: v.update(key='a' * 64)]
        for mutate in mutations:
            with self.subTest(mutate=mutate), self.assertRaises((ValueError, admission.AdmissionError)):
                changed = copy.deepcopy(receipt)
                mutate(changed)
                self.audit_records(outer, record, changed)
        with self.assertRaisesRegex(ValueError, 'no matching original package receipt'):
            self.audit_records(outer, record, None)

    def test_outer_scope_and_reservation_substitutions_refuse(self):
        outer, record, receipt = self.records()
        self.audit_records(outer, record, receipt)
        for field in ('skill', 'original_digest', 'host_digest', 'request_digest'):
            with self.subTest(field=field), self.assertRaises((ValueError, admission.AdmissionError)):
                changed = copy.deepcopy(outer)
                changed['scope'][field] = 'unknown' if field == 'skill' else 'a' * 64
                self.audit_records(changed, record, receipt)
        record['workflow']['intent']['derived_root'] = '/unit/foreign'
        with self.assertRaises((ValueError, admission.AdmissionError)):
            self.audit_records(outer, record, receipt)

    def test_reply_cannot_be_reinterpreted_as_a_configuration_session(self):
        root, scope, key, record = reservation()
        session = {'intent': {'scope': scope, 'derived_root': record['workflow']['intent']['derived_root'],
            'derived_digest': 'a' * 64, 'inputs': {}}, 'correlation_key': 'original', 'purpose': 'configuration',
            'result_workflow': 'workflows/configure-explain.yml', 'result_job': 'explain', 'result_step': 'session',
            'expected_pure_identity': 'a' * 64}
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported installed session skill'):
            installed_recovery.session(session, False, root, scope)
        configured_scope = {**scope, 'skill': 'dk-config'}
        configured_key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                                           'skill': 'dk-config', 'target': 'workflows/configure-explain.yml'})
        session['intent'] = {**session['intent'], 'scope': configured_scope,
                            'derived_root': str(root / 'packages' / configured_key)}
        self.assertEqual(installed_recovery.session(session, False, root, configured_scope)[1], configured_key)

    def test_reply_cannot_be_reinterpreted_as_a_semantic_index(self):
        root, scope, key, record = reservation()
        database = Mock()
        current_scope = scope
        def query(sql):
            if sql == 'PRAGMA user_version':
                value = [(1,)]
            elif sql == 'SELECT type, name, sql FROM sqlite_master':
                value = [('table', name, statement) for name, statement in installed_semantics.INDEX_SCHEMA.items()]
            elif sql.startswith('PRAGMA table_info('):
                value = installed_semantics.INDEX_COLUMNS[sql[len('PRAGMA table_info('):-1]]
            elif sql == 'PRAGMA index_list(request_scope)':
                value = []
            elif sql == 'PRAGMA index_list(session_slots)':
                value = [(0, 'unique-correlation', 1, 'u', 0)]
            elif sql == 'PRAGMA index_info(unique-correlation)':
                value = [(0, 1, 'correlation')]
            elif sql == 'SELECT count(*) FROM request_scope':
                value = [(1,)]
            elif sql == 'SELECT content FROM request_scope WHERE singleton=1':
                value = [(admission.canonical(current_scope).decode(),)]
            elif sql == 'SELECT sequence, correlation, content FROM session_slots ORDER BY sequence':
                value = []
            else:
                raise AssertionError('unconfigured record read: ' + sql)
            cursor = Mock()
            cursor.fetchall.return_value = value
            cursor.fetchone.return_value = value[0] if value else None
            cursor.__iter__ = Mock(return_value=iter(value))
            return cursor
        database.execute.side_effect = query
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported installed semantic skill'):
            installed_recovery.index(database, root, scope)
        current_scope = {**scope, 'skill': 'dk-config'}
        configured_root = root.parent / installed_recovery.request_key(current_scope)
        self.assertEqual(installed_recovery.index(database, configured_root, current_scope), (current_scope, []))
