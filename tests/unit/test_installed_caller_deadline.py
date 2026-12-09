"""Finite current-invocation deadline controls; no live engine/provider."""
import copy
from fractions import Fraction
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from cf_workflows import admission
from cf_workflows.installed_sessions import EngineTransport
from tests.installed_session_component import Leaf

class CallerDeadline(unittest.TestCase):
    def context(self):
        scope = dict(version=1, request_id='original-request', request_digest='a'*64,
            skill='dk-commit-message', workspace='/original-workspace', original_root='/original-install',
            original_digest='b'*64, host_digest='c'*64)
        return dict(scope=scope, skill=scope['skill'], package_digest=scope['original_digest'],
                    host_digest=scope['host_digest'])

    def port(self):
        port = EngineTransport.__new__(EngineTransport)
        port.context = self.context()
        port._caller_deadline = dict(version=1, clock='linux-clock-monotonic-v1', end_ns=2_000_000_000,
                                     scope=copy.deepcopy(port.context['scope']))
        return port

    def test_missing_expired_foreign_and_closed_types_before_reader(self):
        original=self.port()._caller_deadline
        injuries=[None]
        for field,value in [('version',True),('end_ns',True),('end_ns',2.0),('end_ns',1<<63),
                            ('end_ns',0),('clock','realtime'),('scope',{})]:
            bad=copy.deepcopy(original); bad[field]=value; injuries.append(bad)
        for field in original['scope']:
            bad=copy.deepcopy(original)
            bad['scope'][field]=True if field=='version' else 'foreign'
            injuries.append(bad)
        for bad in injuries:
            with self.subTest(bad=bad), patch('cf_workflows.installed_sessions.sys.platform','linux'), patch(
                    'cf_workflows.installed_sessions.time.clock_gettime_ns',return_value=1_000_000_000):
                port=self.port();port._caller_deadline=bad
                launched=[]
                with self.assertRaises(admission.AdmissionError):
                    port.caller_budget()
                    launched.append('reader')
                self.assertEqual(launched,[])
        with patch('cf_workflows.installed_sessions.sys.platform','linux'), patch(
                'cf_workflows.installed_sessions.time.clock_gettime_ns',return_value=2_000_000_000):
            with self.assertRaises(admission.AdmissionError): self.port().caller_budget()

    def test_elapsed_remainder_and_owned_argv_default(self):
        port=self.port()
        with patch('cf_workflows.installed_sessions.sys.platform','linux'), patch(
                'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=[1_000_000_000,1_000_000_000,1_750_000_000,1_750_000_000]):
            self.assertEqual(port.caller_budget(),1.0)
            self.assertEqual(port.caller_budget(),0.25)
        leaf=Leaf.__new__(Leaf);leaf.deadline=45.0
        argv=('plugin','dispatch','--request-id','original-request','dk-commit-message')
        self.assertIs(leaf._dispatch_argv(argv,20.0,30.0),argv)
        leaf.propagate_caller_deadline=True
        info=SimpleNamespace(implementation='clock_gettime(CLOCK_MONOTONIC)')
        with patch('tests.installed_session_component.sys.platform','linux'), patch(
                'tests.installed_session_component.time.get_clock_info',return_value=info), patch(
                'tests.installed_session_component.time.clock_gettime_ns',return_value=20_000_000_000):
            bound=leaf._dispatch_argv(argv,20.0,30.0)
            self.assertEqual(bound[:4],('plugin','dispatch','--caller-end-monotonic-ns','45000000000'))
            self.assertEqual(bound[4:],argv[2:])
            small=leaf._dispatch_argv(argv,20.0,0.1)
            self.assertLessEqual(int(small[3]),Fraction.from_float(20.0+0.1)*1_000_000_000)
