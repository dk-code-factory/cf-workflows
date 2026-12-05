"""Actual host staging to original G1 snapshot; pure low-level ports SCRIPTED."""
import copy
import hashlib
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from test_installed_main_adapter import MainCase
from test_installed_repository_drafting import RepositoryEngine, ENTRY
from cf_workflows import admission, dk_pr_fix, drafting, installed_dispatch
import dk_pr_fix as helper_path
import action
from prfix.core import read_artifact


class StagedRepositoryRequest(MainCase):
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

    def test_genuine_host_stage_request_is_accepted_by_the_original_main_snapshot(self):
        result = installed_dispatch.dispatch(self.context,self.engine)
        self.assertEqual(result['status'],'admitted',result)
        prepared = result['admission']
        reference = dk_pr_fix.stage_request(prepared)
        namespace = Path(prepared['state']['namespace'])
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}), \
                patch.object(action,'GitHub',side_effect=AssertionError('snapshot cannot construct PR provider')):
            value = action.handle('invoke',{'protocol':'action-v1','phase':'execute',
                'context':{'operation_key':'original-host-snapshot','execution_fingerprint':'public-repository-source'},
                'input':{'operation':'snapshot_request','payload':{'request':reference,'entry':'dk-commit-message'}}},self.repo)
            retained = read_artifact(self.repo,value['result']['output']['snapshot'])
        self.assertEqual(retained,self.request)
        self.assertEqual(prepared['state']['request_document'],self.request)
        self.assertEqual(prepared['inputs']['request'],reference)
        self.assertEqual(reference,'requests/'+hashlib.sha256(admission.canonical(self.request)).hexdigest()+'.json')
        self.assertEqual((namespace/reference).read_bytes(),admission.canonical(self.request))
        self.assertEqual(self.engine.started,[])
        self.assertFalse(list(namespace.rglob('*.sqlite*')))

    def test_nonempty_authorization_and_effective_writes_refuse_before_projection(self):
        result = installed_dispatch.dispatch(self.context,self.engine)
        self.assertEqual(result['status'],'admitted',result)
        snapshot = result['admission']['snapshot']
        for injury in ('authorization','effective_write'):
            changed = copy.deepcopy(snapshot)
            if injury == 'authorization':
                changed['request']['authorizations']={'push':{'request_id':'foreign','instruction':'push','source':'fixture'}}
            else:
                changed['permissions']['push']['effective']=True
            with self.subTest(injury=injury),self.assertRaises(admission.AdmissionError):
                drafting._repository_projection(changed)
        original = dk_pr_fix.workflow_projection(snapshot,repository_only=True)
        self.assertEqual(original['request_document']['authorizations'],{})
        self.assertEqual(original['inputs']['request'],original['request_reference'])
