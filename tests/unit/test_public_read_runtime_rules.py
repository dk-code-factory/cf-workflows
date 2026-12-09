"""Public Read turn/native-input/result/lookup guards over literal input records."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests.test_public_entry_read_runtime_runtime import endpoint_module
from tests.public_entry_read_component import ReadCodexTerminal, verify_native_input

hold, protocol = endpoint_module()
LEAF_INSTRUCTIONS = "Perform only the task in the typed assignment, following the exact original user\ninstruction, pinned settings and applicable repository guidance. The workflow\nowns stage selection, repetitions, sessions, commits and publication. Do not\ndelegate, launch provider processes, commit, push, publish or merge.\n\nReturn the assigned JSON report. It requires boolean complete, checklist,\nfindings, evidence and blockers. Every evidence item is {id,path,sha256} for a\ncurrent regular source file in the workspace. Checklist evidence and finding\nsources name these evidence IDs. Account for every assigned checklist ID;\ncompleted items need evidence. Keep original finding IDs and source references\nin disposition reports. State unresolved work as blockers or incomplete items.\n\nPropose public operations only when the retained original user authorization\nand configured permission cover that exact operation. Never infer authority from\na selected stage. Operations are proposals for a later independent audience\nassessment and guarded publication. Keep private workflow details out of public\npayloads. Follow a read-only task's prohibition on source changes.\nEvidence paths must be workspace-relative repository source files. Never use\n.git, .agent-workflow, .pr-fix-state or generated workflow files as evidence.\nRetained snapshots and report artifacts are assignment context; put their\nreferences in task-specific deliverables, and attach relevant source or repository\nguidance files in evidence. Return null for unused nullable fields and encode\ntask-specific deliverables and operation objects as JSON strings. Return exactly\nthe assigned checklist IDs, without extra IDs. Put test results and supplemental\nchecks in deliverables rather than adding checklist items. Disposition sources\ncontain only evidence IDs from this report; original report/artifact references\nbelong in deliverables.\n\n"


def assignment():
    contract=protocol.CONTRACT
    return {'task':{**contract['adapter'],'assignment':contract['adapter']['assignment']+'\n',
        'checklist':copy.deepcopy(contract['checklist']),'skill':'read-feedback',
        'definition_digest':contract['definition_digest'],'id':'task_'+'a'*24},
        'claim':'claim_'+'b'*64,'instructions':contract['instructions'],'authorization':{},'findings':[],
        'feedback':{'sources':[]},'invocation':0,'snapshot':{k:contract['commits'][k] for k in ('head','base')}}


def endpoint(state='turn'):
    value=object.__new__(protocol.Endpoint)
    value.workspace=Path('/unit/workspace');value.state=state;value.thread='original-thread'
    value.turn='original-turn';value.events=[];value.complete=False;value.disabled=set()
    return value


def frame(value,task):
    return {'id':9,'method':'turn/start','params':{'threadId':value.thread,
        'input':[{'type':'text','text':protocol.full_prompt(task)}],
        'outputSchema':copy.deepcopy(protocol.CONTRACT['schema'])}}


class PublicReadRuntimeRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('public Read runtime rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)

    def test_native_input_retains_eight_turns_exact_schema_prompt_and_assignment(self):
        task=assignment();turn={'assignment':task,'prompt':protocol.full_prompt(task),
                              'schema':copy.deepcopy(protocol.CONTRACT['schema'])}
        inputs={'turns':8,'input':copy.deepcopy(task),'prompt':turn['prompt'].rsplit(protocol.MARKER,1)[0],
                'output':{'format':'json','schema':copy.deepcopy(turn['schema'])}}
        verify_native_input(self,inputs,turn)
        for problem in ('turns','base-only','schema','assignment','repair'):
            changed=copy.deepcopy(inputs)
            if problem=='turns':changed['turns']=7
            elif problem=='base-only':changed['prompt']=protocol.CONTRACT['adapter']['assignment']
            elif problem=='schema':changed['output']['schema']['additionalProperties']=True
            elif problem=='assignment':changed['input']['claim']='claim_'+'0'*64
            else:changed['output']['repair_attempts']=1
            with self.subTest(problem=problem),self.assertRaises(AssertionError):verify_native_input(self,changed,turn)

    def test_wrong_prompt_schema_task_checklist_and_authority_never_emit(self):
        task=assignment();self.assertEqual(protocol.validate(protocol.full_prompt(task),protocol.CONTRACT['schema']),task)
        for problem in ('base-only','prose','schema','checklist-order','checklist-extra','task','definition',
                        'instruction','authority','feedback','head'):
            value=endpoint();task=assignment()
            if problem=='checklist-order':task['task']['checklist'].reverse()
            elif problem=='checklist-extra':task['task']['checklist'].append({'id':'invented'})
            elif problem=='task':task['task']['skill']='assess-scope'
            elif problem=='definition':task['task']['definition_digest']='0'*64
            elif problem=='instruction':task['instructions']+='changed'
            elif problem=='authority':task['authorization']={'reply':{}}
            elif problem=='feedback':task['feedback']['sources']=[{'id':'invented'}]
            elif problem=='head':task['snapshot']['head']='0'*40
            wire=frame(value,task)
            if problem=='base-only':wire['params']['input'][0]['text']=protocol.CONTRACT['adapter']['assignment']+protocol.MARKER+json.dumps(task)
            elif problem=='prose':wire['params']['input'][0]['text']=wire['params']['input'][0]['text'].replace('Return only valid JSON.','Return any JSON.',1)
            elif problem=='schema':wire['params']['outputSchema']['additionalProperties']=True
            with self.subTest(problem=problem),patch.object(protocol,'report',side_effect=AssertionError('invalid turn reached source/report')) as report:
                with self.assertRaises(ValueError):value.handle(wire)
                report.assert_not_called()
                self.assertFalse(value.complete);self.assertEqual(value.events,[])

    def test_original_handshake_controls_remain_strict_before_turn(self):
        value=endpoint('thread')
        wire={'id':8,'method':'thread/start','params':{'cwd':str(value.workspace),'approvalPolicy':'never',
            'sandbox':'read-only','baseInstructions':LEAF_INSTRUCTIONS,'model':'configured-model'}}
        for field,replacement in (('approvalPolicy','always'),('sandbox','workspace-write'),
                                  ('baseInstructions','invented'),('model','other')):
            changed=copy.deepcopy(wire);changed['params'][field]=replacement
            with self.subTest(field=field),self.assertRaises(ValueError):value.handle(changed)
            self.assertEqual(value.state,'thread')
        value.handle(wire);self.assertEqual(value.state,'turn')

    def test_public_terminal_result_refuses_pending_untyped_cross_root_and_false_completion(self):
        component = ReadCodexTerminal.__new__(ReadCodexTerminal); component.case = self
        observed = {'plan_identity': 'p', 'workflow': {'run_id': 'a' * 32},
                    'terminal': True, 'succeeded': True}
        correct = {'run_id': 'a' * 32, 'status': 'complete', 'target_execution': 'requested',
            'engine_status': observed, 'workflow_result': {**observed, 'ready': True,
                'outputs': {'complete': True, 'provisional': False}}, 'complete': True, 'provisional': False}
        component.terminal_result(correct, 'a' * 32, 'p')
        for problem in ('pending', 'wrong-root', 'not-ready', 'untyped', 'false', 'extra-output'):
            value = copy.deepcopy(correct)
            if problem == 'pending': value['engine_status']['terminal'] = False
            if problem == 'wrong-root': value['run_id'] = 'b' * 32
            if problem == 'not-ready': value['workflow_result']['ready'] = False
            if problem == 'untyped': value['complete'] = 1
            if problem == 'false': value['workflow_result']['outputs']['complete'] = False
            if problem == 'extra-output': value['workflow_result']['outputs']['invented'] = True
            with self.subTest(problem=problem), self.assertRaises(AssertionError):
                component.terminal_result(value, 'a' * 32, 'p')


    def test_discarded_caller_response_recovers_only_through_original_lookup(self):
        component = ReadCodexTerminal.__new__(ReadCodexTerminal); component.case = self
        component.start_controller = Mock()
        saved, recovered = {'attempted': True}, {'run_id': 'a' * 32}
        # First response is deliberately unusable: reading its run_id would fail.
        component.dispatch_public = Mock(side_effect=[object(), recovered])
        component.require_materials = Mock(return_value=saved)
        self.assertEqual(component.start_original(), (recovered, saved))
        component.start_controller.assert_called_once_with()
        self.assertEqual([call.args for call in component.dispatch_public.call_args_list], [
            ('first-start-response-retained-privately',),
            ('recover-discarded-response-by-original-lookup',)])
