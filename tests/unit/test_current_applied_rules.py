"""Current selected application rules with acquired records and narrow ports.

No compiler, claim creation, source mount, SQL transaction or engine is needed
for wire, profile and evidence permutations. Their actual joins stay integrated.
"""
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.test_selected_applied_data import data, golden
from prfix import selected_applied as applied

rc = applied.rc


class ReportBoundaryReached(BaseException):
    """The original application guard passed and reached report verification."""


def wire_value():
    job = 'initial_' + 'a' * 20
    report = {'complete': True, 'checklist': [], 'findings': [], 'evidence': [], 'blockers': []}
    wire = {'plan': 'artifacts/' + 'b' * 64 + '.json', 'claim': 'claim_original',
            'mode': 'initial', 'round': 0, 'publication': '',
            'results': {key: {'status': 'skipped', 'output': {}}
                        for key in ('initial', 'retry', 'checklist', job)}}
    wire['results'][job] = {'status': 'succeeded', 'output': {
        'agent': 'agent_' + 'c' * 32, 'report': report, 'status': 'succeeded',
        'error': '', 'failure_class': '', 'unsafe_failure_class': ''}}
    return wire, job


def observed_values(profile=data._CODEX):
    """Explicit acquired source and dependency records, never an accepted claim."""
    value, expected = golden(profile)
    native = applied.native
    source = applied.source
    port = object.__new__(source.native.NativeAcceptPort)
    current = expected['current_run']
    for key, item in {'_descriptor': {'socket': '/unit/socket', 'token': 'f' * 64},
                      '_context': current['original_action'], '_owner': current['runtime_owner'],
                      '_caller_end_ns': 200_000_000_000, '_phase': 'execute',
                      '_operation': 'native_accept'}.items():
        object.__setattr__(port, key, copy.deepcopy(item))
    child = profile == data._CHILD
    provider = 'codex-app-server' if profile == data._CODEX else 'claude-sdk'
    model = expected['delivery']['model']
    definition = ('name: "reviewer"\ndescription: "Review changes"\n'
                  'instructions: "Inspect the declared sources."\nmodel: ' + json.dumps(model) + '\n').encode()
    skill = b'# Explicit acquired skill\n'
    entry_hash = hashlib.sha256(skill).hexdigest()
    entry = {'path': 'skills/lint/SKILL.md', 'kind': 'file', 'mode': 0o644,
             'size': len(skill), 'sha256': entry_hash}
    typed = json.dumps({'version': 1, 'entries': [entry]}, separators=(',', ':')).encode()
    selection = {'input': 'selected', 'arguments': '', 'resources': [], 'children': []}
    if child:
        selection['children'] = [{'name': 'reader', 'prompt': 'Read rules.', 'description': 'Read only',
            'tools': ['Read'], 'resources': [], 'max-turns': 2, 'max-calls': 1, 'background': False}]
    projection = {'selection': selection, 'task': 'selected-reviewer', 'model': model,
        'definition_path': 'workflows/agents/reviewer.yaml',
        'component': {'workflow': 'workflows/native.yml', 'job': expected['coordinate'].split('/jobs/')[1].split('/')[0]},
        'original_call': {**expected['call'], 'turns': expected['delivery']['turns']}}
    contract = {'sessions': {'occurrences': [{'occurrence': projection['task'], 'skills': [
        {'id': 'lint', 'entry': 'SKILL.md', 'files': {'SKILL.md': entry_hash}}]}]},
        'resolved_skills': {'lint': {'name': 'lint'}}}
    files = {'workflows/agents/reviewer.yaml': (0o644, definition),
             'workflows/native.yml': (0o644, json.dumps({'schemas': {'task-report': expected['schema']}}).encode())}
    path = 'skill-inputs/selected/SKILL.md'
    inventory = {path: {**entry, 'path': path}}
    capsule = {'original': {'prepared': {'runtime': {'providers': {'task': provider}},
        'profiles': {'task': [profile]}}, 'source_proposal': {'structural': {'component_report': {
            'selected_role': 'task', 'selected_runtime':
                'codex-app-server@0.173.0' if provider == 'codex-app-server' else 'claude-sdk@0.3.334'}}}}}
    association = {'current_run': copy.deepcopy(current), 'capture_identity': expected['capture_identity'],
                   'package_prefix': ''}
    context = source.CurrentSelectedNativeAcceptContext(files, {path: (0o644, skill)}, {}, capsule,
        association, inventory, port, Path('/unit/actions'), 200.0, _seal=source._SEAL)
    value['dependency']['definition_sha256'] = hashlib.sha256(definition).hexdigest()
    value['skill'].update(source_digest=hashlib.sha256(typed).hexdigest(), entry_content_sha256=entry_hash,
        arguments_sha256=native._digest('arguments', b''), resources_sha256=native._digest('resources', b'[]'),
        effective_tools_sha256=native._digest('effective-tools', b'["Read"]' if child else b'null'))
    child_contract = None
    if child:
        row = selection['children'][0]
        child_contract = [{'name': row['name'], 'type': 'aw-child-reader', 'prompt': row['prompt'],
            'description': row['description'], 'tools': ['Read'], 'resources': [], 'model': model,
            'effort': 'high', 'max_turns': 2, 'max_calls': 1, 'background': False}]
    value['skill']['children_contract_sha256'] = native._digest('children-contract',
        json.dumps(child_contract, separators=(',', ':')).encode())
    value['evidence']['observations'][0]['body_sha256'] = entry_hash
    if child:
        value['children'][0]['contract_sha256'] = value['skill']['children_contract_sha256']
    inputs = {'agent': expected['agent']}
    return context, {'projection': projection}, contract, inputs, expected['report_json'], value


class CurrentAppliedRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('current applied rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        clock = patch.object(rc.time, 'monotonic', return_value=100.0)
        clock.start(); self.addCleanup(clock.stop)

    def observe(self, values, value=None):
        context, record, contract, inputs, raw, saved = values
        # Native dependency and final mounted-source reads are separate ports.
        # Keep _expected, the source-byte digest, current-owner schema, and
        # complete DATA validator real; only supply acquired read results.
        with patch.object(rc, '_rpc', return_value=copy.deepcopy(saved if value is None else value)) as rpc, \
                patch.object(type(context), 'finish') as finish:
            result = applied.native.observe(context, record, contract, inputs, raw)
        rpc.assert_called_once_with(context.port._descriptor,
            {'operation': 'get_current_selected_native_dependency_v1'}, context.deadline)
        finish.assert_called_once_with()
        return result

    def test_flat_wire_rejects_round_mode_publication_and_multiple_successes(self):
        wire, job = wire_value()
        normalized, chosen, raw = applied._wire(wire)
        self.assertEqual(chosen, job)
        self.assertEqual(normalized['report'], wire['results'][job]['output']['report'])
        self.assertEqual(raw, rc.go_json(normalized['report']))
        for key, value in (('round', True), ('publication', 'publish'), ('mode', 'retry')):
            with self.subTest(field=key), self.assertRaises(rc.RuntimeUnavailable):
                applied._wire({**wire, key: value})
        changed = copy.deepcopy(wire)
        changed['results']['initial']['status'] = 'succeeded'
        with self.assertRaises(rc.RuntimeUnavailable): applied._wire(changed)
        changed = copy.deepcopy(wire)
        changed['results']['retry']['output'] = {'invented': True}
        with self.assertRaises(rc.RuntimeUnavailable): applied._wire(changed)

    def test_report_numbers_must_survive_original_canonical_roundtrip(self):
        wire, job = wire_value()
        wire['results'][job]['output']['report']['number'] = rc.strict_json(b'9007199254740993')
        self.assertIn(b'9007199254740993', applied._wire(wire)[2])
        wire['results'][job]['output']['report']['number'] = rc.strict_json(b'9007199254740993.0')
        with self.assertRaises(rc.RuntimeUnavailable): applied._wire(wire)

    def test_unsealed_constructors_and_foreign_contexts_cannot_supply_authority(self):
        source, native = applied.source, applied.native
        for constructor, args in ((source.CurrentSelectedNativeAcceptContext, [None] * 9),
                                  (native._ObservedSelectedNative, [{}, object()]),
                                  (applied.SelectedAppliedResult, [{}, False])):
            with self.subTest(constructor=constructor.__name__), self.assertRaises(rc.RuntimeUnavailable):
                constructor(*args)
        foreign = type('ForeignContext', (source.CurrentSelectedNativeAcceptContext,), {})
        with self.assertRaises(rc.RuntimeUnavailable):
            native.observe(object.__new__(foreign), {}, {}, {}, b'{}')

    def test_native_definition_prompt_report_and_entry_evidence_are_bound(self):
        values = observed_values()
        self.assertEqual(rc.strict_json(self.observe(values).evidence_json), values[-1])
        for section, field in (('dependency', 'definition_sha256'), ('dependency', 'prompt_sha256'),
                               ('dependency', 'structured_sha256'), ('skill', 'entry_content_sha256')):
            with self.subTest(section=section, field=field):
                changed = copy.deepcopy(values[-1]); changed[section][field] = '0' * 64
                with self.assertRaises(rc.RuntimeUnavailable): self.observe(values, changed)

    def test_native_profile_and_policy_cannot_replace_captured_profile(self):
        values = observed_values()
        self.observe(values)
        for profile in ('codex-app-server@0.172.0/local-skill-no-delegation-v1', data._LOCAL):
            with self.subTest(profile=profile):
                changed = copy.deepcopy(values[-1]); changed['skill']['profile'] = profile
                with self.assertRaises(rc.RuntimeUnavailable): self.observe(values, changed)
        changed = copy.deepcopy(values[-1]); changed['native_policy']['task_policy'] = {'grant': 'Read'}
        with self.assertRaises(rc.RuntimeUnavailable): self.observe(values, changed)

    def test_captured_profile_must_match_current_runtime_before_comparison(self):
        for profile in (data._CODEX, data._LOCAL, data._CHILD):
            with self.subTest(profile=profile):
                values = observed_values(profile); self.observe(values)
                context = values[0]; capsule = rc.strict_json(context.capsule_json)
                capsule['original']['source_proposal']['structural']['component_report']['selected_runtime'] = 'old-runtime'
                object.__setattr__(context, 'capsule_json', rc.go_json(capsule))
                with self.assertRaises(rc.RuntimeUnavailable): self.observe(values)

    def test_missing_required_child_or_uncertainty_cannot_be_report_evidence(self):
        values = observed_values(data._CHILD)
        self.observe(values)
        changed = copy.deepcopy(values[-1]); changed['children'] = []
        with self.assertRaises(rc.RuntimeUnavailable): self.observe(values, changed)
        changed = copy.deepcopy(values[-1]); changed['uncertainty']['selected_turn_uncertain'] = True
        with self.assertRaises(rc.RuntimeUnavailable): self.observe(values, changed)

    def test_unpermitted_app_stays_closed_and_exact_selected_intent_reaches_validation(self):
        task = {'id': 'reviewer', 'kind': 'review', 'writes': False}
        claim = {'id': 'claim_original', 'task': task['id'], 'state': 'claimed'}
        ledger = object(); plan = {'tasks': [task]}; inputs = {'claim': claim['id']}
        with patch.object(applied.app, '_claim', return_value=claim), \
                patch.object(applied.native_controls, 'inspection_only', return_value=True):
            with self.assertRaisesRegex(ValueError, 'original controlled task'):
                applied.app.accept('/unit/repository', None, ledger, plan, inputs, _ordinary_applied={})
            with self.assertRaisesRegex(ValueError, 'baseline acceptance remains HOLD'):
                applied.app.accept('/unit/repository', None, ledger, plan, inputs)
            # Check the application's exact-type dispatch only. The downstream
            # permit validator has its own rules and transaction integrations.
            with patch.object(applied, '_validate', side_effect=ReportBoundaryReached) as validate:
                with self.assertRaises(ReportBoundaryReached):
                    applied.app.accept('/unit/repository', None, ledger, plan, inputs,
                                       _ordinary_applied=object.__new__(applied._Intent))
                validate.assert_called_once()

    def test_original_app_refuses_a_native_session_already_used_by_sibling(self):
        task = {'id': 'reviewer', 'kind': 'review', 'writes': False}
        claim = {'id': 'claim_original', 'task': task['id'], 'state': 'claimed', 'agent': '',
                 'assignment': 'artifacts/original-assignment.json'}
        agent = 'agent_' + 'd' * 32
        db = Mock(spec=['execute']); db.execute.return_value.fetchone.return_value = None
        ledger = SimpleNamespace(db=db)
        inputs = {'claim': claim['id'], 'agent': agent, 'report': {}}
        with patch.object(applied.app, '_claim', return_value=claim), \
                patch.object(applied.app, 'read_artifact', return_value={'task': task}), \
                patch.object(applied.native_controls, 'inspection_only', return_value=False), \
                patch.object(applied.app, 'verify_evidence', side_effect=ReportBoundaryReached) as verify:
            with self.assertRaises(ReportBoundaryReached):
                applied.app.accept('/unit/repository', None, ledger, {'mode': 'review', 'tasks': [task]}, inputs)
            verify.assert_called_once()
            verify.reset_mock()
            db.execute.return_value.fetchone.return_value = {'task': 'sibling-reviewer'}
            with self.assertRaisesRegex(ValueError, 'one native session cannot cover more than one review occurrence'):
                applied.app.accept('/unit/repository', None, ledger, {'mode': 'review', 'tasks': [task]}, inputs)
            verify.assert_not_called()
        db.execute.assert_called_with('SELECT task FROM claims WHERE agent=? AND task!=? LIMIT 1', (agent, task['id']))

    def test_sealed_result_serializes_detached_data_without_application_authority(self):
        record = {'result': {'complete': True}, 'native': {'usage': {'cost_usd': None}}}
        result = applied.SelectedAppliedResult(record, True, _seal=applied._SEAL)
        saved = copy.deepcopy(record)
        record['result']['complete'] = False
        self.assertEqual(rc.strict_json(result.record_json), saved)
        self.assertEqual(rc.strict_json(result.result_json), saved['result'])
        self.assertEqual(rc.strict_json(result.evidence_json), saved['native'])
        self.assertTrue(result.reentry)
