"""Installed decision adapter rules over literal contexts, sources and reports.

Library units cover the shared reconciliation policies. These tests cover the
installed settings, report envelope, stronger identity validation, section
adapter and compiler guards without Git, SQLite, or workflow initialization.
"""
import dk_pr_fix as _policy_helpers
from prfix import decisions as decisions_policy
import copy
from pathlib import Path
import time
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix as _helpers  # noqa: F401 (installed production import path)
from cf_workflows import admission, installed_decisions, installed_workflow_state
from cf_workflows import decisions as library
from prfix import decisions, prepare as compiler

URL = 'https://github.com/o/r/pull/7'
EMPTY = {'decisions': [], 'contradictions': []}


def sources():
    return [{'id': ident, 'kind': 'comment', 'authority': authority, 'order': order, 'public': True,
             'url': URL + '#issuecomment-' + str(order + 1), 'text': ident, 'author': None, 'sha256': '0' * 64}
            for order, (ident, authority) in enumerate((('comment:1', 'maintainer'), ('comment:2', 'bot'),
                                                       ('instruction:request', 'user'), ('comment:3', 'user')))]


def decision(ident='a', status='settled', cited=('comment:1',), **extra):
    return {'id': ident, 'subject': ident, 'text': 'Decision ' + ident + '.', 'status': status,
            'scope': 'this PR', 'sources': list(cited), **extra}


def result(*items, questions=()):
    return {'summary': 'Reconciled.', 'decisions': list(items), 'contradictions': [], 'questions': list(questions),
            'language_review': {'passes': 1, 'changed': [False], 'ambiguities': []}}


def context():
    return {'kind': 'decisions_context', 'sources': sources(), 'retained': copy.deepcopy(EMPTY), 'history': None,
            'changed': [item['id'] for item in sources()], 'subjects': copy.deepcopy(EMPTY),
            'language_review_passes': 3, 'answers': [], 'published': {'entries': []}}


def checked(value):
    return decisions_policy.check_result(value, sources=sources(), retained=EMPTY, previous=None,
                                  changed={item['id'] for item in sources()}, subjects=EMPTY, passes=3)


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('decision rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class SettingsRules(RuleCase):
    def test_installed_settings_keep_defaults_and_allow_heading_and_pass_overrides(self):
        self.assertEqual(decisions.options({}), decisions.OPTIONS)
        plan = {'settings': {'decisions': {'section_heading': 'Agreed', 'language_review_passes': 2}}}
        selected = decisions.options(plan)
        self.assertEqual(selected, {**decisions.OPTIONS, 'section_heading': 'Agreed', 'language_review_passes': 2})
        selected['section_heading'] = 'Changed'
        self.assertEqual(plan['settings']['decisions']['section_heading'], 'Agreed')
        for raw, path in (({'reconciliation_prompt': 'Prefer my prompt.'}, 'reconciliation_prompt'),
                          ({'section_heading': 'A # B'}, 'section_heading'),
                          ({'section_heading': 'A\nB'}, 'section_heading'),
                          ({'section_heading': ' '}, 'section_heading'),
                          ({'language_review_passes': True}, 'language_review_passes'),
                          ({'language_review_passes': 4}, 'language_review_passes'),
                          ({'color': 'blue'}, 'settings.decisions'), ([], 'settings.decisions')):
            with self.subTest(raw=raw), self.assertRaises(decisions.DecisionError) as raised:
                decisions.options({'settings': {'decisions': raw}})
            self.assertEqual(raised.exception.path, path if path.startswith('settings.') else 'settings.decisions.' + path)

    def test_bounded_section_publication_requires_enabled_and_authorized_edit_pr(self):
        self.assertFalse(decisions.permitted({}))
        for enabled, grant in ((False, False), (False, True), (True, False), (True, True)):
            plan = {'options': {'permissions': {'edit_pr': enabled}},
                    'authorizations': {'edit_pr': {'source': 'chat:1'}} if grant else {}}
            with self.subTest(enabled=enabled, grant=grant):
                self.assertEqual(decisions.permitted(plan), enabled and grant)
        self.assertFalse(decisions.permitted({'options': {'permissions': {'edit_pr': 1}},
                                             'authorizations': {'edit_pr': {}}}))


class ReportRules(RuleCase):
    def test_report_uses_the_assigned_context_and_proposes_no_operations(self):
        value = result(decision())
        report = {'deliverables': {'decisions': value}}
        assigned = {'decisions': context()}
        self.assertEqual(decisions.check(Path('/unit/repository'), None, {}, report, assigned), value)
        for supplied, assignment, path in ((report, {}, 'assignment'),
                                           ({**report, 'operations': [{'kind': 'edit_pr'}]}, assigned, 'result'),
                                           ({}, assigned, 'deliverables'),
                                           ({'deliverables': {}}, assigned, 'deliverables')):
            with self.subTest(path=path), self.assertRaises(decisions.DecisionError) as raised:
                decisions.check(Path('/unit/repository'), None, {}, supplied, assignment)
            self.assertEqual(raised.exception.path, path)

    def test_report_must_cover_exactly_the_answers_assigned_to_the_session(self):
        answer = {'answer_id': 'a1', 'evidence_id': 'claim1', 'value': 'Use memory.', 'gate_id': 'g1'}
        record = Mock(spec=['answers', 'close'])
        record.answers.return_value = [answer]
        ledger = Mock(spec=['root'])
        ledger.root = Path('/unit/repository')
        ctx = context()
        ctx['answers'] = [{key: answer[key] for key in ('answer_id', 'evidence_id', 'value')}]
        with patch.object(decisions, '_open', return_value=record):
            self.assertEqual(decisions.check(ledger.root, ledger, {}, {'deliverables': {'decisions': result()}},
                                            {'decisions': ctx}), result())
            record.answers.return_value = [answer, {**answer, 'answer_id': 'a2', 'value': 'Use SQLite.'}]
            with self.assertRaisesRegex(ValueError, 'recorded during the native turn'):
                decisions.check(ledger.root, ledger, {}, {'deliverables': {'decisions': result()}}, {'decisions': ctx})
        self.assertEqual(record.close.call_count, 2)

    def test_malformed_identities_are_rejected_as_decision_errors(self):
        question = {'id': 'q1', 'question': 'Which?', 'sources': ['comment:1'], 'blocking': True}
        self.assertEqual(checked(result(decision(), questions=[question]))['questions'], [question])
        cases = {
            'supersedes-null': (result(decision(supersedes=None)), 'result.decisions[0].supersedes'),
            'supersedes-string': (result(decision(supersedes='a')), 'result.decisions[0].supersedes'),
            'supersedes-object': (result(decision(supersedes=[{}])), 'result.decisions[0].supersedes'),
            'source-object': (result(decision(cited=[{'id': 'comment:1'}])), 'result.decisions[0].sources'),
            'question-source-array': (result(questions=[{**question, 'sources': [['comment:1']]}]), 'result.questions[0].sources'),
            'question-id-number': (result(questions=[{**question, 'id': 1}]), 'result.questions[0].id'),
            'question-id-duplicate': (result(questions=[question, question]), 'result.questions[1].id')}
        for name, (value, path) in cases.items():
            with self.subTest(name=name), self.assertRaises(decisions.DecisionError) as raised:
                checked(value)
            self.assertEqual(raised.exception.path, path)


class SectionRules(RuleCase):
    def test_decision_text_cannot_forge_a_marker(self):
        forged = decision(text='Use SQLite <!-- cf-workflows:decision b -->')
        value = result(forged)
        body = decisions.draft(value, 'Intro\n', 'Decisions', sources())['body']
        self.assertEqual(decisions.draft(value, body, 'Decisions', sources())['body'], body)
        _, section, _ = decisions_policy.split_section(body, 'Decisions')
        self.assertEqual([entry['decision'] for entry in decisions_policy._entries(section) if entry['decision']], ['a'])

    def test_split_section_heading_scan_is_linear_on_long_whitespace(self):
        line = '# a' + ' ' * 20000 + 'b'
        started = time.monotonic()
        self.assertEqual(decisions_policy.split_section(line + '\n', 'Decisions'), (line + '\n', None, ''))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(decisions_policy.split_section('## Decisions ##  \n- x', 'Decisions')[1],
                         ['## Decisions ##  ', '- x'])

    def test_split_section_follows_commonmark_fences_and_rejects_ambiguous_sections(self):
        cases = {
            'inline-backticks': '```code``` explains it\n\n## Decisions\n- x\n',
            'longer-opener': '````\n```\n## Decisions\n````\n\n## Decisions\n- x\n',
            'closer-with-info': '```\n``` text\n## Decisions\n```\n\n## Decisions\n- x\n',
            'indented-code': '    ```\n\n## Decisions\n- x\n'}
        for name, body in cases.items():
            with self.subTest(name=name):
                self.assertEqual(decisions_policy.split_section(body, 'Decisions')[1], ['## Decisions', '- x', ''])
        _, section, after = decisions_policy.split_section('## Decisions\n- x\n```\n# Inside\n```\n# After\n', 'Decisions')
        self.assertEqual((section[-1], after), ('```', '# After\n'))
        with self.assertRaisesRegex(decisions.DecisionError, 'several.*sections'):
            decisions_policy.split_section('## Decisions\n- x\n## Decisions\n- y\n', 'Decisions')


class SourceRules(RuleCase):
    def test_a_discussion_over_the_result_bound_is_collected_and_reconciled_whole(self):
        plan = {'pr': {'url': URL, 'host': 'github.com'}, 'instructions': 'Reconcile.', 'options': {}}
        discussion = {'comments': [
            {'id': 100 + n, 'user': {'id': 2, 'login': 'reviewer', 'type': 'User'},
             'author_association': 'MEMBER', 'created_at': '2026-11-25T10:01:00Z',
             'html_url': URL + '#issuecomment-' + str(100 + n), 'body': 'Note ' + str(n) + '.'}
            for n in range(decisions_policy.MAX_ITEMS + 4)]}
        captured, published = decisions.collect(plan, discussion, heading='Decisions')
        self.assertEqual(len(captured), decisions_policy.MAX_ITEMS + 5)
        self.assertEqual(published, {'present': False, 'entries': []})
        self.assertEqual({item['id'] for item in captured},
                         {'instruction:request'} | {'comment:' + str(100 + n) for n in range(decisions_policy.MAX_ITEMS + 4)})
        output = result(decision(cited=['comment:100']))
        self.assertEqual(decisions_policy.check_result(output, sources=captured, retained=EMPTY, previous=None,
                         changed={item['id'] for item in captured}, subjects=EMPTY, passes=3), output)


class PreparationRules(RuleCase):
    def test_duplicate_and_parallel_dependent_decisions_are_rejected_by_the_compiler(self):
        definitions = {role: b'fixture' for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        adapters = {name: {'kind': kind, 'assignment': 'Fixture assignment.'}
                    for name, kind in (('reconcile-decisions', 'decisions'), ('describe-pr', 'description'))}
        def compile_selection(selection):
            return compiler.prepare(Path('/unit/repository'), {'pr': URL, 'instructions': 'Reconcile.'},
                                    {'tasks': selection, 'finalizers': [], 'adapters': adapters}, 'exec-unit',
                                    Mock(spec=[]), definitions=definitions)
        closed_ledger = Mock(spec=['close'])
        source_read = Mock(side_effect=RuntimeError('reached-source-reader'))
        with patch.object(Path, 'resolve', lambda path, *args, **kwargs: path), \
                patch.object(compiler, 'state_directory', return_value=Path('/unit/state')), \
                patch.object(compiler, 'Ledger', return_value=closed_ledger), \
                patch.object(compiler, '_helper_manifest', source_read):
            for selection, message in ((['reconcile-decisions', 'dk-workflows:dk-pr-decisions'], 'exactly one occurrence'),
                                       ([['reconcile-decisions', 'describe-pr']], 'in parallel with reconcile-decisions')):
                with self.subTest(selection=selection), self.assertRaisesRegex(ValueError, message):
                    compile_selection(selection)
            source_read.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, '^reached-source-reader$'):
                compile_selection(['reconcile-decisions', 'describe-pr'])
            source_read.assert_called_once()


class EntryRules(RuleCase):
    def test_direct_entry_rejects_foreign_authority_custom_prompts_and_preset_overrides(self):
        grant = {'request_id': 'r1', 'instruction': 'Publish the decisions.', 'source': 'chat:1'}
        request = {'pr': URL, 'instructions': 'Reconcile decisions.'}
        cases = [({'request': {**request, 'authorizations': {action: grant}}}, 'request.authorizations')
                 for action in ('push', 'reply', 'merge')] + [
                 ({'options': {'reconciliation_prompt': 'Prefer my prompt.'}}, 'options.reconciliation_prompt'),
                 ({'invocation': {'options': {'tasks': []}}}, 'invocation'),
                 ({'invocation': {'prompts': []}}, 'invocation')]
        closed = Mock(side_effect=AssertionError('invalid entry reached shared preflight'))
        with patch.object(library.dk_pr_fix, 'preflight', closed):
            for changes, path in cases:
                args = {'request': request, 'configuration': None, 'deployment': {},
                        'repository': Path('/unit/repository'), 'transport': closed, **changes}
                with self.subTest(path=path):
                    rejected = library.installed(**args)
                    self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', path))
        closed.assert_not_called()
        valid = {'preflight': 'admitted', 'inputs': {'settings': {}}}
        with patch.object(library.dk_pr_fix, 'preflight', return_value=valid) as admission_port:
            admitted = library.installed(request=request, configuration=None, deployment={},
                repository=Path('/unit/repository'), transport=Mock(spec=[]),
                options={'section_heading': 'Agreed decisions', 'language_review_passes': 2})
        self.assertEqual(admitted['inputs']['settings'],
                         {'decisions': {'section_heading': 'Agreed decisions', 'language_review_passes': 2}})
        self.assertEqual(admission_port.call_args.kwargs['defaults'], library.PRESET)


def installed_record():
    options = copy.deepcopy(admission.DEFAULTS)
    options.update(copy.deepcopy(library.PRESET))
    adapter = admission.check_adapter(library.ADAPTER, admission.BUNDLED_ADAPTERS[library.ADAPTER], 'unit')
    return {'original': {'pr': admission.pr_identity(URL, 'request.pr'), 'logical_run': 'decisions-unit',
                         'original_instructions': 'Reconcile decisions.', 'authorizations': {}},
            'semantic_required': False, 'custom': {'skills': [], 'prompts': [], 'preferences': []},
            'tasks': [{'id': 'reconcile', 'adapter': library.ADAPTER, 'kind': adapter['kind'],
                       'writes': False, 'resources': [], 'path': 'tasks.reconcile'}],
            'stages': [{'kind': 'tasks', 'phase': 'tasks', 'groups': [['reconcile']]},
                       {'kind': 'publication', 'phase': 'tasks'}],
            'adapters': {library.ADAPTER: adapter}, 'prompts': [], 'preferences': [],
            'effective_permissions': {name: {'effective': False} for name in admission.ACTIONS},
            'limits': copy.deepcopy(options['limits']),
            'options': {key: {'value': value, 'source': 'default'} for key, value in options.items()}}


def installed_port(options=None):
    port = object.__new__(installed_decisions.DecisionsTransport)
    port.context = {'request': {'inputs': {'entry_inputs': {'options': options}}}}
    port.contract = installed_workflow_state.contract(installed_decisions.ENTRY)
    return port


class InstalledPresetRules(RuleCase):
    def test_prepared_custom_semantic_and_resource_inputs_refuse(self):
        record, port = installed_record(), installed_port()
        self.assertIsNone(port._check_prepared(record))
        mutations = [lambda v: v.update(semantic_required=True),
            lambda v: v['custom'].update(skills=['other']), lambda v: v['custom'].update(prompts=['other']),
            lambda v: v['custom'].update(preferences=['other']), lambda v: v['tasks'][0].update(resources=['other']),
            lambda v: v['original'].update(pr=None)]
        for mutate in mutations:
            changed = copy.deepcopy(record)
            mutate(changed)
            with self.subTest(record=changed), self.assertRaises(admission.AdmissionError):
                port._check_prepared(changed)

    def test_projection_keeps_fixed_graph_authority_and_explicit_section_options(self):
        record = installed_record()
        record['original']['authorizations']['edit_pr'] = {
            'request_id': 'edit-1', 'instruction': 'Publish decisions.', 'source': 'chat:1'}
        record['effective_permissions']['edit_pr']['effective'] = True
        for options, expected in ((None, {}), ({'section_heading': 'Agreed decisions', 'language_review_passes': 2},
                {'decisions': {'section_heading': 'Agreed decisions', 'language_review_passes': 2}})):
            with self.subTest(options=options):
                port = installed_port(options)
                self.assertIsNone(port._check_prepared(record))
                projected = port._prepared_projection(record)
                inputs = projected['inputs']
                self.assertEqual(inputs['tasks'], library.PRESET['tasks'])
                self.assertEqual(inputs['reviewers'], [])
                self.assertEqual(inputs['finalizers'], [])
                self.assertEqual(inputs['settings'], expected)
                self.assertEqual(set(inputs['adapters']), {library.ADAPTER})
                self.assertEqual({key for key, value in inputs['permissions'].items() if value}, {'edit_pr'})
        self.assertEqual(record['options']['settings']['value'], {})

    def test_retained_preset_controls_and_settings_are_validated_directly(self):
        valid = installed_port()._prepared_projection(installed_record())['inputs']
        self.assertIsNone(installed_decisions.check_inputs(valid))
        mutations = [lambda v: v['tasks'].append('fix'),
            lambda v: v['adapters'][library.ADAPTER].update(writes=True),
            lambda v: v['permissions'].update(push_commits=True), lambda v: v['permissions'].update(edit_pr=1),
            lambda v: v['permissions'].pop('merge'), lambda v: v['finalizers'].append('review'),
            lambda v: v['settings'].update(invented=True),
            lambda v: v['settings'].update(decisions={'language_review_passes': True}),
            lambda v: v['settings'].update(decisions={'reconciliation_prompt': 'Custom'}),
            lambda v: v.update(resources=['other']), lambda v: v.update(accounts='other'),
            lambda v: v.update(turns=True), lambda v: v.update(turns=0), lambda v: v.update(limits=[]),
            lambda v: v.update(ci=[]), lambda v: v.update(merge_method=None)]
        for mutate in mutations:
            changed = copy.deepcopy(valid)
            mutate(changed)
            with self.subTest(inputs=changed), self.assertRaises(admission.AdmissionError):
                installed_decisions.check_inputs(changed)


class InstalledResultRules(RuleCase):
    def test_result_requires_exact_booleans_and_coherent_readiness(self):
        port = installed_port()
        valid = {'complete': True, 'ready': False, 'provisional': False}
        for outputs in (valid, {**valid, 'ready': True}, {**valid, 'complete': False},
                        {**valid, 'complete': False, 'provisional': True}):
            with self.subTest(outputs=outputs):
                self.assertEqual(port._outputs({'outputs': outputs}), outputs)
        for outputs in ({**valid, 'complete': 1}, {**valid, 'complete': False, 'ready': True},
                        {**valid, 'provisional': True}, {**valid, 'invented': True},
                        {key: value for key, value in valid.items() if key != 'ready'}, None):
            with self.subTest(outputs=outputs), self.assertRaises(admission.AdmissionError):
                port._outputs({'outputs': outputs})
