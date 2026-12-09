"""Captured-fact replay and reducers on literal observations, without capture I/O."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission


BOOTSTRAP = b'name = "cf-workflows-configuration-validator"\ndescription = "Assess one structurally admitted configuration proposal."\ndeveloper_instructions = """\nAssess only the admission input in the typed assignment: the exact original\nrequest, configured requirements and prohibitions, effective permissions,\ncapability bindings, custom prompts and the declared files of supplied skills.\nRead those inputs; never run a supplied skill, start another session, edit files,\ncommit, push, publish or merge. You cannot grant authority, enable a capability\nor waive a requirement or prohibition.\n\nGive a verdict for the inputs listed as subjects. Inputs listed as accepted were\naccepted earlier against the same request, policy, guidance and capabilities;\ntreat them as context and report any conflict between them and a subject.\n\nReturn one verdict: accepted, needs_clarification, rejected or blocked. Name the\nconcrete configuration paths and conflicting sources for every contradiction or\nuncertainty. This definition is fixed and bundled; it is admitted structurally\nand is never itself the subject of a semantic assessment.\n"""\n'
SKILL = b'---\nname: lint\ndescription: Lint the change.\n---\nUse [rules](refs/rules.md).\n'


def read_fact(path, content, mode=0o644):
    return {'path': path, 'source_mode': mode, 'bytes': content}


def file_fact(path, content):
    return {'path': path, 'kind': 'file', 'read': read_fact(path, content)}


def fact_values(aliases=False):
    roles, role_facts = {}, []
    for name in admission.ADMITTED_ROLES:
        content = f'name: "{name}"\ndescription: "Fixture role"\ninstructions: "Follow the assignment."\n'.encode()
        roles[name] = {'root': 'roles', 'path': name + '.yaml', 'sha256': hashlib.sha256(content).hexdigest()}
        role_facts.append({'name': name, 'root': 'roles', 'path': name + '.yaml', 'read': read_fact(name + '.yaml', content)})
    skill_files = {'SKILL.md': hashlib.sha256(SKILL).hexdigest(), 'refs/rules.md': hashlib.sha256(b'Rule one.\n').hexdigest()}
    skill = dict(id='lint-skill', name='lint', root='skills', path='lint', sha256=admission.skill_digest(skill_files),
                 files=[{'path': path, 'sha256': value} for path, value in sorted(skill_files.items())])
    skill_fact = dict(root='skills', base='lint',
        base_chain=[{'path': 'lint', 'exists': True, 'missing_symlink': None, 'symlink': False}], base_is_directory=True,
        walk=[{'path': '.', 'subdirs': ['refs'], 'files': ['SKILL.md'],
               'kinds': {'refs': 'directory', 'SKILL.md': 'file'}, 'symlinks': {'refs': False, 'SKILL.md': False}},
              {'path': 'refs', 'subdirs': [], 'files': ['rules.md'], 'kinds': {'rules.md': 'file'}, 'symlinks': {'rules.md': False}}],
        skipped_directories=[], closure=[file_fact('SKILL.md', SKILL), file_fact('refs/rules.md', b'Rule one.\n')],
        reads=[read_fact('SKILL.md', SKILL)])
    resource_content = {'prompts/review.md': b'Focus on [policy](policy.md).\n', 'prompts/policy.md': b'Never weaken tests.\n'}
    resources = [dict(root='configuration', path=path, sha256=hashlib.sha256(raw).hexdigest(), purpose='prompt', owner='user')
                 for path, raw in resource_content.items()]
    resource_facts = [dict(index=i, root='configuration', path=r['path'], read=read_fact(r['path'], resource_content[r['path']]))
                      for i, r in enumerate(resources)]
    inactive = dict(id='inactive', selector={'kind': 'repository', 'id': 'github.com/owner/elsewhere'},
        options={}, permissions={}, preferences=[], skills=[copy.deepcopy(skill), copy.deepcopy(skill)],
        prompts=[{'id': 'inactive', 'slot': 'additional', 'resource': 'configuration:prompts/review.md'}])
    configuration = dict(schema_version=1, kind='configuration', suite='cf-workflows', revision='rev-1', scopes=[inactive], resources=resources,
        admission={'structural': 'pending', 'semantic': None, 'request_id': None, 'context_digest': None,
                   'resource_digest': None, 'capability_digest': None, 'evidence_refs': []})
    selected, unused = {**skill, 'model': 'gpt-5.4'}, {**skill, 'id': 'unused', 'arguments': 'Unused arguments stay legal.'}
    invocation = {'skills': [selected, unused], 'options': {'tasks': [{'stage': 'reviews', 'reviewers': [{'task': 'review', 'skill': 'lint-skill'}]}], 'finalizers': []}}
    roots = [{'name': name, 'path': '/unit/' + name, 'kind': 'directory'} for name in ('repository', 'configuration', 'roles', 'skills')]
    guidance = {'starts': [{'path': path, 'present': path == 'AGENTS.md'} for path in admission.GUIDANCE],
        'closure': [file_fact('AGENTS.md', b'Read [the guide](docs/guide.md) and [docs](docs/).\n'),
                    {'path': 'docs', 'kind': 'directory'},
                    file_fact('docs/guide.md', b'Run tests. See [site](https://example.com).\n')]}
    if aliases:
        guidance['closure'] = [file_fact('AGENTS.md', b'Read [guide](guide.md), [folder](folder/), [docs](docs/).\n'),
            {'path': 'docs', 'kind': 'directory'}, {'path': 'folder', 'kind': 'alias', 'resolved': 'docs'},
            {'path': 'docs', 'kind': 'directory'}, {'path': 'guide.md', 'kind': 'alias', 'resolved': 'docs/guide.md'},
            file_fact('docs/guide.md', b'Run tests. See [site](https://example.com).\n')]
    facts = dict(roots=roots, roles=role_facts, resources=resource_facts, skills=[], guidance=guidance,
        bootstrap={'asset': 'bootstrap/configuration-validator.toml', 'source': 'asset',
                   'read': read_fact('bootstrap/configuration-validator.toml', BOOTSTRAP, None)})
    for path, source, active, record in [('invocation.skills[0]', 'invocation:invocation', True, selected),
            ('invocation.skills[1]', 'invocation:invocation', True, unused),
            ('configuration.scopes[0].skills[0]', 'repository:inactive', False, skill),
            ('configuration.scopes[0].skills[1]', 'repository:inactive', False, skill)]:
        facts['skills'].append(dict(path_ref=path, source=source, active=active, raw_digest=admission.digest(record), **copy.deepcopy(skill_fact)))
    arguments = dict(request={'pr': 'https://github.com/Owner/Repo/pull/7',
        'instructions': '  Fix the flaky test exactly as discussed.\n', 'authorizations': {}},
        configuration=configuration, invocation=invocation, roles=roles,
        deployment={'controller': {'run-timeout': '2h'},
            'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
            'agents': {'task': {'provider': 'codex-app-server', 'execution': {'mode': 'local'}}}})
    return arguments, facts


class CaptureFactRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('capture fact unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.arguments, self.facts = fact_values()

    def replay(self, arguments, facts):
        return admission._prepare_from_facts(**arguments, root_facts=facts['roots'], facts=facts)

    def test_literal_complete_replay_runs_real_compiler_and_all_fact_reducers(self):
        original = copy.deepcopy(self.facts)
        prepared = self.replay(self.arguments, self.facts)
        self.assertEqual(admission.preparation_digest(prepared), '1d7622d14a5b52802b095bf740d749f986e62da2d2ae5b2c2d0021853da64564')
        self.assertEqual(set(prepared['skills']), {'lint-skill', 'unused'})
        self.assertEqual(prepared['profiles'], {'task': {admission.CODEX_SKILL_PROFILE}})
        self.assertEqual(prepared['guidance']['symlinks'], {})
        self.assertEqual(self.facts, original)
        self.assertEqual(prepared, self.replay(copy.deepcopy(self.arguments), copy.deepcopy(self.facts)))

    def test_missing_extra_reordered_and_corrupt_facts_refuse(self):
        arguments, original = self.arguments, self.facts
        def cases():
            facts=copy.deepcopy(original);facts['foreign']=[];yield facts
            facts=copy.deepcopy(original);facts['skills'].pop();yield facts
            facts=copy.deepcopy(original);facts['roles'].reverse();yield facts
            facts=copy.deepcopy(original);facts['resources'][0]['read']['bytes']+=b'changed';yield facts
            facts=copy.deepcopy(original);facts['guidance']['starts'][0]['present']=1;yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['walk'][0]['files'].append('unlisted');yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['closure'].append(copy.deepcopy(facts['skills'][0]['closure'][0]));yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['base_chain'][0]['symlink']=True;yield facts
            facts=copy.deepcopy(original);facts['roles'][0]['read']['source_mode']=True;yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['walk'][0]['files'].append([]);yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['closure'][0]['kind']=[];yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['skipped_directories']=['unvisited'];yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['walk'].append(copy.deepcopy(facts['skills'][0]['walk'][0]));yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['base_chain'][0]['exists']=1;yield facts
            facts=copy.deepcopy(original);facts['skills'][0]['base_is_directory']=1;yield facts
        for number,facts in enumerate(cases()):
            with self.subTest(number=number), self.assertRaises(admission.AdmissionError): self.replay(arguments,facts)

    def test_closure_alias_directory_order_and_bounds_use_shared_reducer(self):
        arguments, original = fact_values(aliases=True)
        self.assertEqual(self.replay(arguments, original)['guidance']['symlinks'], {'folder':'docs','guide.md':'docs/guide.md'})
        for change in ('order','missing','alias','start','kind'):
            facts=copy.deepcopy(original); closure=facts['guidance']['closure']
            if change=='order':closure.reverse()
            elif change=='missing':closure.pop()
            elif change=='alias':next(item for item in closure if item['kind']=='alias')['resolved']='../outside'
            elif change=='start':facts['guidance']['starts'].pop()
            else:closure[0]['kind']='unknown'
            with self.subTest(change=change),self.assertRaises(admission.AdmissionError): self.replay(arguments,facts)
        with patch.object(admission,'MAX_CLOSURE',1),self.assertRaisesRegex(admission.AdmissionError,'closure exceeds bound'):
            self.replay(arguments,original)

    def test_original_exact_resource_role_and_skill_refusals_are_preserved(self):
        resources = self.arguments['configuration']['resources']
        resource_facts = self.facts['resources']
        roles = self.arguments['roles']
        skill = self.arguments['invocation']['skills'][0]
        skill_facts = {key: value for key, value in self.facts['skills'][0].items()
                       if key not in ('path_ref', 'source', 'active', 'raw_digest')}
        roots = admission._root_names(self.facts['roots'])
        checks = [
            ('configuration.resources[0].sha256', 'resource digest mismatch: configuration:prompts/policy.md',
             lambda: admission._checked_resources([{**resources[1], 'sha256': 'b' * 64}], roots,
                        [{**resource_facts[1], 'index': 0}], 'configuration.resources')),
            ('configuration.resources[1]', 'duplicate resource configuration:prompts/policy.md',
             lambda: admission._checked_resources([resources[1], resources[1]], roots,
                        [{**resource_facts[1], 'index': i} for i in range(2)], 'configuration.resources')),
            ('configuration.resources', 'incomplete resource closure: configuration:prompts/review.md references undeclared prompts/policy.md',
             lambda: admission._checked_resources(resources[:1], roots, resource_facts[:1], 'configuration.resources')),
            ('roles.leaf.sha256', 'role definition digest mismatch',
             lambda: admission._checked_roles({**roles, 'leaf': {**roles['leaf'], 'sha256': 'b' * 64}}, roots, self.facts['roles'], 'roles')),
        ]
        for changed, path, message in [
                ({'files': skill['files'][:1]}, 'files', 'declared files differ from the skill directory: refs/rules.md'),
                ({'entry': 'OTHER.md'}, 'entry', 'the skill entry must be SKILL.md'),
                ({'sha256': 'd' * 64}, 'sha256', 'skill content digest mismatch'),
                ({'model': '${{ bad }}'}, 'model', 'supplied skill model is a literal pinned model name')]:
            checks.append(('invocation.skills[0].' + path, message,
                lambda changed=changed: admission._checked_skill({**skill, **changed}, roots, skill_facts, 'invocation.skills[0]')))
        for path, message, check in checks:
            with self.subTest(path=path):
                with self.assertRaises(admission.AdmissionError) as error: check()
                self.assertEqual((error.exception.path, error.exception.message), (path, message))

    def test_bootstrap_asset_and_file_modes_are_distinct_and_content_pin_is_checked(self):
        asset = self.facts['bootstrap']
        expected = admission._checked_bootstrap(asset)
        file = copy.deepcopy(asset)
        file['source'] = 'file'
        file['read']['source_mode'] = 0o644
        self.assertEqual(admission._checked_bootstrap(file), expected)
        wrong_asset_mode, wrong_file_mode = copy.deepcopy(asset), copy.deepcopy(file)
        wrong_asset_mode['read']['source_mode'] = 0o644
        wrong_file_mode['read']['source_mode'] = None
        for fact in (wrong_asset_mode, wrong_file_mode):
            with self.subTest(fact=fact), self.assertRaises(admission.AdmissionError): admission._checked_bootstrap(fact)
        corrupted = copy.deepcopy(asset)
        corrupted['read']['bytes'] += b'Changed\n'
        with self.assertRaisesRegex(admission.AdmissionError, 'differs from its pin'):
            admission._checked_bootstrap(corrupted)
        role = copy.deepcopy(self.facts['roles'][0]['read'])
        role['source_mode'] = None
        with self.assertRaises(admission.AdmissionError): admission._read_value(role, role['path'], 'roles')

    def test_read_observation_is_owned_exact_and_reset_on_failure(self):
        root = Path('/unit/repository')
        self.assertIsNone(admission._READ_OBSERVATION.get())
        def observed(root, rel, path):
            admission._READ_OBSERVATION.get().append((root, rel, path, 0o644, b'original'))
            return b'original'
        with patch.object(admission, 'read_file', side_effect=observed) as reader:
            self.assertEqual(admission._read_fact(root, 'AGENTS.md', 'guidance'), read_fact('AGENTS.md', b'original'))
            reader.assert_called_once_with(root, 'AGENTS.md', 'guidance')
        for case in ('missing', 'different-root', 'different-bytes', 'duplicate', 'exception'):
            def invalid(root, rel, path):
                if case == 'exception': raise OSError('read failed')
                observation = (Path('/other') if case == 'different-root' else root, rel, path, 0o644,
                               b'changed' if case == 'different-bytes' else b'original')
                if case != 'missing': admission._READ_OBSERVATION.get().append(observation)
                if case == 'duplicate': admission._READ_OBSERVATION.get().append(observation)
                return b'original'
            with self.subTest(case=case), patch.object(admission, 'read_file', side_effect=invalid):
                with self.assertRaises((admission.AdmissionError, OSError)):
                    admission._read_fact(root, 'AGENTS.md', 'guidance')
                self.assertIsNone(admission._READ_OBSERVATION.get())
        token = admission._READ_OBSERVATION.set([])
        try:
            with patch.object(admission, 'read_file') as reader:
                with self.assertRaisesRegex(admission.AdmissionError, 'nested preparation read observation'):
                    admission._read_fact(root, 'AGENTS.md', 'guidance')
                reader.assert_not_called()
                self.assertEqual(admission._READ_OBSERVATION.get(), [])
        finally:
            admission._READ_OBSERVATION.reset(token)
        self.assertIsNone(admission._READ_OBSERVATION.get())

    def test_public_api_does_not_accept_facts_or_alternate_source_reader(self):
        for key, value in [('facts', self.facts), ('reader', lambda *_: b'')]:
            with self.subTest(key=key), self.assertRaises(TypeError): admission.prepare(**self.arguments, roots={}, **{key: value})
