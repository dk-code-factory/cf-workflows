"""Selected preparation guards using acquired read records and compiler ports."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import selected_prepare as preparation, selected_runtime as runtime

rc = runtime.rc
ROOT = Path('/unit/repository')
ACTIONS = Path('/unit/actions')


class CompilerBoundary(BaseException): pass
class RPCBoundary(BaseException): pass


def port(*, carried=True, operation='prepare'):
    value = object.__new__(rc.RuntimeComponentPort)
    value._phase, value._operation = 'execute', operation
    value._caller_end_ns = 200000000000 if carried else None
    value._descriptor = {'socket':'/unit/socket','token':'f'*64}
    value._context = {'execution_fingerprint':'a'*64}
    return value


def values(value):
    request = {'pr':'https://github.com/owner/repo/pull/7','instructions':'Inspect exact rules.'}
    controls = {'turns':8, 'reviewers':['review'], 'supplied_bindings':{'selected-review':'b'*64}}
    contract = {'inputs':{'request':'requests/'+preparation.core.digest(request)+'.json',
        **controls, 'supplied_lint':{'directory':'/unit/lint'}}}
    files = {'workflows/agents/'+role+'.yaml':(0o644,('name: '+role+'\n').encode())
             for role in ('leaf','reviewer','verifier','fixer','audience')}
    read = runtime._SelectedRead(value,102,files,{}, {},{},contract,[{'id':'selected-review'}],
                                 _seal=runtime._VALIDATED)
    return request,controls,read


class SelectedPreparationRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('selected preparation rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)
        clock=patch.object(rc,'time',SimpleNamespace(monotonic=lambda:100,monotonic_ns=lambda:100000000000))
        clock.start();self.addCleanup(clock.stop)

    def test_foreign_original_inputs_refuse_before_compilation_or_state(self):
        value=port();request,controls,read=values(value)
        with patch.object(runtime,'_read_source',return_value=read) as acquire, \
             patch.object(preparation.prepare,'prepare',side_effect=CompilerBoundary()) as compile:
            with self.assertRaises(CompilerBoundary):
                preparation.prepare_initial(value,ROOT,request,controls,task='selected-review',payload={},
                                            provider=None,_actions_root=ACTIONS)
            acquire.assert_called_once_with(value,ACTIONS,2.0)
            compile.assert_called_once()
            self.assertEqual(compile.call_args.args,(ROOT,request,controls,'a'*64,None))
            self.assertEqual(set(compile.call_args.kwargs['definitions']),
                             {'leaf','reviewer','verifier','fixer','audience'})
        for injury in ('request','controls','task','model-control','native-control'):
            changed_request=copy.deepcopy(request);changed_controls=copy.deepcopy(controls);task='selected-review'
            acquired=read
            if injury=='request':changed_request['instructions']+=' foreign'
            elif injury=='controls':changed_controls['turns']+=1
            elif injury=='task':task='foreign'
            else:
                key='agent' if injury=='model-control' else 'native_control'
                changed_controls['reviewers']=[{'task':'review',key:{'model':'foreign'}}]
                # Even an exact source binding cannot admit model/control knobs
                # through this initial supplied-skill-only preparation path.
                changed_contract=rc.strict_json(read.contract_json)
                changed_contract['inputs'].update(changed_controls)
                acquired=runtime._SelectedRead(value,102,{p:(m,b) for p,m,b in read.files}, {},{},{},changed_contract,[{'id':'selected-review'}],
                                               _seal=runtime._VALIDATED)
            with self.subTest(injury=injury),patch.object(runtime,'_read_source',return_value=acquired) as acquire, \
                 patch.object(preparation.prepare,'prepare',side_effect=AssertionError('compiler before binding')) as compile:
                with self.assertRaises(rc.RuntimeUnavailable):
                    preparation.prepare_initial(value,ROOT,changed_request,changed_controls,task=task,payload={},
                                                provider=None,_actions_root=ACTIONS)
                acquire.assert_called_once_with(value,ACTIONS,2.0)
                compile.assert_not_called()

    def test_missing_original_deadline_and_foreign_operation_refuse_before_rpc(self):
        request,controls,_=values(port())
        for carried,operation in ((False,'prepare'),(True,'claim')):
            with self.subTest(carried=carried,operation=operation), \
                 patch.object(rc,'_rpc',side_effect=AssertionError('RPC before deadline/prepare occurrence')) as rpc:
                with self.assertRaises(rc.RuntimeUnavailable):
                    preparation.prepare_initial(port(carried=carried,operation=operation),ROOT,request,controls,
                        task='selected-review',payload={},provider=None,_actions_root=ACTIONS)
                rpc.assert_not_called()
        valid=port()
        with patch.object(rc,'_rpc',side_effect=RPCBoundary()) as rpc:
            with self.assertRaises(RPCBoundary):
                preparation.prepare_initial(valid,ROOT,request,controls,task='selected-review',payload={},
                                            provider=None,_actions_root=ACTIONS)
        rpc.assert_called_once_with(valid._descriptor,{'operation':'get_current_run'},102)

    def test_prepared_candidate_and_read_context_require_internal_seals(self):
        with self.assertRaises(ValueError):preparation.SelectedPreparedInitial({},object())
        with self.assertRaises(ValueError):runtime._SelectedRead(object(),0,{}, {},{}, {},{}, [])
        with self.assertRaises(ValueError):runtime.SelectedInitialEvidence({}, {}, {})
        evidence=runtime.SelectedInitialEvidence({'selected':'original'},{'source':'owned'},{'controls':'admitted'},
                                                _seal=runtime._VALIDATED)
        candidate={'kind':'cf-selected-prepared-initial-v1','execution_authority':'none','inputs':{'turns':8}}
        prepared=preparation.SelectedPreparedInitial(candidate,evidence,_seal=preparation._VALIDATED)
        candidate['inputs']['turns']=9
        self.assertEqual(rc.strict_json(prepared.candidate_json)['inputs']['turns'],8)
        self.assertIs(prepared.initial_evidence,evidence)
        with self.assertRaises(ValueError):
            preparation.SelectedPreparedInitial({},object(),_seal=preparation._VALIDATED)
        value=port();_,_,read=values(value)
        self.assertIs(read.port,value)
        self.assertEqual(read.deadline,102)
        self.assertEqual(len(read.files),5)
