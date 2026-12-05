"""Shared canonical preparation, compared with frozen pre-extraction outcomes."""
import copy
import errno
import shutil
from unittest.mock import patch

from cf_workflows import admission
from test_admission import Fixture as _Fixture

# Full prepared-object digests and exact errors measured on the frozen e64 source
# before production edits; the external implementation packet retains all bytes.
ORACLE = {'aliases': '87547e21b53d13fbba774009fdc726e7fbe85a22eaa258e14b4ab1de144ccde9',
 'complete': '1d7622d14a5b52802b095bf740d749f986e62da2d2ae5b2c2d0021853da64564',
 'default': '1e767a7f32dc6e22ddcb696b4a6c9a6977c5655e9e2d84b5832ef97a16db7031'}
ERRORS = {'inactive-skill': ['configuration.scopes[0].skills[0].path', 'missing skill directory'],
 'resource-closure': ['configuration.resources',
                      'incomplete resource closure: configuration:prompts/review.md references '
                      'undeclared prompts/policy.md'],
 'resource-digest': ['configuration.resources[0].sha256',
                     'resource digest mismatch: configuration:prompts/policy.md'],
 'resource-duplicate': ['configuration.resources[1]',
                        'duplicate resource configuration:prompts/policy.md'],
 'role-digest': ['roles.leaf.sha256', 'role definition digest mismatch'],
 'skill-digest': ['invocation.skills[0].sha256', 'skill content digest mismatch'],
 'skill-entry': ['invocation.skills[0].entry', 'the skill entry must be SKILL.md'],
 'skill-missing': ['invocation.skills[0].files',
                   'declared files differ from the skill directory: refs/rules.md'],
 'skill-model': ['invocation.skills[0].model',
                 'supplied skill model is a literal pinned model name']}


class Fixture(_Fixture):
    def arguments(self, kind='default'):
        result = {'request': self.request, 'configuration': None, 'invocation': None,
                  'deployment': self.deployment, 'roles': self.roles, 'roots': self.roots}
        if kind == 'complete':
            unused = self.skill(id='unused', arguments='Unused arguments stay legal.')
            inactive = self.scope('inactive', 'repository', 'github.com/owner/elsewhere',
                skills=[self.skill(), self.skill()], prompts=[{'id':'inactive','slot':'additional',
                'resource':'configuration:prompts/review.md'}])
            result.update(configuration=self.configuration([inactive],
                [self.resource('prompts/review.md'), self.resource('prompts/policy.md')]),
                invocation={'skills':[self.skill(model='gpt-5.4'), unused], 'options':{
                    'tasks':[{'stage':'reviews','reviewers':[{'task':'review','skill':'lint-skill'}]}],
                    'finalizers':[]}}, deployment=self.skill_deployment('codex-app-server'))
        if kind == 'aliases':
            (self.repo / 'guide.md').symlink_to('docs/guide.md')
            (self.repo / 'folder').symlink_to('docs', target_is_directory=True)
            self.write(self.repo, 'AGENTS.md', 'Read [guide](guide.md), [folder](folder/), [docs](docs/).\n')
        return copy.deepcopy(result)

    def captured(self, kind='default'):
        arguments = self.arguments(kind)
        return arguments, admission._prepare_with_facts(**arguments)

    def replay(self, arguments, facts):
        return admission._prepare_from_facts(**{key:value for key,value in arguments.items() if key != 'roots'},
            root_facts=facts['roots'], facts=facts)

    def error_cases(self):
        resource = self.resource('prompts/policy.md')
        role = admission.ADMITTED_ROLES[0]
        return {
            'resource-digest': {'configuration':self.configuration(resources=[{**resource,'sha256':'b'*64}])},
            'resource-duplicate': {'configuration':self.configuration(resources=[resource,resource])},
            'resource-closure': {'configuration':self.configuration(resources=[self.resource('prompts/review.md')])},
            'skill-missing': {'invocation':{'skills':[self.skill(files=self.skill()['files'][:1])]}},
            'skill-entry': {'invocation':{'skills':[self.skill(entry='OTHER.md')]}},
            'skill-digest': {'invocation':{'skills':[self.skill(sha256='d'*64)]}},
            'skill-model': {'invocation':{'skills':[self.skill(model='${{ bad }}')]}},
            'role-digest': {'roles':{**self.roles,role:{**self.roles[role],'sha256':'b'*64}}},
            'inactive-skill': {'configuration':self.configuration([
                self.scope('inactive','repository','github.com/owner/elsewhere',skills=[self.skill(path='missing')])])},
        }


class CanonicalEquivalence(Fixture):
    def test_entire_preparation_matches_frozen_old_source_and_pure_replay(self):
        for kind in ('default','complete','aliases'):
            with self.subTest(kind=kind):
                arguments, captured = self.captured(kind)
                self.assertEqual(set(captured), {'prepared','facts'})
                self.assertEqual(admission.preparation_digest(captured['prepared']), ORACLE[kind])
                self.assertEqual(captured['prepared'], self.replay(arguments, captured['facts']))
                self.assertEqual(admission._prepare(**arguments), captured['prepared'])
                public = admission.prepare(**arguments)
                self.assertEqual(public['prepared'], captured['prepared'])

    def test_original_exact_refusals_and_order_are_preserved(self):
        for name, changes in self.error_cases().items():
            with self.subTest(name=name):
                args = self.arguments(); args.update(changes)
                with self.assertRaises(admission.AdmissionError) as error:
                    admission._prepare_with_facts(**args)
                self.assertEqual((error.exception.path,error.exception.message), tuple(ERRORS[name]))
                self.assertEqual(admission.prepare(**args)['error'],
                                 {'path':ERRORS[name][0],'message':ERRORS[name][1]})
        resource = self.resource('prompts/policy.md')
        args = self.arguments(); args['configuration'] = self.configuration(resources=[resource,resource])
        actual = admission.read_file; reads = []
        def read(root, rel, path, *rest):
            reads.append((rel,path)); return actual(root,rel,path,*rest)
        with patch.object(admission,'read_file',side_effect=read), self.assertRaises(admission.AdmissionError):
            admission._prepare_with_facts(**args)
        self.assertEqual(sum(rel=='prompts/policy.md' for rel,_ in reads), 1)

    def test_complete_facts_include_unused_inactive_and_guidance_directory_inputs(self):
        (self.skills_root / 'lint/empty').mkdir()
        _, captured = self.captured('complete'); facts = captured['facts']
        self.assertEqual([item['active'] for item in facts['skills']], [True,True,False,False])
        self.assertEqual([item['path_ref'] for item in facts['skills']], ['invocation.skills[0]',
            'invocation.skills[1]','configuration.scopes[0].skills[0]','configuration.scopes[0].skills[1]'])
        self.assertTrue(all(any(visit['path']=='empty' for visit in item['walk']) for item in facts['skills']))
        self.assertEqual(len(facts['resources']), 2)
        self.assertEqual([item['path'] for item in facts['guidance']['starts']], list(admission.GUIDANCE))
        self.assertTrue(any(item['kind']=='directory' for item in facts['guidance']['closure']))
        self.assertEqual(set(captured['prepared']['skills']), {'lint-skill','unused'})

    def test_original_entry_reread_detects_source_change(self):
        arguments = self.arguments('complete'); actual = admission.read_file; reads = []
        def mutate(root,rel,path,*rest):
            value = actual(root,rel,path,*rest)
            if rel == 'SKILL.md':
                reads.append(rel)
                if len(reads)==1: (root / rel).write_bytes(value + b'Changed after read.\n')
            return value
        with patch.object(admission,'read_file',side_effect=mutate), self.assertRaisesRegex(
                admission.AdmissionError,'skill file digest mismatch: SKILL.md'):
            admission._prepare_with_facts(**arguments)
        self.assertEqual(len(reads), 2)

    def test_original_accepted_topology_races_replay_exact_observations(self):
        # Both digests were measured on frozen old source under Python 3.11/3.13.
        expected = 'f6389d6d98313ff0b53b4d6d57f3e26df3a28d332dd8dda178188d5c54f1fe19'
        for case in ('base-once-ENOENT','vanished-empty-directory'):
            target = self.skills_root / ('lint' if case=='base-once-ENOENT' else 'lint/empty')
            if case=='vanished-empty-directory': target.mkdir()
            actual_stat, actual_lstat = admission.os.stat, admission.os.lstat
            calls = []
            def observe(path):
                if admission.Path(path)==target and not calls:
                    calls.append(path)
                    if case=='vanished-empty-directory': target.rmdir()
                    raise FileNotFoundError(errno.ENOENT,'injected source disappearance',str(path))
            def raced_stat(path,*args,**kwargs):
                if kwargs.get('follow_symlinks') is False: observe(path)
                return actual_stat(path,*args,**kwargs)
            def raced_lstat(path,*args,**kwargs):
                observe(path)
                return actual_lstat(path,*args,**kwargs)
            with self.subTest(case=case), patch.object(admission.os,'stat',new=raced_stat), \
                    patch.object(admission.os,'lstat',new=raced_lstat):
                result,facts = admission._skill_with_facts(self.skill(),self.roots,'invocation.skills[0]')
            self.assertEqual(len(calls),1)
            self.assertEqual(admission.digest(result),expected)
            self.assertEqual(admission._checked_skill(self.skill(),self.roots,facts,'invocation.skills[0]'),result)
            self.assertNotIn('source_mode',facts['base_chain'][0])
            self.assertEqual(facts['skipped_directories'],['empty'] if case=='vanished-empty-directory' else [])


class CanonicalFacts(Fixture):
    def test_replay_reads_no_original_paths_or_bootstrap(self):
        arguments,captured = self.captured('complete')
        for root in self.roots.values(): shutil.rmtree(root)
        with patch.object(admission,'read_file',side_effect=AssertionError('filesystem read')), \
             patch.object(admission.os,'walk',side_effect=AssertionError('filesystem walk')), \
             patch.object(admission,'inside',side_effect=AssertionError('filesystem resolution')):
            self.assertEqual(self.replay(arguments,captured['facts']), captured['prepared'])

    def test_missing_extra_reordered_and_corrupt_facts_refuse(self):
        arguments,captured = self.captured('complete')
        original = captured['facts']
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
        arguments,captured = self.captured('aliases'); original=captured['facts']
        self.assertEqual(captured['prepared'],self.replay(arguments,original))
        self.assertEqual(captured['prepared']['guidance']['symlinks'], {'folder':'docs','guide.md':'docs/guide.md'})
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

    def test_bootstrap_asset_has_no_invented_source_mode_or_fallback(self):
        arguments = self.arguments('complete'); content = admission.bootstrap_bytes(); calls = []
        def asset(name):
            calls.append(name); return content
        captured = admission._prepare_with_facts(**arguments, read_asset=asset)
        self.assertEqual(calls, ['bootstrap/configuration-validator.toml'])
        self.assertIsNone(captured['facts']['bootstrap']['read']['source_mode'])
        self.assertEqual(self.replay(arguments,captured['facts']), captured['prepared'])
        facts = copy.deepcopy(captured['facts']); facts['roles'][0]['read']['source_mode'] = None
        with self.assertRaises(admission.AdmissionError): self.replay(arguments,facts)
        disk = admission._prepare_with_facts(**arguments)
        disk['facts']['bootstrap']['read']['source_mode'] = None
        with self.assertRaises(admission.AdmissionError): self.replay(arguments,disk['facts'])
        def missing(_): raise KeyError('missing original asset')
        with self.assertRaisesRegex(admission.AdmissionError,'cannot read declared asset'):
            admission._prepare_with_facts(**arguments,read_asset=missing)

    def test_read_observation_is_owned_exact_and_reset_on_failure(self):
        self.assertIsNone(admission._READ_OBSERVATION.get())
        actual = admission.read_file
        with patch.object(admission,'read_file',return_value=b'unobserved'), self.assertRaisesRegex(
                admission.AdmissionError,'read observation differs'):
            admission._read_fact(self.repo,'AGENTS.md','guidance')
        self.assertIsNone(admission._READ_OBSERVATION.get())
        fact = admission._read_fact(self.repo,'AGENTS.md','guidance')
        self.assertEqual(fact['bytes'],actual(self.repo,'AGENTS.md','guidance'))
        token = admission._READ_OBSERVATION.set([])
        try:
            with self.assertRaisesRegex(admission.AdmissionError,'nested preparation read observation'):
                admission._read_fact(self.repo,'AGENTS.md','guidance')
            self.assertEqual(admission._READ_OBSERVATION.get(), [])
        finally: admission._READ_OBSERVATION.reset(token)
        self.assertIsNone(admission._READ_OBSERVATION.get())

    def test_public_api_does_not_accept_facts_or_alternate_source_reader(self):
        arguments,captured = self.captured()
        for key,value in [('facts',captured['facts']),('reader',lambda *_:b'')]:
            with self.subTest(key=key),self.assertRaises(TypeError): admission.prepare(**arguments,**{key:value})
