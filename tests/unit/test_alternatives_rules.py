"""Alternatives policy and stage contracts, using in-memory values only.

No workflow, native session, repository, package or retained ledger is created.
The integration suite covers real pin collection, gate/recovery wiring and saves.
"""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, alignment, alternatives, configuration, entries

REPOSITORY = 'github.com/owner/repo'
PR = 'https://github.com/Owner/Repo/pull/7'
PR_URL = 'https://github.com/owner/repo/pull/7'


def scope(ident, kind, target, **saved):
    return {'id': ident, 'selector': {'kind': kind, 'id': target}, 'options': {}, 'permissions': {}, 'prompts': [],
            'skills': [], 'preferences': [], 'entries': saved}


def document(*scopes):
    return {**configuration.empty_configuration(), 'revision': 'rev-1', 'scopes': list(scopes)}


def direct(ident, instruction='Compare the retry design again.', **extra):
    return {'id': ident, 'source': 'chat:' + ident, 'instruction': instruction,
            'skill': 'cf-workflows:dk-pr-review-alternatives', 'origin': 'user', **extra}


class Options(unittest.TestCase):
    def test_baseline_options_with_provenance_and_rejections(self):
        options = entries.check_options('dk-pr-alternatives', {'selection': {'mode': 'manual'}})
        self.assertEqual(options['selection'], {'value': {**entries.ALTERNATIVES_OPTIONS['selection'],
                                                          'mode': 'manual'}, 'source': 'invocation'})
        self.assertEqual(options['scoring']['source'], 'default')
        for bad in ({'selection': {'mode': 'sometimes'}}, {'selection': {'min_score_gap': 101}},
                    {'selection': {'enabled': 'yes'}}, {'scoring': {'profile': 'fast'}}, {'unknown': 1},
                    {'assessment_prompt': ''}, {'selection': {'extra': 1}}, {'evaluation_prompt': ' '},
                    {'evaluation_prompt': 'a\0b'}, {'evaluation_prompt': 'x' * (admission.MAX_TEXT + 1)}):
            with self.assertRaises(admission.AdmissionError, msg=bad):
                entries.check_options('dk-issue-alternatives', bad)
        self.assertEqual(entries.check_options('dk-pr-alternatives', {'evaluation_prompt': ''})
                         ['evaluation_prompt']['value'], '')
        self.assertEqual(entries.check_options('dk-alternatives-review', None), {})
        with self.assertRaises(admission.AdmissionError):
            entries.check_options('dk-pr-review-alternatives', {'selection': {'mode': 'manual'}})

    def test_dk_config_saves_and_shows_entry_options(self):
        where = {'repository': REPOSITORY, 'pr': None, 'upstream': None}
        options = entries.check_options('dk-config', None)
        saved = document(scope('repo', 'repository', REPOSITORY))
        revised, changes = configuration.apply_operations(saved, [
            {'op': 'set_entry_option', 'scope': 'repo', 'entry': 'dk-pr-alternatives', 'key': 'selection',
             'value': {'mode': 'manual'}}], 'dk-config', where, options)
        self.assertEqual(revised['scopes'][0]['entries'], {'dk-pr-alternatives': {'selection': {'mode': 'manual'}}})
        self.assertEqual(changes['paths'], ['scopes.repo.entries.dk-pr-alternatives.selection'])
        shown = configuration.view(revised, where)
        self.assertEqual(shown['values']['entries.dk-pr-alternatives.selection'], {
            'value': {**entries.ALTERNATIVES_OPTIONS['selection'], 'mode': 'manual'}, 'source': 'repository:repo',
            'path': 'configuration.scopes[0].entries.dk-pr-alternatives.selection'})
        with self.assertRaises(admission.AdmissionError):  # Remove the contents explicitly first.
            configuration.apply_operations(revised, [{'op': 'remove_scope', 'scope': 'repo'}], 'dk-config', where,
                                           options)
        cleared, _ = configuration.apply_operations(revised, [
            {'op': 'unset_entry_option', 'scope': 'repo', 'entry': 'dk-pr-alternatives', 'key': 'selection'},
            {'op': 'remove_scope', 'scope': 'repo'}], 'dk-config', where, options)
        self.assertEqual(cleared['scopes'], [])
        for operation in ({'op': 'set_entry_option', 'scope': 'repo', 'entry': 'dk-ci-flakes', 'key': 'max_runs',
                           'value': 5},
                          {'op': 'unset_entry_option', 'scope': 'repo', 'entry': 'dk-pr-alternatives', 'key': 'x'}):
            with self.assertRaises(admission.AdmissionError, msg=operation):
                configuration.apply_operations(saved, [operation], 'dk-config', where, options)
        # The saved option is checked against the entry's schema when it is set.
        for key, value, path in (('unknown', 1, 'proposal.operations[0].key'),
                                 ('selection', {'mode': 'sometimes'}, 'proposal.operations[0].value.mode'),
                                 ('scoring', {'profile': 'fast'}, 'proposal.operations[0].value.profile')):
            with self.assertRaises(admission.AdmissionError) as raised:
                configuration.apply_operations(saved, [{'op': 'set_entry_option', 'scope': 'repo', 'entry':
                                                        'dk-pr-alternatives', 'key': key, 'value': value}],
                                               'dk-config', where, options)
            self.assertEqual(raised.exception.path, path)
        # dk-preferences cannot save entry options.
        with self.assertRaises(admission.AdmissionError):
            configuration.apply_operations(saved, [{'op': 'set_entry_option', 'scope': 'repo', 'entry':
                                                    'dk-pr-alternatives', 'key': 'selection', 'value': {}}],
                                           'dk-preferences', where, entries.check_options('dk-preferences', None))

    def test_saved_entry_options_apply_under_invocation_options_with_provenance(self):
        saved = document(
            scope('repo', 'repository', REPOSITORY,
                  **{'dk-pr-alternatives': {'selection': {'mode': 'automatic', 'min_score_gap': 20}}}),
            scope('this-pr', 'pr', PR_URL, **{'dk-pr-alternatives': {'selection': {'min_score_gap': 5}}}),
            scope('mine', 'personal', 'me', **{'dk-issue-alternatives': {'selection': {'mode': 'manual'}}}),
            scope('elsewhere', 'repository', 'github.com/other/repo',
                  **{'dk-pr-alternatives': {'selection': {'mode': 'manual'}}}))
        request = admission.resolve_request({'pr': PR, 'instructions': 'x'})
        layers = configuration.entry_options(saved, 'dk-pr-alternatives', request)
        self.assertEqual([(source, where) for source, where, _ in layers], [
            ('repository:repo', 'configuration.scopes[0].entries.dk-pr-alternatives'),
            ('pr:this-pr', 'configuration.scopes[1].entries.dk-pr-alternatives')])
        checked = entries.check_options('dk-pr-alternatives', {'selection': {'enabled': False}}, layers)
        self.assertEqual(checked['selection']['value'], {**entries.ALTERNATIVES_OPTIONS['selection'],
                         'mode': 'automatic', 'min_score_gap': 5, 'enabled': False})
        self.assertEqual((checked['selection']['source'], checked['selection']['sources']), ('invocation', {
            'selection.enabled': 'invocation', 'selection.min_score_gap': 'pr:this-pr',
            'selection.mode': 'repository:repo'}))
        self.assertEqual(checked['scoring'], {'value': entries.ALTERNATIVES_OPTIONS['scoring'], 'source': 'default'})
        empty = entries.check_options('dk-pr-alternatives', {'selection': {}, 'scoring': {}}, layers[:1])
        self.assertEqual((empty['selection']['value']['mode'], empty['selection']['source']),
                         ('automatic', 'repository:repo'))
        self.assertEqual(empty['scoring'], {'value': entries.ALTERNATIVES_OPTIONS['scoring'], 'source': 'default'})
        issue = entries.check_options('dk-issue-alternatives', None,
                                      configuration.entry_options(saved, 'dk-issue-alternatives', request))
        self.assertEqual((issue['selection']['value']['mode'], issue['selection']['source']), ('manual', 'personal:mine'))

    def test_invalid_saved_entry_options_reject_before_the_engine(self):
        request = admission.resolve_request({'pr': PR, 'instructions': 'x'})
        # Prove this same rule accepts a valid saved layer before checking injuries.
        self.assertEqual(configuration.entry_options(document(), 'dk-pr-alternatives', request), [])
        cases = [
            (document(scope('repo', 'repository', REPOSITORY,
                            **{'dk-pr-alternatives': {'selection': {'mode': 'sometimes'}}})),
             'configuration.scopes[0].entries.dk-pr-alternatives.selection.mode'),
            (document(scope('repo', 'repository', REPOSITORY, **{'dk-alternatives-review': {}})),
             'configuration.scopes[0].entries.dk-alternatives-review'),
            (document(scope('other', 'repository', 'github.com/other/repo',
                            **{'dk-pr-alternatives': {'unknown': 1}})),
             'configuration.scopes[0].entries.dk-pr-alternatives.unknown'),
            (document(scope('a', 'repository', REPOSITORY, **{'dk-pr-alternatives': {'selection': {'mode': 'manual'}}}),
                      scope('b', 'repository', REPOSITORY,
                            **{'dk-pr-alternatives': {'selection': {'mode': 'automatic'}}})),
             'configuration.scopes[1].entries.dk-pr-alternatives.selection.mode'),
            ({'kind': 'configuration'}, 'configuration'),
        ]
        for saved, path in cases:
            with self.subTest(path=path), self.assertRaises(admission.AdmissionError) as caught:
                configuration.entry_options(saved, 'dk-pr-alternatives', request)
            self.assertEqual(caught.exception.path, path)
        agreeing = document(
            scope('a', 'repository', REPOSITORY, **{'dk-pr-alternatives': {'selection': {'mode': 'manual'}}}),
            scope('b', 'repository', REPOSITORY,
                  **{'dk-pr-alternatives': {'selection': {'mode': 'manual', 'min_score_gap': 3}}}))
        layers = configuration.entry_options(agreeing, 'dk-pr-alternatives', request)
        self.assertEqual(entries.check_options('dk-pr-alternatives', None, layers)['selection']['value']['min_score_gap'], 3)
        with self.assertRaises(admission.AdmissionError):
            entries.check_options('dk-config', None, layers)

    def test_invalid_invocation_rejects_before_preflight(self):
        # The execution/admission port is forbidden; local input shape owns this rejection.
        with patch.object(entries, 'preflight', side_effect=AssertionError('unexpected preflight')):
            rejected, values = alternatives.admit('dk-pr-alternatives', delegate='dk-pr-alternatives',
                request={'pr': PR, 'instructions': 'Compare.'}, deployment={}, repository=Path('/unit/repo'),
                transport=None, options=None, invocation={'prompts': 'x'}, acceptance=None, roots={},
                install=Path('/unit/install'), configuration=document())
        self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', 'invocation'))
        self.assertIsNone(values)

    def test_entry_authority_and_plan_overrides_reject_before_installation(self):
        grant = {'post_findings': {'request_id': 'r1', 'instruction': 'Post.', 'source': 'chat'}}
        with patch.object(entries.dk_pr_fix, 'verify_installation',
                          side_effect=AssertionError('unexpected installation read')):
            rejected = entries.preflight('dk-pr-alternatives',
                request={'pr': PR, 'instructions': 'Compare.', 'authorizations': grant},
                deployment=None, repository=None, transport=None)
            self.assertEqual((rejected['preflight'], rejected['error']['path']),
                             ('rejected', 'request.authorizations'))
            for invocation, options, path in (
                    ({'options': {'tasks': ['review']}}, None, 'invocation'),
                    (None, {'selection': {'mode': 'never'}}, 'options.selection.mode')):
                rejected, values = alternatives.admit('dk-pr-alternatives', delegate='dk-pr-alternatives',
                    request={'pr': PR, 'instructions': 'Compare.'}, deployment=None, repository=None,
                    transport=None, options=options, invocation=invocation, acceptance=None, roots=None,
                    install=None)
                self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', path))
                self.assertIsNone(values)

    def test_option_prompts_keep_default_controls_and_bind_only_overrides(self):
        values, prompts = alternatives.option_prompts('dk-pr-alternatives', None, 'pr-alternatives')
        self.assertEqual(values, entries.ALTERNATIVES_OPTIONS)
        self.assertEqual(prompts, [])
        values, prompts = alternatives.option_prompts('dk-pr-alternatives', {
            'evaluation_prompt': 'Weigh operability heavily.', 'selection': {'prompt': 'Compare the tradeoffs.'}},
            'pr-alternatives')
        self.assertEqual(prompts, [
            {'id': 'option.evaluation_prompt', 'slot': 'additional', 'target': 'pr-alternatives',
             'text': 'Weigh operability heavily.'},
            {'id': 'option.selection.prompt', 'slot': 'selection', 'target': 'pr-alternatives',
             'text': 'Compare the tradeoffs.'}])
        with self.assertRaisesRegex(admission.AdmissionError, 'requires its prompt'):
            alternatives.option_prompts('dk-pr-alternatives', {'scoring': {'profile': 'custom'}}, 'pr-alternatives')


class EntryRules(unittest.TestCase):
    def manual(self, requested, instructions=None, **changes):
        return alternatives.manual_review(request={'pr': PR, 'instructions':
            requested['instruction'] if instructions is None else instructions}, direct=requested,
            deployment=None, repository=None, transport=None, target=None, head=None, state=None, **changes)

    def test_only_a_distinct_direct_user_request_authorizes_a_fresh_comparison(self):
        self.assertEqual(alignment.direct_request(direct('valid')), direct('valid'))
        with patch.object(alternatives, '_execute', side_effect=AssertionError('unexpected workflow execution')):
            for requested, instructions in ((direct('a1', origin='agent'), None),
                    (direct('a2', skill='cf-workflows:dk-pr-alternatives'), None),
                    ({**direct('a3'), 'extra': 1}, None), (direct('a4'), 'A different instruction.')):
                with self.subTest(request=requested):
                    self.assertEqual(self.manual(requested, instructions)['status'], 'rejected')
            composed = self.manual(direct('a5'), caller='cf-workflows:dk-pr-review')
        self.assertEqual((composed['status'], composed['error']['path']), ('rejected', 'caller'))

    def test_a_malformed_direct_request_field_is_rejected_not_raised(self):
        self.assertEqual(alignment.direct_request(direct('valid')), direct('valid'))
        for requested in (direct(''), {**direct('a6'), 'id': 7}, {**direct('a7'), 'source': 'nul\0'}):
            with self.subTest(request=requested):
                result = self.manual(requested)
                self.assertEqual((result['status'], result['error']['path']), ('rejected', 'direct'))

    def test_coordinators_compose_only_their_scope(self):
        self.assertEqual(alternatives.COMPOSERS, {
            'cf-workflows:dk-pr-fix': 'whole-problem', 'cf-workflows:dk-pr-review': 'branch'})
        for name, caller in (('dk-issue-alternatives', 'cf-workflows:dk-pr-review'),
                ('dk-pr-alternatives', 'cf-workflows:dk-pr-fix'), ('dk-pr-alternatives', 'cf-workflows:dk-pr-iter')):
            with self.subTest(name=name, caller=caller):
                rejected = alternatives.run(name, request=None, deployment=None, repository=None,
                    transport=None, target=None, state=None, caller=caller)
                self.assertEqual((rejected['status'], rejected['error']['path']), ('rejected', 'caller'))

    def test_unsupported_routes_and_legacy_assignments_are_never_concealed(self):
        legacy = {'task_key': 'alternatives:dk-pr-fix:comparison', 'claim': 'claim-1'}
        arguments = dict(request=None, deployment=None, repository=None, transport=None, target=None)
        with patch.object(alternatives, '_execute', side_effect=AssertionError('unexpected workflow execution')):
            result = alternatives.compatibility(route='whole-problem', legacy=legacy, **arguments)
            self.assertEqual((result['status'], result['legacy'], result['dispatches']), ('unsupported', legacy, 0))
            self.assertIsNot(result['legacy'], legacy)
            for route in (None, 'legacy', 'architecture', ['branch'], {'branch': True}):
                with self.subTest(route=route):
                    rejected = alternatives.compatibility(route=route, **arguments)
                    self.assertEqual((rejected['status'], rejected['error']['path']), ('rejected', 'route'))


def selection_values():
    """The selection rule consumes evaluated options and their already computed totals."""
    comparison = {'solutions': [
        {'id': ident, 'feasible': True, 'material_doubts': []} for ident in ('pr', 'smallest', 'alternative')]}
    policy = {'mode': 'semi-manual', 'enabled': True, 'min_score_gap': 10}
    totals = {'pr': 50, 'smallest': 90, 'alternative': 60}
    output = {'mode': 'auto', 'choice': 'smallest', 'confident': True, 'sensitivity': 'Low.',
              'evidence': ['issue:27'], 'reason': 'Clear lead.',
              'rejection_reasons': {'pr': 'Lower total.', 'alternative': 'Lower total.'}}
    return comparison, totals, policy, output


class SelectionRules(unittest.TestCase):
    def check(self, output=None, *, answer=None, comparison=None, totals=None, policy=None):
        valid_comparison, valid_totals, valid_policy, valid_output = selection_values()
        return alternatives.check_selection(valid_output if output is None else output,
            comparison=valid_comparison if comparison is None else comparison,
            totals=valid_totals if totals is None else totals, policy=valid_policy if policy is None else policy,
            answer=answer, citable={'issue:27'})

    def test_qualified_automatic_choice_is_accepted_without_changing_values(self):
        comparison, totals, policy, output = selection_values()
        original = copy.deepcopy((comparison, totals, policy, output))
        self.assertEqual(self.check(output, comparison=comparison, totals=totals, policy=policy), output)
        self.assertEqual((comparison, totals, policy, output), original)

    def test_disabled_manual_uncertain_tied_and_small_gap_picks_are_unqualified(self):
        comparison, totals, policy, output = selection_values()
        self.assertEqual(self.check(), output)
        for changes in ({'policy': {**policy, 'mode': 'manual'}},
                        {'policy': {**policy, 'enabled': False}},
                        {'output': {**output, 'confident': False}},
                        {'totals': {**totals, 'pr': 90}}, {'totals': {**totals, 'pr': 85}}):
            with self.subTest(changes=changes), self.assertRaises(alternatives.Unqualified):
                self.check(**changes)
        comparison['solutions'][1]['material_doubts'] = ['No independent evidence.']
        with self.assertRaises(alternatives.Unqualified):
            self.check(comparison=comparison)

    def test_automatic_abstention_has_no_implicit_choice(self):
        _, _, policy, output = selection_values()
        output = {key: value for key, value in output.items() if key not in ('reason', 'rejection_reasons')}
        output['choice'] = None
        for mode in ('automatic', 'semi-manual', 'manual'):
            self.assertIsNone(self.check(output, policy={**policy, 'mode': mode})['choice'])

    def test_manual_selection_cannot_invent_a_user_source(self):
        answer = {'answer_id': 'answer-1', 'value': 'pr'}
        output = {'mode': 'manual', 'choice': 'pr', 'user_source': 'answer-1', 'reason': 'The user chose it.',
                  'evidence': ['answer-1'], 'rejection_reasons': {'smallest': 'Not chosen.', 'alternative': 'Not chosen.'}}
        self.assertEqual(self.check(output, answer=answer), output)
        with self.assertRaises(alternatives.StageError) as caught:
            self.check({**output, 'user_source': 'answer-invented'}, answer=answer)
        self.assertEqual(caught.exception.path, 'selection.user_source')

    def test_manual_choice_requires_the_recorded_feasible_choice(self):
        comparison, _, _, _ = selection_values()
        answer = {'answer_id': 'answer-1', 'value': 'pr'}
        output = {'mode': 'manual', 'choice': 'pr', 'user_source': 'answer-1', 'reason': 'User selection.',
                  'evidence': ['answer-1'], 'rejection_reasons': {'smallest': 'Not chosen.', 'alternative': 'Not chosen.'}}
        self.assertEqual(self.check(output, answer=answer), output)
        with self.assertRaisesRegex(alternatives.StageError, 'recorded user answer'):
            self.check(output)
        with self.assertRaisesRegex(alternatives.StageError, 'differs from'):
            self.check(output, answer={**answer, 'value': 'smallest'})
        comparison['solutions'][0]['feasible'] = False
        with self.assertRaisesRegex(alternatives.StageError, 'feasible option'):
            self.check(output, answer=answer, comparison=comparison)

    def test_sole_feasible_option_requires_rejection_evidence(self):
        comparison, _, _, output = selection_values()
        for option in comparison['solutions']:
            option['feasible'] = option['id'] == 'smallest'
        with self.assertRaisesRegex(alternatives.StageError, 'substantiates every rejection'):
            self.check(output, comparison=comparison)
        output['rejected_alternatives'] = {'pr': 'Cannot meet requirements.', 'alternative': 'Cannot meet requirements.'}
        self.assertEqual(self.check(output, comparison=comparison), output)


def stage_values():
    """Explicit stage inputs; no accepted workflow is run to produce a fixture."""
    rubric = {'id': 'fix', 'scope': 'Retry handling', 'work_type': 'small_fix', 'rationale': 'A focused fix.',
              'evidence': ['issue:27'], 'weights': {'correctness': 70, 'low_loc': 30},
              'anchors': {name: {'0': 'Fails.', '50': 'Partial.', '100': 'Complete.'}
                          for name in ('correctness', 'low_loc')}}
    assessment = {'purpose': 'Bound retries.', 'scope': 'Retry path', 'work_type': 'small_fix',
                  'rationale': 'Small fix.', 'mandatory_constraints': ['Keep the public API.'],
                  'evidence': ['issue:27'], 'rubrics': [rubric]}
    decision = {'id': 'retry', 'origin': 'introduced', 'scope': 'src/retry.py', 'rubric': 'fix',
                'decision': 'Unbounded retry loop.', 'questionable': True, 'reason': 'No ceiling.',
                'evidence': ['git:src/retry.py:1']}
    inventory = {'coverage': {'introduced': 'Changed files.', 'inherited': 'Retained scheduler.'},
                 'evidence': ['git:src/retry.py'], 'decisions': [decision]}
    target = 'a' * 40
    comparison = {'rubric': 'fix', 'target_revision': target, 'alternative_coverage': 'Distinct approaches.',
                  'evidence': ['issue:27'], 'solutions': [
                      {'id': kind, 'kind': kind, 'approach': kind + ' approach', 'pros': ['Clear.'], 'cons': [],
                       'handled_edges': ['zero retries'], 'unhandled_edges': [], 'evidence': ['issue:27'],
                       'complexity': 20, 'intrusiveness': 10, 'feasible': True, 'feasibility_reason': 'Fits.',
                       'material_doubts': [], 'recommended': kind == 'smallest', 'recommendation_reason': 'Scored.',
                       'production_loc': {'min': 1, 'expected': 4, 'max': 9, 'reason': 'Estimate.'},
                       'ratings': {'correctness': rating, 'low_loc': rating},
                       'rating_evidence': {'correctness': 'Tested.', 'low_loc': 'Counted.'}}
                      for kind, rating in [('pr', 50), ('smallest', 90), ('alternative', 60)]]}
    return assessment, inventory, comparison, target


class StageRules(unittest.TestCase):
    citable = {'issue:27', 'git:src/retry.py', 'git:src/scheduler.py'}

    def check_inventory(self, inventory, scope='branch'):
        assessment, _, _, _ = stage_values()
        return alternatives.check_inventory(inventory, scope=scope, assessment=assessment,
            pins_={'changed': ['src/retry.py']}, citable=self.citable)

    def check_comparison(self, comparison, scope='branch', has_pr=True):
        assessment, inventory, _, target = stage_values()
        return alternatives.check_comparison(comparison, scope=scope, decision=inventory['decisions'][0],
            rubric=assessment['rubrics'][0], target=target, has_pr=has_pr, citable=self.citable)

    def test_scope_inventory_contracts_bind_origin_and_changed_file_evidence(self):
        _, branch, _, _ = stage_values()
        self.assertEqual(self.check_inventory(branch), branch)
        whole = {'coverage': 'The whole issue.', 'evidence': ['issue:27'], 'decisions': [
            {**branch['decisions'][0], 'origin': 'whole_problem', 'evidence': ['issue:27']}]}
        self.assertEqual(self.check_inventory(whole, 'whole-problem'), whole)
        cases = [
            ('whole-problem', {**whole, 'decisions': [{**whole['decisions'][0], 'origin': 'inherited'}]}),
            ('whole-problem', {**whole, 'decisions': [{**whole['decisions'][0], 'evidence': ['git:src/retry.py']}]}),
            ('branch', {**branch, 'coverage': 'Only the diff.'}),
            ('branch', {**branch, 'decisions': [{**branch['decisions'][0], 'evidence': ['git:src/scheduler.py']}]}),
            ('branch', {**branch, 'decisions': [{**branch['decisions'][0], 'origin': 'whole_problem'}]}),
        ]
        for scope_, candidate in cases:
            with self.subTest(scope=scope_, candidate=candidate), self.assertRaises(alternatives.StageError):
                self.check_inventory(candidate, scope_)

    def test_comparison_keeps_current_pr_and_original_target(self):
        _, _, comparison, _ = stage_values()
        self.assertEqual(self.check_comparison(comparison), comparison)
        for candidate in ({**comparison, 'solutions': comparison['solutions'][1:]},
                          {**comparison, 'target_revision': 'b' * 40}):
            with self.subTest(candidate=candidate), self.assertRaises(alternatives.StageError):
                self.check_comparison(candidate)

    def test_issue_only_comparison_does_not_invent_a_pr_candidate(self):
        _, _, comparison, _ = stage_values()
        no_pr = {**comparison, 'solutions': comparison['solutions'][1:]}
        self.assertEqual(self.check_comparison(no_pr, 'whole-problem', False), no_pr)
        with self.assertRaisesRegex(alternatives.StageError, 'pr candidate'):
            self.check_comparison(comparison, 'whole-problem', False)

    def test_whole_problem_requires_issue_requirements(self):
        requirements = [{'source': 'issue:27', 'text': 'Bound retries.'}]
        self.assertEqual(alternatives._H.requirements(requirements, 'whole-problem'), requirements)
        self.assertIsNot(alternatives._H.requirements(requirements, 'whole-problem'), requirements)
        with self.assertRaisesRegex(alternatives.StageError, 'issue requirements'):
            alternatives._H.requirements([], 'whole-problem')

    def test_helper_scores_use_persisted_weights_for_every_option(self):
        assessment, _, comparison, _ = stage_values()
        rubric = assessment['rubrics'][0]
        comparison['solutions'][0]['ratings'] = {'correctness': 80, 'low_loc': 20}
        self.assertEqual(alternatives.scores(comparison, rubric), {'pr': 62.0, 'smallest': 90.0, 'alternative': 60.0})
        claimed = copy.deepcopy(comparison)
        claimed['solutions'][0]['total'] = 80
        with self.assertRaisesRegex(alternatives.StageError, 'weighted total'):
            self.check_comparison(claimed)
