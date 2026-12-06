"""G2-A genuine source/admission/capture; only low-level engine reports are SCRIPTED.

No generated host, workflow/controller/native/provider execution or SQL occurs.
"""
import copy
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import yaml

from test_installed_main_adapter import MainCase, MainEngine
from cf_workflows import (admission, derived_package, dk_pr_fix, drafting, installed_dispatch,
    installed_plans, installed_semantics, installed_workflows, package)

ENTRY = 'dk-commit-message'
WORKFLOW = 'workflows/commit-message.yml'


class RepositoryEngine(MainEngine):
    """Finite SCRIPTED pure ports; every execution or legacy capability port refuses."""
    def __init__(self, case):
        super().__init__(case)
        self.pure_mutation = None
        self.seen = []

    def package_identity(self, *, root):
        raw = (Path(root) / 'plugin.yaml').read_bytes()
        descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        selected = next(x for x in descriptor['skills'] if x['name'] == ENTRY)
        return {**super().package_identity(root=root), 'skill': ENTRY, 'workflow': selected['workflow']}

    def inspect_workflow_pure_v1(self, *, workflow):
        self.seen.append(copy.deepcopy(workflow))
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for boundary in value['boundaries']:
            boundary['coordinate'] = boundary['coordinate'].replace('workflows/main.yml/', WORKFLOW + '/', 1)
        value['identity'] = admission.digest({k: v for k, v in value.items() if k != 'identity'})
        if self.pure_mutation:
            self.pure_mutation(value)
        return value

    def inspect_plan_pure_v1(self, *, session):
        return self.inspect_workflow_pure_v1(workflow={'intent': session['intent']})

    def capabilities(self):
        raise AssertionError('legacy capabilities forbidden')

    def inspect_workflow(self, **kw):
        raise AssertionError('configured engine forbidden in admission-only piece')

    def start_workflow(self, **kw):
        raise AssertionError('target start forbidden')

    def native_session(self, **kw):
        raise AssertionError('native session forbidden')


class PublicRepositoryCapture(MainCase):
    def setUp(self):
        super().setUp()
        self.pr_context = copy.deepcopy(self.context)
        subprocess.run(['git', '-C', str(self.repo), 'add', '.'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Fixture', '-c',
                        'user.email=fixture@example.test', 'commit', '-qm', 'Retain original inputs'],
                       check=True, capture_output=True)
        (self.repo / 'local.txt').write_text('original local change\n')
        self.engine = RepositoryEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.request = {'repository': 'github.com/owner/repo',
                        'instructions': '  Describe only these local changes.\n', 'logical_run': 'public_repo_admission'}
        self.context['skill'] = self.context['scope']['skill'] = ENTRY
        self.context['scope'].update(original_digest=identity['digest'], host_digest=identity['host_digest'])
        self.context['request']['inputs'].update(request=self.request, phase='admit',
            entry_inputs={'options': {'subject_target_length': 64, 'body_wrap_length': 68}})
        self.retained = self.state / 'owned-admission-capture'

    def direct_inspect(self):
        port = installed_plans.ProspectiveTransport(self.context, self.engine,
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install}, install=self.install,
            inspect_only=True, retained_root=self.retained)
        return drafting.installed(ENTRY, request=self.request, configuration=None,
            deployment=self.deployment, repository=self.repo, transport=port,
            options=self.context['request']['inputs']['entry_inputs']['options'], install=self.install)

    def test_genuine_public_repository_admission_preserves_original_graph_and_capture(self):
        before = subprocess.check_output(['git', '-C', str(self.repo), 'status', '--porcelain=v1', '--untracked-files=all'])
        with patch.object(installed_semantics.SemanticTransport, 'open_ledger',
                          side_effect=AssertionError('SQL acceptance forbidden')):
            inspected = self.direct_inspect()
            self.assertEqual(inspected['preflight'], 'inspected', inspected)
            self.assertEqual(inspected['execution_authority'], 'none')
            self.assertEqual(inspected['structural'], 'bound_pending')
            result = installed_dispatch.dispatch(self.context, self.engine)
        self.assertEqual(result['status'], 'admitted', result)
        self.assertEqual(result['target_execution'], 'not_requested')
        prepared = result['admission']
        self.assertEqual(prepared['preflight'], 'admitted')
        self.assertIsNone(prepared['snapshot']['request']['pr'])
        self.assertEqual(prepared['snapshot']['request']['repository'], self.request['repository'])
        self.assertEqual(prepared['inputs'], inspected['projection']['inputs'])
        self.assertEqual(prepared['workflow'], 'cf-workflows:' + ENTRY)
        self.assertEqual(prepared['installation']['entry'], WORKFLOW)
        self.assertEqual(prepared['state']['request_document'], {
            **self.request, 'authorizations': {}})
        self.assertEqual(prepared['inputs']['permissions'], {})
        self.assertEqual(prepared['inputs']['settings']['drafting'][ENTRY],
                         {'subject_target_length': 64, 'body_wrap_length': 68})
        self.assertEqual(prepared['inputs']['turns'], 8)
        self.assertEqual(prepared['inputs']['limits']['review_cycles'], 5)
        self.assertEqual((prepared['inputs']['tasks'], prepared['inputs']['finalizers'],
                          prepared['inputs']['reviewers']), (['draft-commit-message'], [], []))
        self.assertEqual([t['adapter'] for t in prepared['snapshot']['plan']['tasks']], ['draft-commit-message'])
        self.assertEqual(prepared['state']['request'], prepared['inputs']['request'])
        self.assertEqual(prepared['state']['request'], 'requests/' + hashlib.sha256(
            admission.canonical(prepared['state']['request_document'])).hexdigest() + '.json')
        original, _ = derived_package._files(self.install)
        for captured in self.engine.seen:
            root = Path(captured['intent']['derived_root']); files, _ = derived_package._files(root)
            self.assertEqual({n:v for n,v in files.items() if n.startswith('workflows/')},
                             {n:v for n,v in original.items() if n.startswith('workflows/')})
            raw = files['plugin.yaml'][1]
            descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
            self.assertEqual(next(s for s in descriptor['skills'] if s['name'] == ENTRY)['workflow'], WORKFLOW)
            wrapper = yaml.safe_load(files[WORKFLOW][1])
            self.assertEqual(wrapper['jobs']['drafting']['uses'], 'workflows/main.yml')
            self.assertEqual(wrapper['jobs']['drafting']['with']['entry'], ENTRY)
        self.assertEqual(self.engine.calls['pure'], 4)
        self.assertFalse(list(self.state.rglob('*.sqlite*')))
        self.assertFalse(list(self.state.rglob('outer-request.json')))
        self.assertFalse(list(self.state.rglob('requests/*.json')))
        self.assertFalse(list(self.state.rglob('workflows/*.json')))
        self.assertEqual(before, subprocess.check_output(['git', '-C', str(self.repo), 'status', '--porcelain=v1', '--untracked-files=all']))

    def test_closed_inputs_source_controls_and_run_hold_preserve_default_pr(self):
        def dispatch(inputs=None):
            context = copy.deepcopy(self.context)
            if inputs is not None:
                context['request']['inputs'] = inputs
            return installed_dispatch.dispatch(context, self.engine)
        original = copy.deepcopy(self.context['request']['inputs'])
        cases = []
        for key,value in [('pr', 'https://github.com/owner/repo/pull/7'), ('authorizations', {}),
                          ('continuations', []), ('assignment_contract', 'legacy')]:
            inputs = copy.deepcopy(original); inputs['request'][key] = value; cases.append((key,inputs))
        for name,patch_input in [('wrong_entry', {'entry_inputs': {'options': {'subject_target_length': True}}}),
                                 ('invocation', {'invocation': {'prompts': []}}),
                                 ('run_held', {'phase': 'run'})]:
            inputs = copy.deepcopy(original);inputs.update(patch_input);cases.append((name,inputs))
        with patch.object(installed_semantics.SemanticTransport, 'open_ledger',
                          side_effect=AssertionError('SQL acceptance forbidden')):
            for name,inputs in cases:
                with self.subTest(case=name):
                    count=self.engine.calls['pure'];result=dispatch(inputs)
                    self.assertIn(result['status'], ('rejected','blocked'), result)
                    self.assertEqual(self.engine.calls['pure'], count)
                    self.assertNotIn('local_draft', result)
            for key in ('request_digest', 'inputs_digest', 'config_sha256', 'selected_runtime'):
                with self.subTest(pure=key):
                    self.engine.pure_mutation=lambda report, k=key:report.update({k:'f'*64})
                    count=self.engine.calls['pure']
                    self.assertIn(dispatch()['status'], ('rejected','blocked'))
                    self.assertGreater(self.engine.calls['pure'], count, 'injury must reach the actual pure report')
            self.engine.pure_mutation=None
            port=installed_plans.ProspectiveTransport(self.context,self.engine,
                roots={'repository':self.repo,dk_pr_fix.INSTALL_ROOT:self.install},install=self.install,
                inspect_only=True,retained_root=self.retained/'foreign-arguments')
            count=self.engine.calls['pure']
            different=drafting.installed(ENTRY,request=self.request,configuration=None,
                deployment=self.deployment,repository=self.repo,transport=port,install=self.install,
                options={'subject_target_length':65})
            self.assertEqual(different['preflight'],'rejected',different)
            self.assertEqual(different['error']['path'],'enclosing_request')
            self.assertEqual(self.engine.calls['pure'],count)
            extra=self.install/'unknown-source.txt';extra.write_text('unbound extra source\n')
            try:
                count=self.engine.calls['pure'];result=dispatch()
                self.assertIn(result['status'],('rejected','blocked'),result)
                self.assertEqual(self.engine.calls['pure'],count)
                self.assertIn(self.direct_inspect()['preflight'],('rejected','blocked'))
                self.assertEqual(self.engine.calls['pure'],count)
            finally:extra.unlink()
            path=self.install/'workflows/agents/leaf.yaml';before=path.read_bytes();path.write_bytes(before+b'\n# source drift\n')
            try:
                count=self.engine.calls['pure'];self.assertIn(dispatch()['status'], ('rejected','blocked'))
                self.assertEqual(self.engine.calls['pure'], count)
            finally:path.write_bytes(before)
            pr_engine=MainEngine(self)
            transport=installed_workflows.MainTransport(self.pr_context, pr_engine,
                roots={'repository':self.repo,dk_pr_fix.INSTALL_ROOT:self.install},install=self.install,
                retained_root=self.state/'original-pr-capture')
            result=dk_pr_fix.preflight(request=self.pr_context['request']['inputs']['request'],
                configuration=None,invocation=None,deployment=self.deployment,repository=self.repo,
                transport=transport,install=self.install)
            self.assertEqual(result['preflight'],'admitted',result)
            self.assertIsNotNone(result['snapshot']['request']['pr'])
            self.assertEqual(result['workflow'],'cf-workflows:dk-pr-fix')
        self.assertFalse(list(self.state.rglob('*.sqlite*')))
        self.assertEqual(self.engine.started,[])

    def test_direct_arguments_cannot_mix_original_and_foreign_valid_roots(self):
        foreign_repo = self.base / 'foreign-checkout'
        shutil.copytree(self.repo, foreign_repo)
        foreign_install = self.base / 'foreign-installation'
        shutil.copytree(self.install, foreign_install)
        self.assertEqual(subprocess.check_output(['git', '-C', str(self.repo), 'rev-parse', 'HEAD']),
                         subprocess.check_output(['git', '-C', str(foreign_repo), 'rev-parse', 'HEAD']))
        self.assertEqual(derived_package._files(self.install), derived_package._files(foreign_install))
        for name, repo, install in [('repository', foreign_repo, self.install),
                                    ('installation', self.repo, foreign_install),
                                    ('both', foreign_repo, foreign_install)]:
            with self.subTest(argument=name):
                transport = installed_workflows.RepositoryDraftingTransport(self.context, self.engine,
                    roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install},
                    install=self.install, retained_root=self.retained / name)
                count = self.engine.calls['pure']
                with patch('cf_workflows.admission.prepare', wraps=admission.prepare) as capture:
                    result = drafting.installed(ENTRY, request=self.request, configuration=None,
                        deployment=self.deployment, repository=repo, transport=transport,
                        options=self.context['request']['inputs']['entry_inputs']['options'], install=install)
                self.assertEqual(result['preflight'], 'rejected', result)
                self.assertEqual(result['error']['path'], 'enclosing_roots', result)
                self.assertEqual(capture.call_count, 0)
                self.assertEqual(self.engine.calls['pure'], count)
        self.assertFalse(list(self.state.rglob('*.sqlite*')))
        self.assertEqual(self.engine.started, [])

    def test_direct_transport_coordinates_refuse_before_original_capture(self):
        foreign_repo = self.base / 'foreign-checkout'
        shutil.copytree(self.repo, foreign_repo)
        foreign_install = self.base / 'foreign-installation'
        shutil.copytree(self.install, foreign_install)
        for name in ('repository_argument', 'install_argument', 'transport_repository_root',
                     'transport_install_root', 'transport_install'):
            with self.subTest(coordinate=name):
                transport = installed_workflows.RepositoryDraftingTransport(self.context, self.engine,
                    roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install},
                    install=self.install, retained_root=self.retained / name)
                repo, install = self.repo, self.install
                if name == 'repository_argument':
                    repo = foreign_repo
                elif name == 'install_argument':
                    install = foreign_install
                elif name == 'transport_repository_root':
                    transport.roots['repository'] = foreign_repo
                elif name == 'transport_install_root':
                    transport.roots[dk_pr_fix.INSTALL_ROOT] = foreign_install
                else:
                    transport.install = foreign_install
                with patch('cf_workflows.admission.prepare', side_effect=AssertionError('original capture forbidden')), \
                     patch('cf_workflows.derived_package.stage', side_effect=AssertionError('source staging forbidden')), \
                     patch.object(self.engine, 'inspect_workflow_pure_v1',
                                  side_effect=AssertionError('pure report forbidden')), \
                     patch.object(installed_semantics.SemanticTransport, 'open_ledger',
                                  side_effect=AssertionError('SQL acceptance forbidden')):
                    result = drafting.installed(ENTRY, request=self.request, configuration=None,
                        deployment=self.deployment, repository=repo, transport=transport,
                        options=self.context['request']['inputs']['entry_inputs']['options'], install=install)
                self.assertEqual(result['preflight'], 'rejected', result)
                self.assertEqual(result['error']['path'], 'enclosing_roots', result)
        self.assertFalse(self.retained.exists())
        self.assertFalse(list(self.state.rglob('*.sqlite*')))
        self.assertEqual(self.engine.started, [])
