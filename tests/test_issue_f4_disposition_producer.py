"""Finite source controls only; named Go controls await a qualified F4 archive."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from tests import issue_f4_disposition_producer as producer


class F4DispositionProducer(unittest.TestCase):
    def test_exact_three_overlay_files_and_original_capability_lifecycle(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'overlay';record=producer.sources(root)
            self.assertEqual(set(record),{'controller.go','controller_test.go','bridge.go'})
            self.assertEqual(set(p.name for p in root.iterdir()),set(record))
            for name,sha in record.items():
                self.assertEqual(sha,hashlib.sha256((producer.SOURCE/name).read_bytes()).hexdigest())
        bridge=(producer.SOURCE/'bridge.go').read_text()
        self.assertIn('e.newTaskStateService(ctx)',bridge)
        self.assertIn('service.capability(ctx, request.Phase, request.Context)',bridge)
        self.assertLess(bridge.index('defer func()'),bridge.index('defer revoke()'))
        self.assertIn('request.CallerDeadline, descriptor)',bridge)
        self.assertNotIn('context.Background()',bridge)

    def test_separate_boundary_keeps_original_four_argv_path_and_closed_docker_scope(self):
        raw=(producer.SOURCE/'controller.go').read_text()
        original=(producer.SOURCE/'original_controller.go').read_text()
        self.assertIn('return "cf-issue-disposition-fixed-docker-fixture-v1"',raw)
        old_guard='len(step.Argv) != 4 || step.Argv[0] != "python3" || step.Argv[1] != "-B" || step.Argv[2] != "/actions/helpers/action.py"'
        self.assertIn(old_guard,original);self.assertIn(old_guard,raw)
        for expected in ('job != "finalize_assessments" || j.Container != nil',
                         'step.Uses != fixedDocker || len(step.Argv) != 0',
                         'step.Protocol != workflows.ContainerActionV1',
                         'step.CallerDeadline != workflows.OriginalContextDeadlineV1',
                         'step.Effect != workflows.ActionExternalMutation',
                         '[]string{"helpers/", "agents/", "native.yml"}',
                         'map[string]any{"entrypoint": "python3", "args": "-B /actions/helpers/action.py invoke"}',
                         'r.Uses != uses','b.executor.RunIssueFixtureHook(ctx, r,'):
            self.assertIn(expected,raw)
        self.assertIn('map[string]string{"finalize": "issue_alternatives_finalize", "commit_finalization": "issue_alternatives_commit_finalization", "dispose": "issue_alternatives_dispose_finalized"}',raw)
        self.assertIn('step.NativeHandles != "inspect-prior-finalizer-v1" || step.FinalizerStep != "finalize"',raw)
        # Construction/configuration and real subprocess invocation stay exact;
        # only the finite boundary decoder differs from the reviewed common AUTH.
        self.assertEqual(raw[raw.index('func run() error'):],original[original.index('func run() error'):])
        command='exec.CommandContext(ctx, b.python, "-I", "-B", b.driver, b.spec, operation, socket)'
        self.assertIn(command,raw);self.assertIn(command,original)

    def test_meaningful_go_injuries_are_retained_without_running_or_building(self):
        raw=(producer.SOURCE/'controller_test.go').read_text()
        for name in ('TestOriginalFourArgvOperationPathUnchanged','TestOnlyThreeFixedDockerActions',
                     'TestConfiguredServerPreservesOperationalLimits'):
            self.assertIn('func '+name+'(',raw)
        for injury in ('s.ID = "other"','s.Uses = "docker://foreign"',
                       's.Argv = []string{"python3"}','s.Files = []string{"helpers/"}',
                       's.CallerDeadline = ""','s.Protocol = ""',
                       's.Effect = workflows.ActionReadOnly','s.NativeHandles = "foreign"',
                       's.FinalizerStep = "foreign"','"foreign job accepted"',
                       '"shared container accepted"'):
            self.assertIn(injury,raw)
