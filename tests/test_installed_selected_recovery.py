"""E2 consumer recovery contracts; real materialization/SQLite, scripted engine only."""
import copy
import hashlib
from pathlib import Path
import shutil
from unittest.mock import patch

from test_selected_skill_target import GeneratedCase, local_preparation
from test_installed_selected_semantics import ScriptedPort, SelectedChecks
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


class OriginalOrder(RetentionCase):
    def test_attempted_original_precedes_every_mutable_preflight_read(self):
        self.engine.lost=True
        original=self.preflight()
        self.assertEqual(original['preflight'],'waiting',original)
        self.assertEqual(len(self.engine.started),1)
        context,retained=copy.deepcopy(self.transport.context),self.transport.retained_root
        shutil.rmtree(self.skills_root);shutil.rmtree(self.config_root)
        self.transport=SelectedSemanticTransport(context,self.engine,roots=self.roots,install=self.install,
            retained_root=retained)
        with patch.object(dk_pr_fix,'verify_preflight_installation',side_effect=AssertionError('mutable installation before lookup')), \
             patch.object(dk_pr_fix,'role_catalog',side_effect=AssertionError('mutable roles before lookup')), \
             patch.object(admission,'_prepare_with_facts',side_effect=AssertionError('fresh source before lookup')):
            result=self.preflight()
        self.assertGreaterEqual(len(self.engine.looked),1,result)
        self.assertEqual(len(self.engine.started),1)
        self.assertFalse((retained/'workflows').exists())

    def test_uncertain_original_cannot_be_hidden_by_new_proposal_or_ledger_reuse(self):
        self.attempt();self.restart();self.engine.found=False
        self.arguments['invocation']['options']['turns']=9
        before=len(self.engine.components)
        with patch.object(admission,'_prepare_with_facts',side_effect=AssertionError('new preparation')):
            result=semantic.admit(**self.arguments,transport=self.transport,ledger=self.ledger)
        self.assertEqual(result['preflight'],'waiting',result)
        self.assertTrue(result['pending']['uncertain'])
        self.assertEqual(len(self.engine.components),before)
        self.assertEqual(len(self.engine.started),1)

    def test_changed_current_controls_settle_original_before_new_action_refuses(self):
        self.attempt();self.restart();before=len(self.engine.pures)
        (self.repo/'agents.yml').write_text('changed current configuration')
        result=self.preflight()
        self.assertGreaterEqual(len(self.engine.looked),1,result)
        self.assertEqual(len(self.engine.started),1)
        self.assertEqual(len(self.engine.pures),before)
        self.assertIn(result['preflight'],('blocked','rejected'))

    def test_full_acceptance_reuse_still_reconciles_attempted_original(self):
        first=self.preflight()
        self.assertEqual(first['preflight'],'admitted',first.get('error'))
        self.restart();self.engine.found=False
        result=self.preflight()
        self.assertEqual(result['preflight'],'waiting',result)
        self.assertTrue(result['pending']['uncertain'])
        self.assertEqual(len(self.engine.started),1)

    def test_removed_installation_is_reconciled_before_current_controls_hold(self):
        self.attempt();shutil.rmtree(self.install);self.restart()
        result=self.preflight()
        self.assertGreaterEqual(len(self.engine.looked),1,result)
        self.assertEqual(len(self.engine.started),1)
        self.assertIn(result['preflight'],('blocked','rejected'))

    def test_foreign_raw_request_or_roots_refuses_before_original_lookup(self):
        self.attempt();self.restart()
        for change in ('request','roots'):
            if change=='request':
                original=self.arguments['request']['instructions'];self.arguments['request']['instructions']+=' foreign'
            else:self.roots['foreign']=self.base/'foreign'
            before=len(self.engine.looked)
            with self.subTest(change=change):
                self.assertEqual(self.preflight()['preflight'],'blocked')
                self.assertEqual(len(self.engine.looked),before)
            if change=='request':self.arguments['request']['instructions']=original
            else:del self.roots['foreign']


class CompleteCapture(RetentionCase):
    def test_full_inactive_unused_capture_is_separate_from_exact_readable_subset(self):
        self.attempt();root=self.transport.retained_root
        proposal=next((root/'selected-proposals').glob('*.json'))
        value,prepared,target,bundle,refs=_state().load(root,proposal.stem,self.transport.context['scope'],
            self.transport.context['request']['inputs'])
        facts=bundle['facts']
        self.assertEqual([item['active'] for item in facts['skills']],[True,True,False,False])
        self.assertTrue(all(any(visit['path']=='empty' for visit in item['walk']) for item in facts['skills'][1:]))
        self.assertEqual(set(value['readables']),set(semantic.readable(self.transport._selected_structural)))
        self.assertFalse(any(key.startswith(('skill:unused/','skill:inactive/')) for key in value['readables']))
        unused=[read['bytes'] for read in facts['skills'][1]['reads']]
        self.assertTrue(any(ref['relative'].startswith('selected-preparation-blobs/') for ref in unused))
        self.assertEqual(facts['skills'][1]['reads'],facts['skills'][2]['reads'])
        shutil.rmtree(self.skills_root);shutil.rmtree(self.config_root)
        self.restart();result=self.preflight()
        self.assertEqual(result['preflight'],'admitted',result.get('error'))
        self.assertEqual(len(self.engine.started),1)

    def test_missing_preparation_only_blob_holds_before_original_lookup(self):
        self.attempt();root=self.transport.retained_root
        bundle=derived_package.read(next((root/'selected-preparations').glob('*.json')))
        ref=next(read['bytes'] for read in bundle['facts']['skills'][1]['reads']
                 if read['bytes']['relative'].startswith('selected-preparation-blobs/'))
        (root/ref['relative']).unlink();self.restart()
        result=self.preflight()
        self.assertEqual(result['preflight'],'blocked',result)
        self.assertEqual(self.engine.looked,[])
        self.assertEqual(len(self.engine.started),1)

    def test_recomputed_prepared_or_fact_digest_cannot_replace_original_probe(self):
        self.attempt();root=self.transport.retained_root
        proposal=next((root/'selected-proposals').glob('*.json'));original=proposal.read_bytes()
        value=admission.load_json(original)
        prepared=copy.deepcopy(value['prepared']);prepared['profiles']={name:set(items) for name,items in prepared['profiles'].items()}
        prepared['options']['turns']['value']=9
        value['prepared']['options']['turns']['value']=9
        value['prepared_digest']=admission.preparation_digest(prepared)
        proposal.write_bytes(admission.canonical(value));self.restart()
        self.assertEqual(self.preflight()['preflight'],'blocked')
        self.assertEqual(self.engine.looked,[])
        proposal.write_bytes(original)
        value=admission.load_json(original)
        old_bundle=derived_package.read(root/'selected-preparations'/(value['preparation_validation']['key']+'.json'))
        bundle=copy.deepcopy(old_bundle)
        bundle['facts']['skills'][1]['reads'][0]['source_mode']=0o400
        bundle['key']=admission.digest({key:item for key,item in bundle.items() if key!='key'})
        new=root/'selected-preparations'/(bundle['key']+'.json')
        new.write_bytes(admission.canonical(bundle));new.chmod(0o600)
        value['preparation_validation']={'key':bundle['key'],'digest':bundle['key']}
        proposal.write_bytes(admission.canonical(value));self.restart()
        self.assertEqual(self.preflight()['preflight'],'blocked')
        self.assertEqual(self.engine.looked,[])
        self.assertEqual(len(self.engine.started),1)


class InputRetention(RetentionCase):
    def test_input_receipt_precedes_slot_and_lost_ack_preserves_original(self):
        actual=self.engine.start_session
        def start(*,session):
            root=self.transport.retained_root
            records=list((root/'selected-semantic').glob('*.json'))
            self.assertEqual(len(records),1)
            receipt=derived_package.read(records[0])
            self.assertNotIn('expected_identity',receipt['session'])
            self.assertEqual(receipt['session'],{key:value for key,value in session.items() if key!='expected_identity'})
            return actual(session=session)
        self.engine.start_session=start;self.attempt();self.restart()
        result=self.preflight()
        self.assertEqual(result['preflight'],'admitted',result.get('error'))
        self.assertEqual(len(self.engine.started),1)

    def test_receipt_or_probe_tampering_never_reaches_lookup(self):
        self.attempt();root=self.transport.retained_root
        paths=[next((root/'selected-semantic').glob('*.json')),next((root/'selected-proposals').glob('*.json'))]
        for path in paths:
            original=path.read_bytes();value=admission.load_json(original)
            if path.parent.name=='selected-semantic':value['session']['intent']['inputs']['input']['assignment']['publication']=True
            else:value['structural']['validator_probe_report']['inputs_digest']='0'*64
            path.write_bytes(admission.canonical(value));self.restart();before=len(self.engine.looked)
            with self.subTest(path=path.name):
                self.assertEqual(self.preflight()['preflight'],'blocked')
                self.assertEqual(len(self.engine.looked),before)
                self.assertEqual(len(self.engine.started),1)
            path.write_bytes(original)

    def test_complete_capacity_failure_never_attempts_a_subordinate(self):
        with patch.object(derived_package,'MAX_BYTES',1):result=self.preflight()
        self.assertEqual(result['preflight'],'blocked',result)
        self.assertEqual(self.engine.started,[])

    def test_two_independent_transports_share_one_original_start(self):
        from concurrent.futures import ThreadPoolExecutor
        context=copy.deepcopy(self.transport.context);retained=self.transport.retained_root
        transports=[SelectedSemanticTransport(context,self.engine,roots=self.roots,install=self.install,
            retained_root=retained) for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as workers:
            results=list(workers.map(lambda transport:semantic.admit(**self.arguments,transport=transport),transports))
        self.assertTrue(all(result['preflight']=='admitted' for result in results),
                        [result.get('error') for result in results])
        self.assertEqual(len(self.engine.started),1)


class GateReentry(RetentionCase):
    def test_original_pending_question_survives_source_removal_without_replacement(self):
        self.engine.verdict={'verdict':'needs_clarification','summary':'Need a choice.','conflicts':[],
            'uncertainties':[{'id':'question','paths':['request.instructions'],'question':'Choose a direction.'}],'resolved':[]}
        result=self.preflight()
        self.assertEqual(result['preflight'],'waiting',result)
        self.assertEqual([item['purpose'] for item in self.engine.started],['validation','clarification'])
        self.restart();shutil.rmtree(self.skills_root);shutil.rmtree(self.config_root)
        before=len(self.engine.started);result=self.preflight()
        self.assertEqual(result['preflight'],'waiting',result)
        self.assertEqual(len(self.engine.started),before)
        self.assertTrue(any(item['purpose']=='clarification' for item in self.engine.looked))

    def test_invalid_answer_uses_original_question_lifecycle_without_second_validator(self):
        self.engine.verdict={'verdict':'needs_clarification','summary':'Need a choice.','conflicts':[],
            'uncertainties':[{'id':'question','paths':['request.instructions'],'question':'Choose a direction.'}],'resolved':[]}
        self.assertEqual(self.preflight()['preflight'],'waiting')
        gate=next(iter(self.engine.gates.values()))
        gate.update(state='accepted',answer={'answer_id':'original-answer','evidence_id':gate['evidence_id'],
            'value':{'action':'remove','paths':['request.instructions']}})
        self.restart();result=self.preflight()
        self.assertEqual(result['preflight'],'waiting',result)
        self.assertEqual([item['purpose'] for item in self.engine.started],['validation','clarification','clarification'])
        self.assertEqual(len(list((self.transport.retained_root/'selected-proposals').glob('*.json'))),1)


class RetainedRecovery(RetentionCase):
    def test_actual_audit_backup_restore_preserves_complete_facts_and_original_slot(self):
        accepted=self.preflight();self.assertEqual(accepted['preflight'],'admitted',accepted.get('error'))
        root=self.transport.retained_root;home=root.parents[2]
        installed_recovery.audit(root)
        import sqlite3
        def snapshot():
            files,dirs=derived_package._files(root)
            files.pop('semantic/sessions.sqlite3')
            files={name:value for name,value in files.items() if not installed_recovery.LOCK.fullmatch(
                'installed-sessions/'+root.name+'/'+name)}
            from contextlib import closing
            with closing(sqlite3.connect(root/'semantic/sessions.sqlite3')) as database:
                rows={table:database.execute('SELECT * FROM '+table+' ORDER BY 1').fetchall() for table in
                    ('request_scope','session_slots')}
                rows['schema']=database.execute('SELECT type,name,sql FROM sqlite_master ORDER BY name').fetchall()
            tables=[row[0] for row in self.ledger.db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            ledger={table:[tuple(row) for row in self.ledger.db.execute('SELECT * FROM '+table+' ORDER BY 1')] for table in tables}
            ledger['schema']=[tuple(row) for row in self.ledger.db.execute('SELECT type,name,sql FROM sqlite_master ORDER BY name')]
            return {name:(mode,hashlib.sha256(data).hexdigest()) for name,(mode,data) in files.items()},dirs,rows,ledger
        before=snapshot()
        destination=self.base/'backup'
        recovery.backup(home,destination)
        recovery.verify(destination)
        restored=self.restore(destination,home)
        self.assertIn(root.name+'/selected/'+self.transport._selected_target['manifest']['key'],restored['installed_packages'])
        after=snapshot()
        self.assertEqual(before,after)
        self.restart();shutil.rmtree(self.skills_root);shutil.rmtree(self.config_root)
        result=self.preflight()
        self.assertEqual(result['preflight'],'admitted',result.get('error'))
        self.assertEqual(len(self.engine.started),1)

    def test_unknown_selected_data_and_hardlinked_blob_are_rejected(self):
        self.attempt();root=self.transport.retained_root
        foreign=root/'selected-preparation-blobs'/('f'*64);foreign.write_bytes(b'foreign');foreign.chmod(0o600)
        with self.assertRaises((ValueError,admission.AdmissionError)):installed_recovery.audit(root)
        foreign.unlink()
        blob=next(path for path in (root/'selected-preparation-blobs').iterdir() if path.name!='pool.lock')
        link=self.base/'hardlink';link.hardlink_to(blob)
        with self.assertRaises((ValueError,admission.AdmissionError)):installed_recovery.audit(root)


class PreparationFactsRecovery(RetentionCase):
    def test_missing_fact_only_byte_restores_as_hold_then_original_bytes_unlock_canonical_gate(self):
        self.attempt();root=self.transport.retained_root;home=root.parents[2]
        bundle=derived_package.read(next((root/'selected-preparations').glob('*.json')))
        ref=next(read['bytes'] for read in bundle['facts']['skills'][1]['reads']
                 if read['bytes']['relative'].startswith('selected-preparation-blobs/'))
        path=root/ref['relative'];original=path.read_bytes();path.unlink()
        holds={};_state().audit(root,archive=False,holds=holds)
        self.assertTrue(any(ref['relative'] in refs for refs in holds.values()))
        destination=self.base/'missing-backup';recovery.backup(home,destination);recovery.verify(destination)
        report=self.restore(destination,home)
        self.assertIn('missing',report['installed_packages'].values())
        self.restart();result=self.preflight()
        self.assertEqual(result['preflight'],'blocked',result)
        self.assertEqual(self.engine.looked,[])
        path.write_bytes(original);path.chmod(0o600)
        self.restart();result=self.preflight()
        self.assertEqual(result['preflight'],'admitted',result.get('error'))
        self.assertEqual(len(self.engine.started),1)

    def test_missing_selected_tree_preserves_receipt_and_never_fabricates_capture(self):
        self.attempt();root=self.transport.retained_root;home=root.parents[2]
        target=Path(self.transport._selected_target['root']);saved=self.base/'original-target'
        target.rename(saved)
        holds={};_state().audit(root,holds=holds)
        self.assertTrue(any('selected-targets/'+target.name in refs for refs in holds.values()))
        destination=self.base/'missing-target-backup';recovery.backup(home,destination);recovery.verify(destination)
        report=self.restore(destination,home)
        self.assertEqual(report['installed_packages'][root.name+'/selected/'+target.name],'missing')
        self.assertFalse(target.exists())
        self.restart();result=self.preflight()
        self.assertEqual(result['preflight'],'blocked',result)
        self.assertEqual(self.engine.looked,[])
        target.parent.mkdir(parents=True,exist_ok=True);saved.rename(target)
        self.restart();self.assertEqual(self.preflight()['preflight'],'admitted')
        self.assertEqual(len(self.engine.started),1)
