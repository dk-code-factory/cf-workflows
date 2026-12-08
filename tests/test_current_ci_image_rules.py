"""Current-CI receipt, deadline carrier and derived helper rules over literals."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import current_ci_image as image
from tests import current_ci_image_component as component
from tests.current_ci_image_component import verify_deadline_records, derived_helper

PRODUCER = b'already acquired current image producer bytes'
SOURCES = {image.SOURCE + name: {'sha256': image.sha(name.encode()), 'bytes': len(name)}
           for name in image.NAMES}


def receipt():
    return {'schema_version':1,'kind':image.FORMAT,
        'parent':{'image_id':image.PARENT_ID,'reference':image.PARENT_REF},
        'source_files':copy.deepcopy(SOURCES),'recipe_sha256':image.sha(image.recipe().encode()),
        'producer_sha256':image.sha(PRODUCER),'image_id':'sha256:'+'a'*64,
        'reference':'localhost/cf-ci-grant-current@sha256:'+'b'*64,
        'image':{'Id':'a'*64,'RepoDigests':['localhost/cf-ci-grant-current@sha256:'+'b'*64]},
        'podman_info':{'host':{'security':{'rootless':True},'serviceIsRemote':False},
            'store':{'graphDriverName':'overlay','graphOptions':{}}},
        'content_files':image.content_files(SOURCES),'network':'none','transport_executed':False}


class CurrentCIImageRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('current CI image rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)

    def test_no_helper_or_recovery_can_extend_original_cli_end_or_replace_scope(self):
        cli = [dict(end_ns=1000, component_end_monotonic=.000002, timeout_seconds=30,
                    started_monotonic=0.0, monotonic_before_ns=100, monotonic_after_ns=101, boot_id='original')]
        snapshots = [dict(version=1, clock='linux-clock-monotonic-v1', end_ns=999, boot_id='original')]
        context = {'run_id': 'helper', 'execution_fingerprint': 'secret', 'credential_refs': {'x':'y'}}
        request = dict(phase='execute',context=context,runtime_owner=dict(run_id='helper',generation=1))
        request['caller_deadline'] = dict(version=1,clock='linux-clock-monotonic-v1',end_ns=998,
            scope=dict(phase='execute',context={'run_id':'helper'},runtime_owner=request['runtime_owner']))
        observation = dict(caller_deadline=request['caller_deadline'],monotonic_before_ns=500,monotonic_after_ns=501)
        self.assertEqual(verify_deadline_records(cli,snapshots,[(request,observation)])['max_helper_end_ns'],998)
        for changed in (1000, True):
            injured=copy.deepcopy(request);injured['caller_deadline']['end_ns']=changed
            with self.assertRaises(ValueError): verify_deadline_records(cli,snapshots,[(injured,observation)])
        injured=copy.deepcopy(request);injured['caller_deadline']['scope']['runtime_owner']={'run_id':'helper','generation':2}
        with self.assertRaises(ValueError): verify_deadline_records(cli,snapshots,[(injured,observation)])
        with self.assertRaises(ValueError): verify_deadline_records(cli,snapshots+[dict(snapshots[0],end_ns=1000)],[(request,observation)])
        # A real ordered-child snapshot omitted this field in the retained run.
        # Absence is an explicit failed proof, never a skipped row or KeyError.
        for missing in ([None], [snapshots[0], None]):
            with self.subTest(snapshot_schema=missing), self.assertRaisesRegex(ValueError,'admitted original end changed'):
                verify_deadline_records(cli,missing,[(request,observation)])


    def test_closed_SCRIPTED_source_recipe_and_content_injuries_refuse(self):
        value=receipt()
        def read(path):
            self.assertEqual(path,Path(image.__file__))
            return PRODUCER
        with patch.object(image,'source_files',side_effect=lambda:copy.deepcopy(SOURCES)), \
             patch.object(Path,'read_bytes',new=read):
            self.assertIs(image.checked(value),value)
            cases=(lambda v:v.update(extra=True),lambda v:v.update(schema_version=True),
                lambda v:v.update(network='host'),lambda v:v.update(transport_executed=True),
                lambda v:v.update(recipe_sha256='0'*64),lambda v:v.update(producer_sha256='0'*64),
                lambda v:v['source_files'][image.SOURCE+'fake_gh.py'].update(sha256='0'*64),
                lambda v:v['content_files']['/bin/gh'].update(mode=0o777),
                lambda v:v['podman_info']['host']['security'].update(rootless=False),
                lambda v:v['podman_info']['host'].update(serviceIsRemote=True),
                lambda v:v['podman_info']['store'].update(graphDriverName='foreign'),
                lambda v:v['podman_info']['store'].update(graphOptions={'overlay.mount_program':'foreign'}),
                lambda v:v['image'].update(RepoDigests=[]),lambda v:v['image'].update(Id='f'*64),
                lambda v:v.update(image_id='foreign'),lambda v:v.update(reference='foreign'),
                lambda v:v['parent'].update(image_id='sha256:'+'f'*64))
            for index,mutate in enumerate(cases):
                changed=copy.deepcopy(value);mutate(changed)
                with self.subTest(case=index),self.assertRaises(ValueError):image.checked(changed)

    def test_derived_helper_requires_single_original_markers_and_refuses_rederivation(self):
        raw=b'helper:\n      protocol: action-v1\n      - /actions/helpers/action.py\n'
        self.assertEqual(derived_helper(raw),b'helper:\n      protocol: action-v1\n'
            b'      caller-deadline: original-context-v1\n      - /actions/helpers/current_ci_ingress.py\n')
        for changed in (raw.replace(b'      protocol: action-v1\n',b''),
                raw+raw,raw.replace(b'      - /actions/helpers/action.py\n',b''),derived_helper(raw)):
            with self.subTest(raw=changed),self.assertRaises(ValueError):derived_helper(changed)

    def test_current_engine_rejects_changed_closed_bundle_before_CLI_read(self):
        original={'build':{'commit':'1f3c991604866064df7b1d4b0d818578b365bd68'},'key':'a'*64}
        frozen={'bundle':copy.deepcopy(original),'engine_identity':{'commit':original['build']['commit'],'version':'0.2.19'},
                'released':False,'application_runtime_qualified':False}
        cli,bundle=Path('/unit/agent-workflow'),Path('/unit/bundle')
        def resolve(path,strict=False):
            self.assertIn(path,(cli,bundle))
            self.assertTrue(strict)
            return path
        with patch.dict(component.os.environ,{'CF_PLAN_ENGINE':str(cli),'CF_F03F_BUNDLE':str(bundle)}), \
             patch.object(component,'engine_binding',return_value=frozen) as binding, \
             patch.object(Path,'resolve',new=resolve), \
             patch.object(component.engine_artifacts,'_load',side_effect=lambda *args,**kwargs:copy.deepcopy(original)) as load:
            self.assertIs(component.current_engine(),frozen)
            self.assertEqual(load.call_count,2)
            changed=copy.deepcopy(frozen);changed['bundle']['build']['commit']='0'*40
            binding.return_value=changed;load.reset_mock()
            with self.assertRaisesRegex(ValueError,'differs from fixed component'):component.current_engine()
            load.assert_called_once_with(bundle)
