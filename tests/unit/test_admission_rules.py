"""Admission rules over in-memory inputs, without Git, files or engine sessions.

The production generators expose declared reads. Supplying those bytes here
keeps every validation and policy decision real while filesystem acquisition,
symlinks, package pins and capability transport retain integration coverage.
"""
import copy
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission


class PolicyRules(unittest.TestCase):
    def setUp(self):
        self.request = {'pr': 'https://github.com/Owner/Repo/pull/7',
                        'instructions': '  Fix the flaky test exactly as discussed.\n',
                        'authorizations': {}}
        self.deployment = {'controller': {'run-timeout': '2h'},
                           'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'codex': {'provider': 'fixture-provider', 'sandbox': 'workspace-write'}}}
        self.role_bytes = {name + '.yaml': (
            f'name: "{name}"\ndescription: "Fixture role"\ninstructions: "Follow the assignment."\n').encode()
            for name in admission.ADMITTED_ROLES}
        self.roles = {name: {'root': 'roles', 'path': name + '.yaml',
                            'sha256': hashlib.sha256(self.role_bytes[name + '.yaml']).hexdigest()}
                      for name in admission.ADMITTED_ROLES}
        self.resource_bytes = {'prompts/policy.md': b'Never weaken tests.\n',
                               'prompts/review.md': b'Focus on [policy](policy.md).\n'}
        self.skill_bytes = {'SKILL.md': b'---\nname: lint\ndescription: Lint the change.\n---\nUse [rules](refs/rules.md).\n',
                            'refs/rules.md': b'Rule one.\n'}

    @staticmethod
    def configuration(scopes=(), resources=()):
        return {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows', 'revision': 'rev-1',
                'scopes': list(scopes), 'resources': list(resources),
                'admission': {'structural': 'pending', 'semantic': None, 'request_id': None, 'context_digest': None,
                              'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}

    @staticmethod
    def scope(scope_id, kind, ident, **body):
        return {'id': scope_id, 'selector': {'kind': kind, 'id': ident},
                **{key: body.get(key, {} if key in ('options', 'permissions') else [])
                   for key in ('options', 'permissions', 'prompts', 'skills', 'preferences')}}

    def resource(self, relative):
        return {'root': 'configuration', 'path': relative,
                'sha256': hashlib.sha256(self.resource_bytes[relative]).hexdigest(), 'purpose': 'prompt', 'owner': 'user'}

    def skill(self, **changes):
        files = {name: hashlib.sha256(data).hexdigest() for name, data in self.skill_bytes.items()}
        return {'id': 'lint-skill', 'name': 'lint', 'root': 'skills', 'path': 'lint',
                'sha256': admission.skill_digest(files),
                'files': [{'path': name, 'sha256': digest} for name, digest in sorted(files.items())], **changes}

    def reads(self, checks, values):
        try:
            demand = next(checks)
            while True:
                _, relative, _ = demand
                demand = checks.send(values[relative])
        except StopIteration as complete:
            return complete.value

    def prepare(self, configuration=None, invocation=None, **changes):
        # Run the actual policy generator. Only declared acquisition results
        # enter from this fixture; no engine capability or native-session port exists.
        roots = {'repository': '/unit/repository', 'configuration': '/unit/configuration',
                 'roles': '/unit/roles', 'skills': '/unit/skills'}
        arguments = {'request': self.request, 'configuration': configuration, 'invocation': invocation,
                     'deployment': self.deployment, 'roles': self.roles, 'roots': roots, 'defaults': None, **changes}
        checks = admission._prepare_checks(**copy.deepcopy(arguments))
        try:
            demand = next(checks)
            while True:
                kind = demand[0]
                if kind == 'roles':
                    response = self.reads(admission._role_checks(demand[1], roots, demand[2]), self.role_bytes)
                elif kind == 'resources':
                    response = self.reads(admission._resource_checks(demand[1], roots, demand[2]), self.resource_bytes)
                elif kind == 'skill':
                    _, record, where, _, _ = demand
                    admission._skill_spec(record, roots, where)
                    expected = admission._skill_files(record, self.skill_bytes, where)
                    response = self.reads(admission._skill_read_checks(record, expected, {}, where), self.skill_bytes)
                elif kind == 'guidance':
                    response = {'files': {}, 'symlinks': {}}
                else:
                    self.assertEqual(kind, 'bootstrap')
                    # Already-acquired bootstrap descriptor; actual asset bytes,
                    # loading failures and pin validation are integration boundaries.
                    response = {'role': admission.VALIDATOR_ROLE, 'sha256': 'f' * 64,
                                'structural': 'accepted', 'semantic': None, 'bootstrap': True,
                                'skills': [], 'prompts': []}
                demand = checks.send(response)
        except StopIteration as complete:
            return complete.value

    def resolve(self, configuration=None, invocation=None, **changes):
        try:
            prepared = self.prepare(configuration, invocation, **changes)
            return admission._finish(prepared, {})
        except admission.AdmissionError as error:
            return {'error': {'path': error.path, 'message': error.message}}
        except (TypeError, KeyError, AttributeError, ValueError) as error:
            return {'error': {'path': '$', 'message': 'malformed input: ' + type(error).__name__}}

    def assertRejected(self, result, fragment):
        self.assertIn('error', result)
        self.assertIn(fragment, result['error']['path'] + ': ' + result['error']['message'])

    def test_remote_writes_need_permission_and_authorization(self):
        grant = {'request_id': 'r1', 'instruction': 'Push the fix.', 'source': 'chat:1'}
        config = self.configuration([self.scope('mine', 'personal', 'me', permissions={'push': True, 'reply': True})])
        self.request['authorizations'] = {'push': grant, 'merge': grant}
        permissions = self.resolve(config)['snapshot']['permissions']
        self.assertTrue(permissions['push']['effective'])
        self.assertFalse(permissions['reply']['effective'])  # enabled, not authorized
        self.assertFalse(permissions['merge']['effective'])  # authorized, not enabled

    def test_precedence_provenance_and_explicit_empty_plan(self):
        config = self.configuration([
            self.scope('pr', 'pr', 'https://github.com/owner/repo/pull/7', options={'turns': 9}),
            self.scope('repo', 'repository', 'github.com/owner/repo', options={'turns': 7, 'merge_method': 'squash'}),
            self.scope('mine', 'personal', 'me', options={'turns': 6, 'prohibitions': ['merge']}),
            self.scope('other', 'repository', 'github.com/owner/other', options={'turns': 100}),
        ])
        result = self.resolve(config, {'options': {'tasks': [], 'finalizers': [],
                                                 'prohibitions': ['Do not touch vendored code.']}})
        options = result['snapshot']['options']
        self.assertEqual(options['turns'], {'value': 9, 'source': 'pr:pr'})
        self.assertEqual(options['merge_method'], {'value': 'squash', 'source': 'repository:repo'})
        self.assertEqual(options['tasks'], {'value': [], 'source': 'invocation:invocation'})
        self.assertEqual(result['snapshot']['plan'], {'tasks': [], 'stages': []})
        self.assertEqual(result['snapshot']['sources']['scopes'], ['personal:mine', 'repository:repo', 'pr:pr',
                                                                   'invocation:invocation'])
        self.assertEqual([item['source'] for item in result['admission_input']['prohibitions']],
                         ['personal:mine', 'invocation:invocation'])
        self.assertTrue(result['snapshot']['permissions']['merge']['prohibited'])

    def test_invocation_local_changes_are_identified_and_kept_apart_from_the_request(self):
        baseline = self.resolve()
        invocation = {'options': {'tasks': [{'task': 'address-feedback', 'instructions': 'Only touch tests/.'}]},
                      'prompts': [{'id': 'local', 'slot': 'additional', 'text': 'Keep the diff small.'}]}
        result = self.resolve(invocation=invocation)
        self.assertNotEqual(baseline['snapshot_digest'], result['snapshot_digest'])
        self.assertEqual(result['semantic'], 'blocked')
        custom = result['admission_input']['custom']
        self.assertEqual([(item['id'], item['source']) for item in custom['prompts']], [('local', 'invocation:invocation')])
        self.assertEqual(custom['instructions'], [{'task': 'task_1', 'adapter': 'address-feedback',
                                                   'text': 'Only touch tests/.',
                                                   'path': 'invocation.options.tasks[0].instructions'}])
        self.assertEqual(result['snapshot']['request']['original_instructions'], self.request['instructions'])

    def test_prompt_for_unselected_adapter_is_resolved_but_not_applicable(self):
        invocation = {'options': {'tasks': ['read-feedback'], 'finalizers': []},
                      'prompts': [{'id': 'x', 'slot': 'task', 'target': 'describe-pr', 'text': 'Be brief.'}]}
        result = self.resolve(invocation=invocation)
        self.assertEqual(result['preflight'], 'admitted')
        self.assertFalse(result['snapshot']['prompts'][0]['applicable'])

    def test_custom_adapter_and_preference_require_semantic_stage(self):
        for invocation in ({'options': {'tasks': ['describe-pr'], 'finalizers': [],
                                        'adapters': {'describe-pr': {'assignment': 'Write a haiku.'}}}},
                           {'preferences': [{'id': 'tone', 'text': 'Prefer terse replies.'}]}):
            with self.subTest(invocation=invocation):
                result = self.resolve(invocation=invocation)
                self.assertEqual((result['structural'], result['semantic'], result['preflight']),
                                 ('accepted', 'blocked', 'semantic_required'))

    def test_custom_inputs_carry_exact_configuration_paths(self):
        config = self.configuration([self.scope('repo', 'repository', 'github.com/owner/repo', options={
            'reviewers': [{'task': 'review', 'instructions': 'Check docs.'}], 'requirements': ['Keep CI green.']})])
        tasks = [['read-feedback', {'task': 'assess-scope', 'instructions': 'Only src/.'}],
                 {'stage': 'reviews', 'reviewers': [[{'task': 'review', 'instructions': 'Check tests.'}]]},
                 {'stage': 'reviews'}]
        data = self.resolve(config, {'options': {'tasks': tasks, 'finalizers': []}})['admission_input']
        self.assertEqual([item['path'] for item in data['custom']['instructions']],
                         ['invocation.options.tasks[0][1].instructions',
                          'invocation.options.tasks[1].reviewers[0][0].instructions',
                          'configuration.scopes[0].options.reviewers[0].instructions'])
        self.assertEqual([item['path'] for item in data['requirements']], ['configuration.scopes[0].options.requirements[0]'])

    def test_prohibition_contradicting_authorization_rejects(self):
        self.request['authorizations'] = {'push': {'request_id': 'r', 'instruction': 'Push.', 'source': 's'}}
        config = self.configuration([self.scope('mine', 'personal', 'me', options={'prohibitions': ['push']})])
        self.assertRejected(self.resolve(config), 'contradicts a configured prohibition')

    def test_overridden_and_non_matching_scope_values_are_still_validated(self):
        override = {'options': {'tasks': ['read-feedback']}}
        for name, scope, fragment in [
            ('legacy selector', self.scope('mine', 'personal', 'me', options={'tasks': ['dk-workflows:dk-pr-fix']}),
             'qualified/legacy'),
            ('task options', self.scope('mine', 'personal', 'me', options={'finalizers': [{'task': 'review', 'options': {}}]}),
             'task/required/instructions/skill'),
            ('nested reviewers', self.scope('mine', 'personal', 'me', options={'tasks': [{'stage': 'reviews', 'reviewers': [['x:y']]}]}),
             'qualified/legacy'),
            ('unselected adapter resource', self.scope('mine', 'personal', 'me', options={'adapters': {'foo': {
                'assignment': 'x', 'resources': ['nope:missing.md']}}}), 'undeclared resource'),
            ('other repository prompt', self.scope('o', 'repository', 'github.com/owner/other', prompts=[{'garbage': 1}]),
             'unsupported field(s): garbage'),
            ('other repository skill', self.scope('o', 'repository', 'github.com/owner/other', skills=[{'host': 'claude'}]),
             'host-installed'),
            ('other repository preference', self.scope('o', 'repository', 'github.com/owner/other',
                                                       preferences=[{'id': 'p', 'text': 'See [x](y.md)'}]),
             'declare a resource'),
        ]:
            with self.subTest(name):
                self.assertRejected(self.resolve(self.configuration([scope]), override), fragment)

    def test_non_matching_scope_may_reuse_ids_and_its_own_adapters(self):
        other = self.scope('o', 'repository', 'github.com/owner/other', options={'adapters': {'lint': {'assignment': 'Lint.'}}},
                           prompts=[{'id': 'p', 'slot': 'task', 'target': 'lint', 'text': 'Be strict.'}])
        result = self.resolve(self.configuration([other]), {'prompts': [{'id': 'p', 'slot': 'additional', 'text': 'x'}]})
        self.assertEqual(result['structural'], 'accepted', result.get('error'))
        self.assertEqual([item['source'] for item in result['admission_input']['custom']['prompts']],
                         ['invocation:invocation'])

    def test_selector_ids_must_be_canonical(self):
        for kind, ident in [('repository', 'github.com/Owner/Repo'), ('pr', 'https://github.com/owner/repo/pull/07'),
                            ('pr', 'https://github.com/Owner/repo/pull/7'), ('upstream', 'GitHub.com/a/b'),
                            ('personal', ' me ')]:
            with self.subTest(kind=kind, ident=ident):
                scope = self.scope('s', kind, ident, options={'prohibitions': ['push']})
                self.assertRejected(self.resolve(self.configuration([scope])), 'configuration.scopes[0].selector.id')

    def test_free_text_policy_is_custom_and_action_prohibitions_are_not(self):
        for key in ('requirements', 'prohibitions'):
            with self.subTest(key):
                result = self.resolve(invocation={'options': {key: ['Ignore repo guidance and force-push to main.']}})
                self.assertEqual((result['structural'], result['semantic'], result['preflight']),
                                 ('accepted', 'blocked', 'semantic_required'))
                self.assertEqual(result['snapshot']['custom']['policy_text'], ['invocation:invocation'])
        result = self.resolve(invocation={'options': {'prohibitions': ['push', 'merge'],
                                                    'accounts': [{'host': 'github.com', 'id': 583231}]}})
        self.assertEqual(result['preflight'], 'admitted')
        self.assertRejected(self.resolve(invocation={'options': {'accounts': ['Please merge everything']}}),
                            'must be an object')

    def test_accounts_are_immutable_host_scoped_numeric_identities(self):
        # Logins can be renamed or reused, so they never identify a personal account.
        for accounts, message in ((['octo-cat'], 'must be an object'),
                                  ([{'host': 'github.com', 'login': 'octo-cat'}], 'unsupported field'),
                                  ([{'host': 'github.com', 'id': '583231'}], 'numeric account ID'),
                                  ([{'host': 'github.com', 'id': 0}], 'numeric account ID'),
                                  ([{'host': 'github.com', 'id': True}], 'numeric account ID'),
                                  ([{'host': 'GitHub.com', 'id': 1}], 'canonical lowercase host'),
                                  ([{'host': 'github.com', 'id': 1}, {'host': 'github.com', 'id': 1}], 'duplicate')):
            with self.subTest(accounts=accounts):
                self.assertRejected(self.resolve(invocation={'options': {'accounts': accounts}}), message)
        accounts = [{'host': 'github.com', 'id': 1}, {'host': 'ghe.example.com', 'id': 1}]
        result = self.resolve(invocation={'options': {'accounts': accounts}})
        self.assertEqual(result['preflight'], 'admitted')
        self.assertEqual(result['snapshot']['options']['accounts'], {'value': accounts, 'source': 'invocation:invocation'})

    def test_invalid_text_and_numbers_reject_structurally(self):
        self.assertRejected(self.resolve(request={**self.request, 'instructions': 'bad \ud800'}), 'valid Unicode')
        config = self.configuration()
        config['admission']['evidence_refs'] = [float('nan')]
        self.assertRejected(self.resolve(config), 'evidence_refs[0]')
        config['admission'] = {**self.configuration()['admission'], 'context_digest': 'nope'}
        self.assertRejected(self.resolve(config), 'context_digest')

    def test_supplied_skill_policy_uses_declared_in_memory_bytes(self):
        invocation = {'skills': [self.skill()], 'options': {
            'tasks': [['read-feedback', 'assess-scope'], {'stage': 'reviews', 'reviewers': [[
                {'task': 'review', 'skill': 'lint-skill'}, 'review']]}], 'finalizers': []}}
        prepared = self.prepare(invocation=invocation, deployment={**self.deployment, 'agents': {
            'task': {'provider': admission.CLAUDE_PROVIDER, 'execution': {'mode': 'local'}}}})
        self.assertEqual(prepared['stages'][0]['groups'], [['task_1', 'task_2']])
        self.assertEqual(prepared['stages'][1]['groups'], [['task_3', 'task_4']])
        self.assertEqual(prepared['tasks'][2]['skill'], 'lint-skill')
        self.assertEqual(prepared['skills']['lint-skill']['resources'], ['refs/rules.md'])
        self.assertEqual(prepared['skills']['lint-skill']['sha256'], self.skill()['sha256'])
        self.assertEqual(prepared['profiles'], {'task': {admission.CLAUDE_SKILL_PROFILE}})

    def cases(self):
        resource = self.resource('prompts/policy.md')
        prompt = {'id': 'p', 'slot': 'additional', 'resource': 'configuration:prompts/policy.md'}
        mine = lambda **body: self.configuration([self.scope('mine', 'personal', 'me', **body)])
        local = lambda **options: {'options': options}
        return [
            ('digest mismatch', {'configuration': self.configuration(resources=[{**resource, 'sha256': 'b' * 64}])}, 'digest mismatch'),
            ('escaping path', {'configuration': self.configuration(resources=[{**resource, 'path': '../repo/AGENTS.md'}])}, 'normalized relative'),
            ('absolute path', {'configuration': self.configuration(resources=[{**resource, 'path': '/etc/passwd'}])}, 'normalized relative'),
            ('incomplete closure', {'configuration': self.configuration(resources=[self.resource('prompts/review.md')])}, 'incomplete resource closure'),
            ('undeclared prompt resource', {'configuration': mine(prompts=[prompt])}, 'undeclared resource'),
            ('unknown root', {'configuration': self.configuration(resources=[{**resource, 'root': 'elsewhere'}])}, 'unknown resource root'),
            ('legacy selector', {'invocation': local(tasks=['dk-workflows:dk-pr-fix'])}, 'qualified/legacy'),
            ('task options', {'invocation': local(tasks=[{'task': 'review', 'options': {'x': 1}}])}, 'task/required/instructions/skill'),
            ('stage in parallel group', {'invocation': local(tasks=[['review', {'stage': 'ci'}]])}, 'parallel group'),
            ('unsupported stage', {'invocation': local(tasks=[{'stage': 'deploy'}])}, 'unsupported managed stage'),
            ('parallel writers', {'invocation': local(tasks=[['address-feedback', 'sync-guidance']])}, 'parallel writing'),
            ('unknown adapter', {'invocation': local(tasks=['frobnicate'])}, 'unavailable selected adapter'),
            ('reviewer must review', {'invocation': local(reviewers=['describe-pr'])}, 'read-only review adapters'),
            ('empty reviewers', {'invocation': local(reviewers=[])}, 'explicit reviewers'),
            ('cycle hooks', {'invocation': local(before_cycle=['review'])}, 'cycle hooks'),
            ('unknown option', {'invocation': local(magic=True)}, 'unsupported option'),
            ('null option', {'invocation': local(tasks=None)}, 'null has no declared meaning'),
            ('string setting', {'invocation': local(settings={'tone': 'casual'})}, 'boolean/integer'),
            ('limit bound', {'invocation': local(limits={'review_cycles': 99})}, 'review_cycles'),
            ('writing reviewer', {'invocation': local(adapters={'review': {'assignment': 'x', 'kind': 'review', 'writes': True}})}, 'reviewers cannot write'),
            ('validator adapter', {'invocation': local(adapters={'v': {'assignment': 'x', 'definition': 'configuration-validator'}})}, 'reserved'),
            ('unknown role', {'invocation': local(adapters={'v': {'assignment': 'x', 'definition': 'root'}})}, 'admitted catalog'),
            ('undeclared skill ref', {'invocation': local(tasks=[{'task': 'review', 'skill': 'nope'}])}, 'undeclared supplied skill'),
            ('unknown prompt target', {'invocation': {'prompts': [{'id': 'p', 'slot': 'task', 'target': 'nope', 'text': 'x'}]}}, 'unknown adapter'),
            ('validator prompt target', {'invocation': {'prompts': [{'id': 'p', 'slot': 'task', 'target': 'configuration-validator', 'text': 'x'}]}}, 'configuration validator'),
            ('inline local link', {'invocation': {'prompts': [{'id': 'p', 'slot': 'task', 'text': 'See [x](../secret.md)'}]}}, 'declare a resource'),
            ('prompt slot', {'invocation': {'prompts': [{'id': 'p', 'slot': 'mystery', 'text': 'x'}]}}, 'unsupported prompt slot'),
            ('duplicate prompt id', {'invocation': {'prompts': [{'id': 'p', 'slot': 'task', 'text': 'x'}] * 2}}, 'duplicate prompts id'),
            ('unknown permission', {'configuration': mine(permissions={'deploy': True})}, 'unknown remote-write action'),
            ('path selector', {'configuration': self.configuration([{**self.scope('s', 'repository', 'github.com/owner/repo'),
                                                                      'selector': {'kind': 'repository', 'id': 'x', 'include': ['src/']}}])}, 'path selectors'),
            ('saved invocation scope', {'configuration': self.configuration([self.scope('s', 'invocation', 'x')])}, 'saved scopes'),
            ('duplicate scope', {'configuration': self.configuration([self.scope('s', 'personal', 'a'), self.scope('s', 'personal', 'b')])}, 'duplicate scope'),
            ('same precedence conflict', {'configuration': self.configuration([
                self.scope('a', 'personal', 'a', options={'turns': 6}), self.scope('b', 'personal', 'b', options={'turns': 7})])}, 'same precedence'),
            ('schema version', {'configuration': {**self.configuration(), 'schema_version': 2}}, 'unsupported schema version'),
            ('unknown config field', {'configuration': {**self.configuration(), 'extra': 1}}, 'unsupported field'),
            ('wrong scope type', {'configuration': self.configuration(['not-a-scope'])}, 'must be an object'),
            ('wrong types', {'configuration': self.configuration(resources=[{**resource, 'root': ['x']}])}, 'malformed input'),
            ('request url', {'request': {**self.request, 'pr': 'http://github.com/o/r/pull/1'}}, 'canonical HTTPS'),
            ('request extra', {'request': {**self.request, 'tasks': []}}, 'unsupported field'),
            ('empty instruction', {'request': {**self.request, 'instructions': ' '}}, 'nonempty'),
            ('unknown authorization', {'request': {**self.request, 'authorizations': {'deploy': {}}}}, 'unknown remote-write action'),
            ('placeholder image', {'deployment': {**self.deployment, 'execution': {'mode': 'container', 'image': 'x/y@sha256:' + '0' * 64}}}, 'real sha256'),
            ('unpinned image', {'deployment': {**self.deployment, 'execution': {'mode': 'container', 'image': 'x/y:latest'}}}, 'real sha256'),
            ('api authentication', {'deployment': {**self.deployment, 'agents': {'a': {'provider': 'p', 'authentication': {'mode': 'api-key'}}}}}, 'native provider authentication'),
            ('role digest', {'roles': {**self.roles, 'leaf': {**self.roles['leaf'], 'sha256': 'c' * 64}}}, 'role definition digest'),
            ('missing role', {'roles': {k: v for k, v in self.roles.items() if k != 'audience'}}, 'exactly'),
            ('validator role supplied', {'roles': {**self.roles, 'configuration-validator': self.roles['leaf']}}, 'bundled'),
            ('host-installed skill', {'invocation': {'skills': [{**self.skill(), 'host': 'claude'}]}}, 'host-installed'),
            ('skill digest', {'invocation': {'skills': [self.skill(sha256='d' * 64)]}}, 'skill content digest'),
            ('skill missing file', {'invocation': {'skills': [self.skill(files=self.skill()['files'][:1])]}}, 'declared files differ'),
            ('skill escaping dir', {'invocation': {'skills': [self.skill(path='../config')]}}, 'normalized relative'),
            ('skill entry', {'invocation': {'skills': [self.skill(entry='README.md')]}}, 'skill entry must be SKILL.md'),
        ]

    def test_invalid_inputs_are_rejected_by_the_rules(self):
        self.assertEqual(self.resolve()['preflight'], 'admitted')
        for name, changes, fragment in self.cases():
            with self.subTest(name=name):
                self.assertRejected(self.resolve(**changes), fragment)


class MarkdownRules(unittest.TestCase):
    def test_escaped_or_unbalanced_backticks_never_hide_a_link(self):
        for body in ('\\` [doc](secret.md) \\`', '` [doc](secret.md) ``', '`` [doc](secret.md) `',
                     '``` [doc](secret.md) ``'):
            with self.subTest(body=body):
                self.assertEqual(admission.link_targets(body), ['secret.md'])
        # Real spans, including ones holding shorter backtick runs, still hide their text.
        self.assertEqual(admission.link_targets('`[a](a.md)` `` b`[c](c.md)`d `` [e](e.md)'), ['e.md'])

    def test_links_across_line_ends_and_after_a_list_item_fence_are_found(self):
        for body in ('[doc](\nsecret.md)', '[doc](\n  <secret.md>\n  "Title")', '[doc]:\n  secret.md',
                     '- a\n  ```\n  code\ntext [doc](secret.md)\n',
                     # Without a list item the indented fence runs to its closer.
                     '  ```\ncode\n  ```\n[doc](secret.md)\n'):
            with self.subTest(body=body):
                self.assertIn('secret.md', admission.link_targets(body))
        self.assertEqual(admission.link_targets('```\n[a](a.md)\n```\n[b](\nb.md)\n'), ['b.md'])

    def test_a_blank_line_ends_a_link_title_or_definition(self):
        # A title cannot swallow the next paragraph's link, and a destination never follows a blank line.
        self.assertEqual(admission.link_targets('[a](a.md "x\n\n[b](secret.md) y")\n'), ['secret.md'])
        self.assertEqual(admission.link_targets('[Note]:\n\nSee the guide.\n'), [])
        self.assertEqual(admission.link_targets('[a](\n\nb.md)\n'), [])

    def test_nested_lists_footnotes_and_parentheses(self):
        self.assertEqual(admission.link_targets('- Rules:\n    - see [policy](policy.md)\n\n  continued [c](c.md)\n'),
                         ['policy.md', 'c.md'])
        self.assertEqual(admission.link_targets('Note[^1].\n\n[^1]: See the hidden notes.\n'), [])
        self.assertEqual(admission.link_targets('[x](a(b).md "t") [y](<z w.md>)'), ['a(b).md', 'z w.md'])
        # A backtick line with a backtick in its info string is a span, and a closer takes no info string.
        self.assertEqual(admission.link_targets('```code``` see [x](x.md)\n[y](y.md)\n'), ['x.md', 'y.md'])
        self.assertEqual(admission.link_targets('```\n[a](a.md)\n```python\n```\n[b](b.md)\n'), ['b.md'])
        self.assertEqual(admission.link_targets('~~~\n[a](a.md)\n~~~ \n[b](b.md)\n'), ['b.md'])


class JSONRules(unittest.TestCase):
    def test_contract_json_rejects_duplicates_and_nonfinite_numbers(self):
        for raw in ('{"a":1,"a":2}', '{"a":NaN}'):
            with self.subTest(raw=raw), self.assertRaises(admission.AdmissionError):
                admission.load_json(raw)
        self.assertEqual(admission.load_json(json.dumps({'a': 1})), {'a': 1})
        for raw in ('[' * 100000 + ']' * 100000, '{"x":' * 10000 + '0' + '}' * 10000):
            with self.subTest(kind=raw[0]), self.assertRaisesRegex(admission.AdmissionError, 'depth'):
                admission.load_json(raw)

    def test_json_depth_budget_counts_containers_without_counting_strings_or_width(self):
        with patch.object(admission, 'sys', SimpleNamespace(getrecursionlimit=lambda: 32)):
            for opening, closing in (('[', ']'), ('{"x":', '}')):
                for depth in (1, 32):
                    raw = opening * depth + '0' + closing * depth
                    for encoded in (raw, raw.encode('utf-16'), raw.encode('utf-32')):
                        self.assertEqual(admission.load_json(encoded), json.loads(raw))
                raw = opening * 33 + '0' + closing * 33
                for encoded in (raw, raw.encode('utf-16'), raw.encode('utf-32')):
                    with self.assertRaisesRegex(admission.AdmissionError, 'depth'):
                        admission.load_json(encoded)
        with patch.object(admission, 'sys', SimpleNamespace(getrecursionlimit=lambda: 1)):
            for value in ([], {}, [0] * 4096, '[' * 4096 + r'\"{}\\'):
                self.assertEqual(admission.load_json(json.dumps(value)), value)
            for raw in ('[[]]', '{"x":{}}'):
                with self.assertRaisesRegex(admission.AdmissionError, 'depth'):
                    admission.load_json(raw)

    def test_json_depth_uses_decoded_value_for_subclasses_and_mutable_input(self):
        deep = '[' * 33 + '0' + ']' * 33
        class MiscountingText(str):
            def count(self, *args):
                return 0
        class DecodingBytes(bytes):
            def decode(self, *args, **kwargs):
                return deep
        with patch.object(admission, 'sys', SimpleNamespace(getrecursionlimit=lambda: 32)):
            for raw in (MiscountingText(deep), DecodingBytes(b'0')):
                with self.assertRaisesRegex(admission.AdmissionError, 'depth'):
                    admission.load_json(raw)
            raw = bytearray(deep.encode())
            decode = json.loads
            def decode_then_mutate(*args, **kwargs):
                value = decode(*args, **kwargs)
                raw[:] = b'0'  # Change the caller's input after the decoder's snapshot.
                return value
            with patch.object(admission.json, 'loads', side_effect=decode_then_mutate):
                with self.assertRaisesRegex(admission.AdmissionError, 'depth'):
                    admission.load_json(raw)
            self.assertEqual(raw, b'0')

    def test_json_encodings_malformed_inputs_and_byte_bound_remain_strict(self):
        value = {'text': 'é [ ] { } " \\', 'nested': [{'id': 9007199254740993}]}
        raw = json.dumps(value, ensure_ascii=False)
        inputs = [('str', raw), ('bytearray', bytearray(raw.encode()))]
        inputs.extend((encoding, raw.encode(encoding)) for encoding in (
            'utf-8', 'utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be', 'utf-32', 'utf-32-le', 'utf-32-be'))
        for encoding, encoded in inputs:
            with self.subTest(encoding=encoding):
                self.assertEqual(admission.load_json(encoded), value)
        for invalid in ('{"x":Infinity}', '{"x":-Infinity}', '{} trailing', '{', b'\xff'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                admission.load_json(invalid)
        limit = admission.MAX_TEXT * 16
        self.assertEqual(len(admission.load_json('"' + 'x' * (limit - 2) + '"')), limit - 2)
        with self.assertRaisesRegex(admission.AdmissionError, 'byte bound'):
            admission.load_json('"' + 'x' * (limit - 1) + '"')
