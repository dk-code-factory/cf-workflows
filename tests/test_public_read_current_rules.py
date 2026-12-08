"""Public-current Read HOLD and material assertions with acquired byte records."""
import copy
import hashlib
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import public_read_current as current
from tests import public_read_codex_settled as original

PROTOCOL = b"# literal acquired protocol\nVERSION = '0.172.0'\n# complete original body\n"


def materials(case):
    value=object.__new__(current.CurrentReadSource)
    value.case=case;value.workspace=Path('/unit/workspace');value.installed=Path('/unit/installed')
    value.retained=Path('/unit/retained');value.request_id='original-request'
    public={'inputs':{'request':{'instructions':'Inspect original Read.'}}}
    facade=type('Facade',(),{'public_request':staticmethod(lambda:copy.deepcopy(public)),
                             'canonical':staticmethod(admission.canonical)})()
    value.public_fixture=lambda:facade
    private={'original':'request'}
    saved={'attempted':True,'configured':{'bound':True,'selected_role':'native',
        'selected_runtime':'codex-app-server@0.173.0','identity':'plan'},
        'workflow':{'expected_identity':'plan','intent':{'inputs':{'request':'requests/'+admission.digest(private)+'.json'}}},
        'binding':{'request_inputs_digest':admission.digest(public['inputs']),'identity':'package'}}
    records={'outer-request.json':{'scope':{'workspace':str(value.workspace),'original_root':str(value.installed),
        'request_id':value.request_id}},'reservation.json':saved,'private-request.json':private,
        'package-receipt.json':{'identity':'package'}}
    value.receipt={'material_captures':[{'directory':'/unit/materials','records':{
        name:{'status':'captured'} for name in records}}]}
    return value,records


class PublicReadCurrentRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('public Read rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)

    def test_constructor_and_prepare_hold_before_inherited_allocation_with_optins(self):
        with patch.dict(os.environ, {'CF_PLAN_ENGINE': '/foreign/cli',
                    'CF_F03F_BUNDLE': '/foreign/tuple', 'CF_PUBLIC_READ_CURRENT': '1'}), \
                patch.object(original.CurrentReadCodexTerminal, '__init__',
                    side_effect=AssertionError('allocated before HOLD')) as parent:
            with self.assertRaisesRegex(ValueError, 'runtime HOLD'):
                current.CurrentReadSource(self)
            parent.assert_not_called()
        component = current.CurrentReadSource.__new__(current.CurrentReadSource)
        with patch.object(original.CurrentReadCodexTerminal, 'prepare',
                side_effect=AssertionError('engine before HOLD')) as parent:
            with self.assertRaisesRegex(ValueError, 'runtime HOLD'):
                component.prepare()
            parent.assert_not_called()


    def test_foreign_manifest_or_caller_tuple_never_lifts_runtime_hold(self):
        # No admitted manifest, historical tuple or caller opt-in can lift this
        # unconditional current-runtime HOLD.
        with patch.object(current,'source_binding',return_value={'actual_artifacts':{'cli':'/foreign/cli'},
                'runtime_approved':True}) as read, patch.dict(os.environ,{'CF_PUBLIC_READ_CURRENT':'1'}):
            with self.assertRaisesRegex(ValueError,'runtime HOLD'):current.require_runtime()
            read.assert_not_called()

    def test_protocol_projection_refuses_foreign_bytes_and_keeps_complete_original_body(self):
        path=current.ROOT/'tests/fixtures/f03f_feedback_read/hold_codex.py'
        def read(target):
            self.assertEqual(target,path);return PROTOCOL
        with patch.object(Path,'read_bytes',new=read):
            projected=current.current_protocol(PROTOCOL)
            self.assertEqual(projected,PROTOCOL.replace(b"VERSION = '0.172.0'",b"VERSION = '0.173.0'"))
            for changed in (PROTOCOL+b'\n',PROTOCOL.replace(b'0.172.0',b'0.171.0'),projected):
                with self.subTest(raw=changed),self.assertRaisesRegex(ValueError,'protocol differs'):
                    current.current_protocol(changed)

    def test_material_assertions_reject_old_runtime_scope_and_unaccepted_records(self):
        def check(value,records):
            def read(path):
                self.assertEqual(path.parent,Path('/unit/materials'))
                return admission.canonical(records[path.name])
            with patch.object(Path,'read_bytes',new=read), \
                 patch.object(current.installed_workflow_state,'validate',return_value=None):
                return value.require_materials()
        value,records=materials(self)
        self.assertEqual(check(value,records),records['reservation.json'])
        mutations=(lambda v,r:r['reservation.json']['configured'].update(selected_runtime='codex-app-server@0.172.0'),
            lambda v,r:r['outer-request.json']['scope'].update(workspace='/foreign'),
            lambda v,r:r['reservation.json'].update(attempted=False),
            lambda v,r:r['reservation.json']['configured'].update(bound=False),
            lambda v,r:r['reservation.json']['configured'].update(selected_role='foreign'),
            lambda v,r:r['reservation.json']['workflow'].update(expected_identity='foreign'),
            lambda v,r:r['reservation.json']['binding'].update(request_inputs_digest='0'*64),
            lambda v,r:r['outer-request.json']['scope'].update(original_root='/foreign'),
            lambda v,r:r['outer-request.json']['scope'].update(request_id='foreign'),
            lambda v,r:r['package-receipt.json'].update(identity='foreign'),
            lambda v,r:r['private-request.json'].update(original='foreign'),
            lambda v,r:v.receipt['material_captures'][0]['records']['reservation.json'].update(status='error'))
        for index,mutate in enumerate(mutations):
            value,records=materials(self);mutate(value,records)
            with self.subTest(case=index),self.assertRaises(AssertionError):check(value,records)
