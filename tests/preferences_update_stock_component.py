"""One private current-stock adapter for the original exact-ID UPDATE exercise.

Only the local SDK peer is SCRIPTED. Artifact reads confer no runtime grant.
The original E613 fixture and unconditional HOLD remain unchanged.
"""
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import time
import unittest

from cf_workflows import dk_pr_fix, package, runtime_package
from tests import preferences_update_component as original
from tests import preferences_update_stock_artifacts as stock
from tests.preferences_update_component import RetainedUpdateDirectory, recorded_run
from tests.test_installed_dispatch_engine_runtime import read_only, writable

TOKEN = 'preferences-exact-id-update-stock-647472-v1'
SOURCE = Path(__file__).resolve().parent / 'fixtures/preferences_update/stock-source.json'
SOURCE_RECORD = {'sha256': '171f32daf26ef25afd7dba4aa80c7ce058f9d481f9d3fa6f4894a9f63d633ba8', 'size': 70829, 'mode': 420, 'uid': 1000, 'gid': 1000, 'nlink': 1}


def source_contract():
    value = stock._json(stock._read({'path': str(SOURCE), **SOURCE_RECORD}))
    assert set(value) == {'format', 'component', 'runtime_qualified', 'release_qualified', 'bounds', 'files'}
    assert value['format'] == 'preferences-exact-id-update-stock-source-v1'
    assert value['component'] == TOKEN
    assert value['runtime_qualified'] is value['release_qualified'] is False
    assert value['bounds'] == original.BOUNDS
    assert value['files'] and type(value['files']) is dict
    root = Path(__file__).resolve().parents[1]
    for name, record in value['files'].items():
        relative = Path(name)
        assert not relative.is_absolute() and relative.as_posix() == name
        assert all(part not in ('.', '..', '.git') for part in relative.parts)
        stock._read({'path': str(root / relative), **record})
    return value


def qualified_inputs():
    # The original owned source contract remains mandatory on the current tree.
    original.contract()
    assert os.environ.get('CF_PREFERENCES_UPDATE_STOCK_COMPONENT') == '1', 'exact private UPDATE opt-in required'
    before = source_contract()
    fixed = stock.qualified_inputs(os.environ)
    assert source_contract() == before, 'current source changed during qualification'
    return fixed


class StockPreferenceUpdateFixture(original.PreferenceUpdateFixture):
    def setUp(self):
        self.fixed_inputs = qualified_inputs()  # Genuine current artifact admission before effects.
        self.temp = RetainedUpdateDirectory()
        self.base = Path(self.temp.name).resolve()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(writable, self.base)
        self.previous_alarm_handler = signal.getsignal(signal.SIGALRM)
        self.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        self.alarm_started = time.monotonic()
        self.addCleanup(self.restore_alarm)
        def deadline(_signum, _frame):
            raise TimeoutError('installed session fixture exceeded its 300-second local deadline')
        signal.signal(signal.SIGALRM, deadline)
        signal.setitimer(signal.ITIMER_REAL, 300)
        self.cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve())
        identity_result = recorded_run(self.base, 'version', [self.cli, 'version'], capture_output=True,
                                       text=True, timeout=30)
        identity_result.check_returncode()
        identity = json.loads(identity_result.stdout)
        fixed = qualified_inputs()
        self.assertEqual(fixed, self.fixed_inputs)
        artifacts = {'cli': Path(fixed['cli'])}
        expected = fixed['engine']
        self.assertEqual(self.cli, str(artifacts['cli']))
        self.assertEqual(identity, expected)
        self.tools = self.base / 'tools'
        self.tools.mkdir()
        self.forbidden = self.base / 'forbidden-effect'
        for name in ('probe', 'codex', 'claude', 'gh', 'docker', 'podman', 'curl', 'wget'):
            tool = self.tools / name
            tool.write_text('#!/bin/sh\nprintf called >> ' + repr(str(self.forbidden)) + '\nexit 91\n')
            tool.chmod(0o700)
        self.environment = {'PATH': str(self.tools), 'HOME': str(self.base / 'home'),
            'XDG_CONFIG_HOME': str(self.base / 'configuration'), 'XDG_STATE_HOME': str(self.base / 'state'),
            'XDG_CACHE_HOME': str(self.base / 'cache'), 'TMPDIR': str(self.base), 'LANG': 'C.UTF-8',
            'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable,
            'INSTALLED_FIXTURE_TOKEN': 'synthetic-private-value-no-live-credential'}
        for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME'):
            Path(self.environment[key]).mkdir(mode=0o700)


    def installed(self, host):
        version = qualified_inputs()['engine']
        staged = runtime_package.stage(self.base / ('staged ' + host))
        descriptor = staged / 'plugin.yaml'
        text = descriptor.read_text()
        self.assertEqual(text.count('engine-version: 0.2.15'), 1)
        descriptor.write_text(text.replace('engine-version: 0.2.15', 'engine-version: ' + version['version']))
        index = staged / runtime_package.MODULES / 'source-installation.json'
        record = json.loads(index.read_bytes())
        record['descriptor'] = descriptor.read_text()
        index.write_text(json.dumps(record, sort_keys=True, indent=2) + '\n')
        dk_pr_fix.write_closure(staged)
        dk_pr_fix.verify_installation(staged)
        output = self.base / ('built ' + host)
        completed = recorded_run(self.base, 'plugin-build', [self.cli, 'plugin', 'build', '--target', host, '--output', str(output), str(staged)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        installed = self.base / ('relocated package ' + host)
        shutil.copytree(output / 'cf-workflows/plugins/cf-workflows', installed)
        read_only(installed)
        binding = next(row for row in package.parse_descriptor(descriptor.read_bytes())['skills'] if row['name'] == self.public_skill)
        self.assertEqual(json.loads((installed / ('dispatchers/' + binding['name'] + '.json')).read_bytes()),
                         package.dispatcher_manifest(staged, binding, build_modes=True))
        return installed


    def workspace(self, host):
        workspace = super().workspace(host)
        bridge = workspace / 'bridge/bridge.mjs'
        raw = bridge.read_text()
        assert raw.count('0.3.332') == 2, 'original SDK332 bridge pair differs'
        bridge.write_text(raw.replace('0.3.332', '0.3.334'))
        metadata = bridge.parent / 'node_modules/@anthropic-ai/claude-agent-sdk/package.json'
        assert metadata.read_text() == '{"version":"0.3.332"}\n', 'original SDK package differs'
        metadata.write_text('{"version":"0.3.334"}\n')
        return workspace


def perform(case):
    fixture = StockPreferenceUpdateFixture('runTest')
    fixture.runTest = fixture.exercise_update
    result = unittest.TestResult()
    fixture.run(result)
    case.assertEqual(result.skipped, [], 'selected exact-ID stock case cannot skip')
    case.assertTrue(result.wasSuccessful(), repr(result.errors + result.failures))
