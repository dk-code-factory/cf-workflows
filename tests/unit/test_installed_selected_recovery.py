"""E2 consumer recovery contracts; real materialization/SQLite, scripted engine only."""
import copy
import hashlib
from pathlib import Path
import shutil
from unittest.mock import patch

from test_selected_skill_target_runtime import GeneratedCase, local_preparation
from test_installed_selected_semantics_runtime import ScriptedPort, SelectedChecks
from cf_workflows import (acceptance, admission, dk_pr_fix, semantic, validator_binding, derived_package,
                          installed_recovery, recovery)
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport


def _state():
    from cf_workflows import installed_selected_state
    return installed_selected_state


class OriginalPort(ScriptedPort):
    """Retain actual first-start observations; resumed results never read originals."""
    def __init__(self,*args):
        super().__init__(*args)
        self.original_results = {}
        self.original_sessions = {}

    def start_session(self,*,session):
        lost,self.lost = self.lost,False
        try:
            run = super().start_session(session=session)
            self.original_sessions[session['correlation_key']]=copy.deepcopy(session)
            if session['purpose']=='clarification':self.gates[run['run_id']]['gate_id']='gate-'+run['run_id']
            if session['purpose']=='validation':
                self.original_results[run['run_id']] = super().session_result(session=session,run_id=run['run_id'])
        finally:self.lost = lost
        if lost:raise OSError('lost original acknowledgement')
        return run

    def lookup_session(self,*,session):
        if session['correlation_key'] in self.original_sessions:
            if session!=self.original_sessions[session['correlation_key']]:
                raise validator_binding.BindingError('scripted original lookup content changed')
        return super().lookup_session(session=session)

    def session_result(self,*,session,run_id):
        return copy.deepcopy(self.original_results[run_id])


class RetentionCase(GeneratedCase):
    host = 'codex'

    def setUp(self):
        super().setUp()
        self.roles = dk_pr_fix.role_catalog(self.install)
        self.roots[dk_pr_fix.INSTALL_ROOT] = self.install
        invocation = local_preparation(self)['prepared']['invocation']
        self.write(self.skills_root,'unused/SKILL.md','---\nname: unused\ndescription: Unselected input.\n---\nRead [rules](refs/rules.md).\n')
        self.write(self.skills_root,'unused/refs/rules.md','Only unused and inactive input.\n')
        (self.skills_root/'unused/empty').mkdir()
        hashes={rel:hashlib.sha256((self.skills_root/'unused'/rel).read_bytes()).hexdigest() for rel in
                ('SKILL.md','refs/rules.md')}
        unused=self.skill(id='unused',name='unused',path='unused',arguments='Unused local input.',
            files=[{'path':rel,'sha256':sha} for rel,sha in sorted(hashes.items())],sha256=admission.skill_digest(hashes),
            children=[{'name':'helper','description':'Unused child.','prompt':'Only inspect declared text.',
                       'resources':['refs/rules.md']}])
        invocation['skills'].append(unused)
        configuration = self.configuration([self.scope('inactive','repository','github.com/elsewhere/repo',
            skills=[{**unused,'id':'inactive'},{**unused,'id':'inactive'}],prompts=[{'id':'inactive','slot':'additional',
            'resource':'configuration:prompts/review.md'}])],
            [self.resource('prompts/review.md'),self.resource('prompts/policy.md')])
        self.arguments = {'request':self.request,'configuration':configuration,'invocation':invocation,
            'deployment':self.skill_deployment(admission.CODEX_PROVIDER),'roles':self.roles,'roots':self.roots}
        context=copy.deepcopy(self.transport.context)
        context['request']={'inputs':{'phase':'run',**{key:self.arguments[key] for key in
            ('request','configuration','invocation','deployment')}}}
        self.engine = OriginalPort(self.install,self.repo)
        self.transport = SelectedSemanticTransport(context,self.engine,roots=self.roots,install=self.install,
            retained_root=self.base/'state/cf-workflows/installed-sessions'/admission.digest({
                'workspace':str(self.repo),'request_id':context['scope']['request_id'],'skill':'dk-pr-fix'}))
        (self.repo/'agents.yml').write_bytes(admission.canonical({'agent-runtime':'task','agents':{
            'task':{'provider':'codex-app-server'},'configuration-validator':{'provider':'claude-sdk','max-turns':8}}}))
        self.ledger_path=self.transport.retained_root.parents[1]/'configuration.sqlite3'
        self.ledger_path.parent.mkdir(parents=True,exist_ok=True)
        self.ledger=acceptance.Ledger(self.ledger_path);self.addCleanup(self.ledger.close)

    def preflight(self):
        return dk_pr_fix.preflight(**{key:self.arguments[key] for key in
            ('request','configuration','invocation','deployment')},repository=self.repo,install=self.install,
            roots={key:value for key,value in self.roots.items() if key not in ('repository',dk_pr_fix.INSTALL_ROOT)},
            transport=self.transport,ledger=self.ledger,home=self.base/'state-home')

    def attempt(self):
        self.engine.lost=True
        result=self.preflight()
        self.assertEqual(result['preflight'],'waiting',result)
        self.assertEqual(len(self.engine.started),1)
        return result

    def restart(self):
        self.transport=SelectedSemanticTransport(copy.deepcopy(self.transport.context),self.engine,roots=self.roots,
            install=self.install,retained_root=self.transport.retained_root)

    def restore(self,destination,home):
        self.ledger.close()
        shutil.rmtree(home/'cf-workflows')
        report=recovery.restore(destination,home)
        self.ledger=acceptance.Ledger(self.ledger_path);self.addCleanup(self.ledger.close)
        return report














def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
