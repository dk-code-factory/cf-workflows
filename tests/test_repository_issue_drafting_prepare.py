"""Repository issue compiler prerequisite; genuine Git/artifacts/owner, no sessions."""
import copy
from pathlib import Path
from unittest.mock import patch

import yaml

from test_dk_pr_review_findings import Fixture, git
from test_repository_drafting_prepare import RepositoryCompiler
from cf_workflows import admission, recovery
import action
from prfix import app, repository_drafting
from prfix.core import Ledger, artifact, digest, ledger_path, read_artifact, state_directory

PROJECT = Path(__file__).resolve().parents[1] / 'cf_workflows/workflows/dk-pr-fix'


class RepositoryIssueCompiler(Fixture):
    changes = RepositoryCompiler.changes
    snapshot = RepositoryCompiler.snapshot
    call = RepositoryCompiler.call

    def request(self, **changes):
        return {'repository': 'github.com/owner/repo',
                'instructions': 'Draft an issue asking for the missing test.', **changes}

    def controls(self):
        wrapper = yaml.safe_load((PROJECT/'workflows/issue.yml').read_bytes())
        declared = wrapper['on']['workflow_call']['inputs']
        result = {}
        for key, value in wrapper['jobs']['drafting']['with'].items():
            if key != 'request':
                result[key] = copy.deepcopy(declared[key]['default']) if value == '${{ inputs.'+key+' }}' else value
        result['settings'] = {'drafting': {'dk-issue': {'template': '.github/issue_template.md'}}}
        return result

    def template(self):
        path = self.root/'.github/issue_template.md'
        path.parent.mkdir(exist_ok=True)
        path.write_text('## Problem\n\n## Expected behavior\n')
        return path

    def prepared(self, run='repository_issue_original'):
        self.template()
        result = self.call(self.snapshot(self.request(logical_run=run)))['result']
        return result, read_artifact(self.root, result['output']['plan'])

    def test_original_issue_preset_compiles_a_repository_target_with_one_original_owner(self):
        self.changes()
        self.template()
        before = git(self.root, 'status', '--porcelain=v1')
        result, plan = self.prepared()
        self.assertIsNone(plan['pr'])
        self.assertEqual(plan['target']['entry'], 'dk-issue')
        self.assertEqual(plan['target']['request'], self.request(logical_run=plan['logical_run']))
        self.assertEqual([stage['kind'] for stage in plan['stages']], ['tasks', 'publication'])
        self.assertEqual([(task['skill'],task['writes']) for task in plan['tasks']], [('draft-issue',False)])
        self.assertEqual(plan['authorizations'], {})
        self.assertFalse(any(plan['options']['permissions'].values()))
        context = plan['snapshot']['drafting']
        self.assertEqual(context['entry'], 'dk-issue')
        self.assertEqual(context['evidence']['templates'][0]['path'], '.github/issue_template.md')
        self.assertEqual(context['evidence']['references'], [])
        self.assertIsNone(context['evidence']['current'])
        self.assertFalse(context['publication'])
        self.assertEqual(repository_drafting.ISSUE_ADAPTER, digest(admission.BUNDLED_ADAPTERS['draft-issue']))
        self.assertEqual(context['evidence']['metadata'], {
            'labels': {'value': [], 'source': 'configuration'},
            'assignees': {'value': [], 'source': 'configuration'}})
        changes = plan['snapshot']['repository_changes']
        self.assertEqual(changes['content'], plan['snapshot']['local_tree'])
        self.assertTrue(changes['raw']['untracked'])
        self.assertEqual(git(self.root, 'status', '--porcelain=v1'), before)
        with Ledger(self.root,plan['logical_run'],None,read_only=True) as ledger:
            rows = ledger.db.execute('SELECT kind,input,result FROM operations').fetchall()
            self.assertEqual([tuple(row) for row in rows],
                [('drafting_prepare_binding',plan['fingerprint'],result['output']['plan'])])
            for table in ('claims','submissions','accepted_reports','publication_intents','groups','reservations'):
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_replay_preserves_owner_stale_templates_refuse_and_publication_writes_remain_held(self):
        result, plan = self.prepared()
        reference = result['output']['plan']
        request = self.snapshot(self.request(logical_run=plan['logical_run']))
        self.assertEqual(self.call(request)['result'],result)
        with self.assertRaisesRegex(ValueError,'another drafting plan'):
            self.call(request,RepositoryCompiler.controls(self),key='foreign-entry')
        injured = copy.deepcopy(plan)
        injured['options']['permissions']['create_issue'] = 0
        injured['fingerprint'] = digest({k:v for k,v in injured.items() if k != 'fingerprint'})
        with self.assertRaisesRegex(ValueError,'repository issue drafting preset'):
            app.load_plan(self.root,artifact(self.root,injured))
        # Typed recovery admits the original preparation without execution authority.
        database = ledger_path(state_directory(self.root),plan['logical_run'])
        self.assertEqual(recovery.check_store(database,'run'),3)
        for phase in ('bindings','execute','validate_checkpoint','reconcile'):
            for operation in ('publication_prepare','publication_execute','publication_record','publication_recover'):
                envelope = {'protocol':'action-v1','phase':phase,'input':{'plan':reference},
                    'context':{'operation_key':'held','execution_fingerprint':'exec-repository'}}
                with self.subTest(phase=phase,operation=operation), patch.object(action,'Ledger',
                        side_effect=AssertionError('issue execution must hold before Ledger')):
                    with self.assertRaisesRegex(ValueError,'closed repository drafting lifecycle'):
                        action.handle(operation,envelope,self.root)
        template = self.root/'.github/issue_template.md'
        template.write_text(template.read_text()+'Changed original template\n')
        for phase in ('bindings','execute','validate_checkpoint','reconcile'):
            with self.subTest(phase=phase),self.assertRaisesRegex(ValueError,'local drafting inputs changed'):
                self.call(request,phase=phase)
        with Ledger(self.root,plan['logical_run'],None,read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM operations').fetchone()[0],1)

    def test_clean_repository_issue_drafting_does_not_require_a_local_diff(self):
        self.template()
        git(self.root,'add','.github/issue_template.md')
        git(self.root,'commit','-m','Retain original issue template')
        self.assertEqual(git(self.root,'status','--porcelain=v1'),'')
        _, plan = self.prepared(run='clean_repository_issue')
        self.assertEqual(plan['snapshot']['paths'],[])
        self.assertEqual(plan['snapshot']['repository_changes']['raw']['untracked'],[])
        self.assertEqual(plan['snapshot']['head'],git(self.root,'rev-parse','HEAD'))
        self.assertIsNone(plan['pr'])
        self.assertEqual(git(self.root,'status','--porcelain=v1'),'')

    def test_remote_metadata_update_authority_and_entry_substitution_refuse_before_new_owner(self):
        self.template()
        request = self.snapshot(self.request(logical_run='refused_repository_issue'))
        original = self.controls()
        cases = [
            {**original,'permissions':{'create_issue':True}},
            {**original,'permissions':{'create_issue':0}},
            {**original,'prompts':[{'text':'custom'}]},
            {**original,'settings':{'drafting':{'dk-issue':{'labels':['bug']}}}},
            {**original,'settings':{'drafting':{'dk-issue':{'metadata':{'assignees':['owner']}}}}},
            {**original,'settings':{'drafting':{'dk-issue':{'issue':17}}}},
            {**original,'entry':'dk-pr-description'},
            {**original,'tasks':[{'task':'draft-issue','instructions':'replacement'},{'stage':'publication'}]},
            {**original,'adapters':{'draft-issue':{**original['adapters']['draft-issue'],'history':0}}},
            {**original,'adapters':{'draft-issue':{**original['adapters']['draft-issue'],'assignment':'replacement'}}},
        ]
        for controls in cases:
            with self.subTest(controls=controls),self.assertRaises(ValueError):
                self.call(request,controls)
        with self.assertRaises(ValueError):repository_drafting.target(self.request(),entry='dk-pr-description')
        self.assertFalse(ledger_path(state_directory(self.root),'refused_repository_issue').exists())
