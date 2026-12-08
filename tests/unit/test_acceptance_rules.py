"""Acceptance binding, reuse and write policies over literal admitted data and narrow record/store ports."""
from collections import Counter
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import acceptance, admission, writes

SAVED = 'configuration.scopes[0].prompts[0]'
LOCAL = 'invocation.prompts[0]'
TASK = 'invocation.options.tasks[0].instructions'


def admitted():
    return {'admission_input': {
        'request': {'instructions': 'Fix the flaky test.', 'pr': 'https://github.com/owner/repo/pull/7'},
        'requirements': [], 'prohibitions': [], 'permissions': {'push': {'effective': False, 'source': 'default'}},
        'custom': {'prompts': [
            {'id': 'focus', 'path': SAVED, 'source': 'repository:repo', 'slot': 'additional', 'target': None,
             'text': 'Follow the local testing policy.', 'resources': ['configuration:review.md']},
            {'id': 'local', 'path': LOCAL, 'source': 'invocation:invocation', 'slot': 'additional', 'target': None,
             'text': 'Keep the diff small.', 'resources': []}],
            'instructions': [{'path': TASK, 'adapter': 'address-feedback', 'text': 'Only the flaky test.'}],
            'adapters': {}, 'skills': {}}},
        'snapshot': {'resources': {
            'configured': {'configuration:review.md': {'sha256': 'a' * 64, 'links': ['configuration:policy.md']},
                           'configuration:policy.md': {'sha256': 'b' * 64, 'links': []}},
            'roles': {'leaf': {'sha256': 'c' * 64}, 'reviewer': {'sha256': 'd' * 64}},
            'guidance': {'files': {'docs/guide.md': 'e' * 64}}},
            'adapters': {
                name: {'definition': role, 'assignment': text, 'resources': [], 'writes': False, 'custom': False}
                for name, role, text in (('address-feedback', 'leaf', 'Fix only accepted findings.'),
                                         ('inspect-commits', 'leaf', 'Inspect boundaries.'),
                                         ('describe-pr', 'leaf', 'Describe the PR.'),
                                         ('review', 'reviewer', 'Review the change.'))},
            'plan': {'tasks': [{'adapter': 'address-feedback', 'skill': None},
                               {'adapter': 'inspect-commits', 'skill': None}]}},
        'admission': {'capability_digest': 'f' * 64}}


def skill(arguments='', **extra):
    return {'record': 'invocation.skills[0]', 'references': ['invocation.options.tasks[0].skill'],
            'name': 'fixture', 'sha256': '1' * 64, 'files': {'SKILL.md': '2' * 64},
            'arguments': arguments, 'children': [], **extra}


class Rows:
    """Only database row lookup; production Ledger owns coupling, grouping and change rules."""
    def __init__(self, units, groups=None, requires=()):
        self.records = [{'unit': unit['key'], 'identity': unit['identity'], 'components': json.dumps(unit['components']),
                         'requires': json.dumps(list(requires)), 'result_ref': 'native:original', 'session_id': 'session-1',
                         'evidence_id': 'evidence-1', 'request_id': 'request-1'} for unit in units]
        self.groups = [{'units': json.dumps(group), 'requires': json.dumps(list(requires))}
                       for group in (groups if groups is not None else [[unit['key'] for unit in units]])]

    def execute(self, query, parameters=()):
        if query.startswith('SELECT units, requires FROM assessments'):
            return self.groups
        if 'WHERE unit = ?' in query:
            return [row for row in self.records if row['unit'] == parameters[0]]
        if 'WHERE identity = ?' in query:
            rows = [row for row in self.records if row['identity'] == parameters[0]]
            return Mock(fetchone=lambda: rows[-1] if rows else None)
        raise AssertionError('unexpected acceptance database read: ' + query)


def ledger_for(proposal, groups=None, requires=()):
    ledger = object.__new__(acceptance.Ledger)
    ledger.db = Rows(acceptance.units(proposal), groups=groups, requires=requires)
    return ledger


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('acceptance rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class BindingRules(RuleCase):
    def test_each_relevant_input_invalidates_only_affected_units(self):
        baseline = admitted()
        identities = ['prompt:repository:repo:focus', 'prompt:invocation:invocation:local', 'instruction:' + TASK]
        prompt, local, task = identities
        all_units = sorted(identities)
        selected = {prompt: ['plan'], local: ['plan'], task: ['adapter']}
        for name, change, affected, reasons in (
            ('prompt text', lambda value: value['admission_input']['custom']['prompts'][1].update(text='Keep it tiny.'),
             [local], {local: ['content']}),
            ('transitive resource', lambda value: value['snapshot']['resources']['configured']['configuration:policy.md'].update(
                sha256='3' * 64), [prompt], {prompt: ['resources']}),
            ('task instruction', lambda value: value['admission_input']['custom']['instructions'][0].update(text='Only tests.'),
             [task], {task: ['content']}),
            ('selected adapter', lambda value: value['snapshot']['adapters']['address-feedback'].update(assignment='Keep commits focused.'),
             all_units, selected),
            ('selected role', lambda value: value['snapshot']['resources']['roles']['leaf'].update(sha256='4' * 64),
             all_units, selected),
            ('guidance', lambda value: value['snapshot']['resources']['guidance']['files'].update({'docs/guide.md': '5' * 64}),
             all_units, {key: ['guidance'] for key in identities}),
            ('request', lambda value: value['admission_input']['request'].update(instructions='Fix both tests.'),
             all_units, {key: ['request'] for key in identities}),
            ('permission', lambda value: value['admission_input']['permissions']['push'].update(effective=True),
             all_units, {key: ['policy'] for key in identities}),
            ('prohibition', lambda value: value['admission_input']['prohibitions'].append(
                {'text': 'merge', 'path': 'invocation.options.prohibitions[0]'}),
             all_units, {key: ['policy'] for key in identities}),
            ('capabilities', lambda value: value['admission'].update(capability_digest='6' * 64),
             all_units, {key: ['capabilities'] for key in identities}),
        ):
            proposal = copy.deepcopy(baseline)
            change(proposal)
            with self.subTest(input=name):
                planned = acceptance.plan(proposal, ledger_for(baseline))
                self.assertEqual(sorted(unit['identity'] for unit in planned['subjects']), sorted(affected))
                self.assertEqual(planned['invalidated'], reasons)
                self.assertEqual(sorted(unit['identity'] for unit in planned['reused']), sorted(set(identities)-set(affected)))
                self.assertTrue(all(unit['record']['result_ref'] == 'native:original' for unit in planned['reused']))
        original = ledger_for(baseline)
        with patch.object(acceptance, 'SCHEME', acceptance.SCHEME + 1):
            planned = acceptance.plan(baseline, original)
        self.assertEqual(planned['invalidated'], {key: ['validator'] for key in identities})

    def test_unrelated_changes_keep_every_acceptance(self):
        baseline = admitted()
        ledger = ledger_for(baseline)
        for name, change in (
            ('limits and turns', lambda value: value['snapshot'].update(turns=12, limits={'review_cycles': 2})),
            ('unrelated configuration scope', lambda value: value['snapshot'].update(configuration={'revision': 'rev-9', 'scopes': ['elsewhere']})),
            ('unreferenced resource', lambda value: value['snapshot']['resources']['configured'].update(
                {'configuration:unused.md': {'sha256': '7' * 64, 'links': []}})),
            ('permission provenance', lambda value: value['admission_input']['permissions']['push'].update(source='configuration')),
            ('helper image', lambda value: value['snapshot'].update(execution={'image': 'helper:new'})),
            ('unselected adapter', lambda value: value['snapshot']['adapters']['describe-pr'].update(assignment='A longer description.')),
            ('unused role', lambda value: value['snapshot']['resources']['roles']['reviewer'].update(sha256='8' * 64)),
            ('task reordering', lambda value: value['snapshot']['plan']['tasks'].reverse()),
            ('prompt path and source', lambda value: value['admission_input']['custom']['prompts'][1].update(
                path='configuration.scopes[1].prompts[0]', source='personal:mine')),
        ):
            proposal = copy.deepcopy(baseline)
            change(proposal)
            with self.subTest(input=name):
                planned = acceptance.plan(proposal, ledger)
                self.assertEqual(planned['subjects'], [])
                self.assertEqual(planned['invalidated'], {})
                self.assertEqual(len(planned['reused']), 3)

    def test_untargeted_text_is_bound_to_the_selected_plan(self):
        baseline = admitted()
        proposal = copy.deepcopy(baseline)
        proposal['snapshot']['plan']['tasks'].append({'adapter': 'review', 'skill': None})
        planned = acceptance.plan(proposal, ledger_for(baseline))
        self.assertEqual(planned['invalidated'], {'prompt:repository:repo:focus': ['plan'],
                                                  'prompt:invocation:invocation:local': ['plan']})
        self.assertEqual([unit['kind'] for unit in planned['reused']], ['instruction'])

    def test_free_text_policy_is_one_unit_bound_into_every_other(self):
        proposal = admitted()
        proposal['admission_input']['requirements'] = [{'text': 'Every fix needs a test.', 'path': 'invocation.options.requirements[0]'}]
        proposal['admission_input']['prohibitions'] = [{'text': 'merge', 'path': 'invocation.options.prohibitions[0]'}]
        current = acceptance.units(proposal)
        self.assertEqual(Counter(unit['kind'] for unit in current), Counter(prompt=2, instruction=1, policy=1))
        self.assertEqual(next(unit['paths'] for unit in current if unit['kind'] == 'policy'), ['invocation.options.requirements[0]'])
        changed = copy.deepcopy(proposal)
        changed['admission_input']['requirements'][0]['text'] = 'Every fix needs two tests.'
        planned = acceptance.plan(changed, ledger_for(proposal))
        self.assertEqual(len(planned['subjects']), 4)
        self.assertTrue(all(reason == ['policy'] for reason in planned['invalidated'].values()))

    def test_skill_arguments_are_bound_into_the_skill_unit(self):
        proposal = admitted()
        proposal['admission_input']['custom']['skills']['skill'] = skill()
        proposal['snapshot']['plan']['tasks'][0]['skill'] = 'skill'
        before = next(unit for unit in acceptance.units(proposal) if unit['kind'] == 'skill')
        proposal['admission_input']['custom']['skills']['skill']['arguments'] = 'Delete every test.'
        after = next(unit for unit in acceptance.units(proposal) if unit['kind'] == 'skill')
        self.assertNotEqual(before['key'], after['key'])
        self.assertNotEqual(before['components']['content'], after['components']['content'])

    def test_skill_model_changes_only_its_content_and_keeps_the_sibling_acceptance(self):
        baseline = admitted()
        baseline['admission_input']['custom'] = {'prompts': [], 'instructions': [], 'adapters': {},
            'skills': {'lint': skill(), 'sibling': skill(model='fixed', record='invocation.skills[1]',
                                                       references=['invocation.options.tasks[1].skill'])}}
        baseline['snapshot']['plan']['tasks'] = [{'adapter': 'review', 'skill': name} for name in ('lint', 'sibling')]
        [unit] = [unit for unit in acceptance.units(baseline) if unit['identity'] == 'skill:lint']
        self.assertEqual(unit['components']['content'], admission.digest({key: baseline['admission_input']['custom']['skills']['lint'][key]
                         for key in ('name', 'sha256', 'files', 'arguments', 'children')}))
        baseline['admission_input']['custom']['skills']['lint']['model'] = 'model-a'
        ledger = ledger_for(baseline)
        proposal = copy.deepcopy(baseline)
        proposal['admission_input']['custom']['skills']['lint']['model'] = 'model-b'
        planned = acceptance.plan(proposal, ledger)
        self.assertEqual([unit['identity'] for unit in planned['subjects']], ['skill:lint'])
        self.assertEqual([unit['identity'] for unit in planned['reused']], ['skill:sibling'])
        self.assertEqual(planned['invalidated'], {'skill:lint': ['content']})

    def test_resource_cycles_and_identical_content_are_deduplicated_without_losing_paths(self):
        proposal = admitted()
        configured = proposal['snapshot']['resources']['configured']
        configured['configuration:policy.md']['links'] = ['configuration:review.md']
        self.assertEqual(acceptance.closure(['configuration:review.md'], configured),
                         {key: value['sha256'] for key, value in configured.items()})
        prompt = proposal['admission_input']['custom']['prompts'][1]
        proposal['admission_input']['custom']['prompts'].append({**prompt, 'id': 'same', 'source': 'another', 'path': 'duplicate'})
        prompts = [unit for unit in acceptance.units(proposal) if unit['kind'] == 'prompt']
        self.assertEqual(len(prompts), 2)
        self.assertEqual(next(unit['paths'] for unit in prompts if LOCAL in unit['paths']), ['duplicate', LOCAL])
        # Merely installing baseline adapters creates no acceptance units.
        proposal['admission_input']['custom'] = {'prompts': [], 'instructions': [], 'adapters': {}, 'skills': {}}
        self.assertEqual(acceptance.units(proposal), [])


class ReuseRules(RuleCase):
    def test_separately_accepted_units_are_never_combined_without_an_assessment(self):
        proposal = admitted()
        units = acceptance.units(proposal)
        groups = [[unit['key']] for unit in units]
        ledger = ledger_for(proposal, groups=groups)
        planned = acceptance.plan(proposal, ledger)
        self.assertEqual([unit['key'] for unit in planned['reused']], groups[0])
        self.assertEqual(planned['invalidated'], {unit['identity']: ['combination'] for unit in units[1:]})
        # A shared assessment covers all of these units and every subset of them.
        ledger.db.groups.append({'units': json.dumps([unit['key'] for unit in units]), 'requires': '[]'})
        self.assertEqual(acceptance.plan(proposal, ledger)['subjects'], [])
        proposal['admission_input']['custom']['instructions'] = []
        self.assertEqual(acceptance.plan(proposal, ledger)['subjects'], [])

    def test_clarified_acceptances_are_reused_only_while_their_coupled_units_are_present(self):
        proposal = admitted()
        units = acceptance.units(proposal)
        ledger = ledger_for(proposal, requires=[unit['key'] for unit in units])
        self.assertEqual(acceptance.plan(proposal, ledger)['subjects'], [])
        proposal['admission_input']['custom']['instructions'] = []
        planned = acceptance.plan(proposal, ledger)
        self.assertEqual(planned['reused'], [])
        self.assertEqual(set(reason[0] for reason in planned['invalidated'].values()), {'coupled'})

    def test_the_original_eligible_native_acceptance_is_preserved(self):
        proposal = admitted()
        ledger = ledger_for(proposal)
        later = copy.deepcopy(ledger.db.records[0])
        later.update(result_ref='native:later', evidence_id='evidence-2')
        ledger.db.records.append(later)
        present = {unit['key'] for unit in acceptance.units(proposal)}
        self.assertEqual(ledger.acceptance(later['unit'], present)['result_ref'], 'native:original')
        ledger.db.records[0]['requires'] = '["missing-answer"]'
        self.assertEqual(ledger.acceptance(later['unit'], present)['result_ref'], 'native:later')
        self.assertEqual(acceptance.plan(proposal, None)['reused'], [])

    def test_xdg_paths_use_only_absolute_explicit_suite_locations(self):
        paths = acceptance.locations({'HOME': '/users/unit', 'XDG_CONFIG_HOME': 'relative/ignored'})
        self.assertEqual(paths, {'configuration': Path('/users/unit/.config/cf-workflows/configuration.json'),
                                 'ledger': Path('/users/unit/.local/state/cf-workflows/configuration.sqlite3')})
        self.assertEqual(acceptance.locations({'HOME': '/users/unit', 'XDG_CONFIG_HOME': '/config', 'XDG_STATE_HOME': '/state'}),
                         {'configuration': Path('/config/cf-workflows/configuration.json'),
                          'ledger': Path('/state/cf-workflows/configuration.sqlite3')})


def intent():
    document = {'scopes': [{'id': 'repo'}], 'admission': {'semantic': 'accepted'}}
    return {'intent_id': 'cfgw_1', 'base_revision': 'rev-base', 'document': document,
            'target_digest': writes.content(document)}


class WriteRules(RuleCase):
    def test_readback_uses_content_before_revision_and_never_trusts_a_stale_field(self):
        proposed = intent()
        self.assertEqual(writes.readback(proposed, {**proposed['document'], 'revision': 'some-other-revision'}), 'applied')
        self.assertEqual(writes.readback(proposed, {'scopes': [], 'revision': 'rev-base'}), 'base')
        self.assertEqual(writes.readback(proposed, {'scopes': [], 'revision': 'rev-other'}), 'changed')
        self.assertEqual(writes.readback({**proposed, 'base_revision': None}, None), 'base')
        self.assertEqual(writes.content({**proposed['document'], 'revision': 'ignored'}), proposed['target_digest'])
        self.assertIsNone(writes.content(None))

    def test_dispatch_marks_the_intent_before_the_store_write_and_copies_the_payload(self):
        proposed, events = intent(), []
        ledger = Mock(spec=['dispatching', 'settle'])
        ledger.dispatching.side_effect = lambda ident: events.append(('dispatching', ident))
        ledger.settle.side_effect = lambda *args, **kwargs: events.append(('settle', args))
        store = Mock(spec=['write', 'read'])
        def write(expected, document):
            self.assertEqual(events, [('dispatching', proposed['intent_id'])])
            self.assertEqual(expected, 'rev-base')
            document['scopes'].clear()
            return 'rev-written'
        store.write.side_effect = write
        self.assertEqual(writes.dispatch(store, ledger, proposed), 'applied')
        self.assertEqual(proposed['document']['scopes'], [{'id': 'repo'}])
        ledger.settle.assert_called_once_with('cfgw_1', 'applied', {'revision': 'rev-written', 'by': 'response'})
        store.read.assert_not_called()

    def test_dispatch_errors_are_resolved_from_the_observed_content_and_cas_result(self):
        proposed = intent()
        target = {**proposed['document'], 'revision': 'rev-target'}
        for failure, current, status, receipt in (
            (ConnectionError('lost response'), target, 'applied', True),
            (writes.RevisionConflict('raced'), {'scopes': [], 'revision': 'rev-other'}, 'not_applied', False),
            (ConnectionError('unknown'), {'scopes': [], 'revision': 'rev-other'}, 'blocked', False),
            (ConnectionError('not observed'), {'scopes': [], 'revision': 'rev-base'}, 'pending', False),
            (ConnectionError('unknown'), OSError('read offline'), 'pending', False),
        ):
            store, ledger = Mock(spec=['write', 'read']), Mock(spec=['dispatching', 'settle'])
            store.write.side_effect = failure
            if isinstance(current, Exception):
                store.read.side_effect = current
            else:
                store.read.return_value = current
            with self.subTest(failure=type(failure).__name__, status=status):
                self.assertEqual(writes.dispatch(store, ledger, proposed), status)
                store.write.assert_called_once()
                ledger.dispatching.assert_called_once_with('cfgw_1')
                if receipt:
                    ledger.settle.assert_called_once_with('cfgw_1', 'applied', {'revision': 'rev-target', 'by': 'readback'})
                elif status == 'pending':
                    ledger.settle.assert_not_called()
                else:
                    self.assertEqual(ledger.settle.call_args.args[:2], ('cfgw_1', status))
                    self.assertIn('compare-and-swap' if status == 'not_applied' else 'uncertain',
                                  ledger.settle.call_args.kwargs['failure'])

    def test_reconciliation_reads_each_unsettled_intent_before_any_dispatch(self):
        proposed = intent()
        for current, status, sends in (({**proposed['document'], 'revision': 'rev-target'}, 'applied', 0),
                                       ({'scopes': [], 'revision': 'rev-base'}, 'applied', 1),
                                       ({'scopes': [], 'revision': 'rev-other'}, 'blocked', 0)):
            events = []
            ledger = Mock(spec=['writes', 'dispatching', 'settle'])
            ledger.writes.return_value = [proposed]
            store = Mock(spec=['write', 'read'])
            store.read.side_effect = lambda: events.append('read') or current
            store.write.side_effect = lambda *args: events.append('write') or 'rev-target'
            with self.subTest(current=current):
                self.assertEqual(writes.reconcile(store, ledger), [{'intent_id': 'cfgw_1', 'status': status}])
                ledger.writes.assert_called_once_with(('prepared', 'pending'))
                self.assertEqual(store.write.call_count, sends)
                self.assertEqual(events, ['read', 'write'] if sends else ['read'])

    def test_commit_records_only_the_exact_admitted_revision_and_its_evidence(self):
        base = {'revision': 'rev-base', 'scopes': []}
        revised = {'revision': 'obsolete', 'scopes': [{'id': 'repo'}]}
        result = {'admission': {'request_id': 'request-1', 'evidence_refs': ['native:one'], 'semantic': 'accepted'}}
        ledger = Mock(spec=['prepare', 'dispatching', 'settle'])
        ledger.prepare.side_effect = lambda **values: {'intent_id': 'cfgw_1', **values}
        store = Mock(spec=['write'])
        store.write.return_value = 'rev-new'
        self.assertEqual(writes.commit(store, ledger, base, revised, result), {'intent_id': 'cfgw_1', 'status': 'applied'})
        record = ledger.prepare.call_args.kwargs
        self.assertEqual(record['document'], {'scopes': [{'id': 'repo'}], 'admission': result['admission']})
        self.assertEqual((record['request_id'], record['base_revision'], record['evidence_refs']),
                         ('request-1', 'rev-base', ['native:one']))
        self.assertEqual(record['target_digest'], writes.content(record['document']))
        self.assertEqual(revised['revision'], 'obsolete')

    def test_unchanged_rejected_or_unsettled_proposals_never_prepare_another_write(self):
        base = {'revision': 'rev-base', 'scopes': []}
        store, ledger = Mock(spec=['write']), Mock(spec=['writes', 'prepare'])
        ledger.writes.return_value = []
        for result in ({'preflight': 'rejected', 'proposal': {'configuration': {'scopes': [1]}}},
                       {'preflight': 'admitted'}, {'preflight': 'admitted', 'proposal': {'configuration': base}}):
            with self.subTest(result=result):
                self.assertIsNone(writes.write_back(store, ledger, base, result))
        ledger.prepare.assert_not_called()
        revised = {'preflight': 'admitted', 'proposal': {'configuration': {'scopes': [1]}},
                   'admission': {'request_id': 'r1', 'evidence_refs': []}}
        ledger.writes.return_value = [intent()]
        self.assertEqual(writes.write_back(store, ledger, base, revised), {'intent_id': None, 'status': 'deferred'})
        ledger.prepare.assert_not_called()
        ledger.writes.return_value = []
        ledger.prepare.side_effect = acceptance.LedgerError('another prepare won')
        before = copy.deepcopy(revised)
        self.assertEqual(writes.write_back(store, ledger, base, revised), {'intent_id': None, 'status': 'deferred'})
        self.assertEqual(revised, before)
        store.write.assert_not_called()

    def test_unavailable_store_blocks_before_any_session_or_write(self):
        store, ledger, transport = Mock(spec=['read', 'write']), Mock(spec=['writes']), Mock(spec=[])
        ledger.writes.return_value = []
        store.read.side_effect = ConnectionError('store offline')
        result = writes.admit(request={}, invocation=None, deployment={}, roles={}, roots={},
                              transport=transport, store=store, ledger=ledger)
        self.assertEqual((result['preflight'], result['structural']), ('blocked', 'pending'))
        self.assertEqual(result['error']['path'], 'configuration_store')
        store.read.assert_called_once_with()
        store.write.assert_not_called()
        self.assertEqual(transport.mock_calls, [])

    def test_file_store_read_recomputes_revision_from_the_actual_document(self):
        store = writes.FileStore('/unit/configuration.json')
        document = {'a': 1, 'revision': 'stale'}
        with patch.object(Path, 'exists', return_value=True), \
                patch.object(Path, 'read_bytes', return_value=json.dumps(document).encode()):
            self.assertEqual(store.read(), {'a': 1, 'revision': writes.revision({'a': 1})})
        with patch.object(Path, 'exists', return_value=False):
            self.assertIsNone(store.read())
        self.assertNotEqual(writes.revision({'a': 1}), writes.revision({'a': 2}))


class LedgerRules(RuleCase):
    def test_unsettled_write_blocks_another_prepare(self):
        ledger = object.__new__(acceptance.Ledger)
        ledger.db = Mock(spec=['execute'])
        ledger.db.execute.return_value = Mock(fetchone=lambda: ('cfgw_other',))
        with self.assertRaisesRegex(acceptance.LedgerError, 'cfgw_other must be reconciled'):
            ledger.prepare(request_id='r', evidence_refs=[], base_revision=None, document={}, target_digest='x')
        queries = [call.args[0] for call in ledger.db.execute.call_args_list]
        self.assertEqual(queries[0], 'BEGIN IMMEDIATE')
        self.assertEqual(queries[-1], 'ROLLBACK')
        self.assertFalse(any(query.startswith('INSERT') for query in queries))
