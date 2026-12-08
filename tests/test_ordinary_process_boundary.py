"""Pure closed IPC/source controls; no guardian or provider is run here."""
import ast
import copy
import json
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

import dk_pr_fix
import action
from prfix import capture, core, ordinary_process as process, runtime_controls as rc
import test_runtime_component_controls as wire


class OrdinaryProcessSource(unittest.TestCase):
    def envelope(self,operation='prepare',phase='execute'):
        value=wire.envelope();value['phase']=phase
        value['input']={'operation':operation,'payload':{}}
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':time.monotonic_ns()+4_000_000_000,
            'scope':{'phase':phase,'context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},'runtime_owner':value['runtime_owner']}}
        return value


    def test_no_capsule_keeps_original_body_and_body_is_not_copied(self):
        with patch.object(Path,'exists',return_value=False),patch.object(action,'_handle',return_value='legacy') as body, \
                patch.object(process,'invoke',side_effect=AssertionError('legacy process optin')):
            self.assertEqual(action.handle('invoke',self.envelope()),'legacy');body.assert_called_once()
        # The settled shared body also includes repository/iteration routes;
        # those additions are independent of this fixed process boundary.
        tree=ast.parse(Path(action.__file__).read_bytes())
        self.assertEqual(sum(isinstance(n,ast.FunctionDef) and n.name=='_handle'
                             for n in tree.body),1)
        self.assertEqual(len(body.call_args.args),4)
        self.assertEqual(body.call_args.args[0],'invoke')
        self.assertIsNone(body.call_args.args[2]);self.assertIsNone(body.call_args.args[3])




    def test_child_is_fixed_isolated_entry_without_recursion_or_environment_bypass(self):
        root=Path(action.__file__).parent;tree=ast.parse((root/'ordinary_child.py').read_bytes())
        self.assertEqual(sum(isinstance(n,ast.Call) and ast.unparse(n.func)=='action._handle' for n in ast.walk(tree)),1)
        self.assertFalse(any(isinstance(n,ast.Call) and ast.unparse(n.func) in ('action.handle','action.main','eval','exec') for n in ast.walk(tree)))
        self.assertNotIn('getenv',(root/'ordinary_child.py').read_text());self.assertNotIn('os.environ',(root/'ordinary_child.py').read_text())
        with patch.object(capture,'_guardian',create=True),self.assertRaises(ValueError):capture._run_original_helper(root,'foreign',b'{}',time.monotonic()+1)
        with patch.object(process,'_guardian',side_effect=AssertionError('expired guardian consulted')),self.assertRaises(TimeoutError):capture._run_original_helper(root,'invoke',b'{}',time.monotonic()-1)
