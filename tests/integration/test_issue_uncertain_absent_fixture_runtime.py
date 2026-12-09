"""Tests that require the real agent-workflow engine."""
from test_issue_uncertain_absent_fixture import *
import os
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import test_issue_unknown_absent_restore as retained
import test_issue_uncertain_absent_rules as rule_values
from cf_workflows import recovery
from tests import issue_scripted_artifacts as scripted
from prfix import capture,core,issue_deadline,issue_disposition as disposal,runtime_controls as runtime
import test_issue_uncertain_absent_fixture as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'),
    'requires exact genuine common/derivative artifact closure; mandatory component prerequisite')
class ActualArtifacts(unittest.TestCase):
    def test_e613_common_artifact_binding_is_actual_and_derivative_stays_held(self):
        import hashlib
        from tests import issue_uncertain_absent_artifacts as artifacts
        profile,common,derived,receipt,version=artifacts.require_disposition_artifacts()
        self.assertEqual(version,'0.2.20')
        self.assertEqual(receipt['commit'],'e6130f84ef893bff105eed467641ff18b46e50af')
        self.assertEqual(common['cli']['sha256'],'a0ab723a62f5994bfc6251d17cbd8ed63585e8a6bdcf7e829a330c94b0302d3e')
        self.assertEqual(derived['tuple']['sha256'],'8d1e026cab609cdbb99c6f987e2499f8cdd10ca8309c754269f2d57c554c1dad')
        self.assertEqual(derived['controller']['sha256'],'ca0d6dbe1f5c370cbfcd6ea1cef7a793eaed8f6df37daf5d72e84787d570e4e8')
        self.assertEqual(derived['controller_receipt']['sha256'],'a2d222c8e3157227854f03ab39c6f7209e1c17a752807c070e0c682af29c88be')
        self.assertEqual(derived['coordinator_verification']['sha256'],'7efab677ebbb75f9974005c2cae1328878fad4a86b356be09b0f496cb52d0261')
        tuple_value=json.loads(Path(derived['tuple']['path']).read_bytes())
        self.assertEqual(tuple_value['common_tuple_sha256'],'064694ec4908904e8e325421f0f42f5018698a64b489bd1571421bf2e95e6bc6')
        self.assertFalse(profile['runtime_execution_authorized']);self.assertEqual(profile['status'],'source-ready-awaiting-runtime-approval')
        self.assertEqual(profile['public_disposal'],'held-unregistered')
        actual={name:hashlib.sha256((artifacts.ROOT.parent/'f4_disposition'/name).read_bytes()).hexdigest()
            for name in ('controller.go','controller_test.go','bridge.go')}
        actual.update({name:hashlib.sha256((artifacts.ROOT/name).read_bytes()).hexdigest()
            for name in ('helper.py','provider.py','reports.py','lost_ack.py')})
        actual['runtime_test.py']=hashlib.sha256((artifacts.ROOT/'original_engine.py').read_bytes()).hexdigest()
        self.assertEqual(receipt['fixture_sources'],actual)
