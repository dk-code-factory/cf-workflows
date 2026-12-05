"""Opt-in full no-custom structural preflight; no whole-main readiness claim.

The finite TEST host calls original MainTransport/dk_pr_fix.preflight. Engine
ports are actual cold APIs; no configured inspection, session or target runs.
Both host selectors remain unrun until their exact artifact proposal is accepted.
"""
import base64
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
import unittest

from cf_workflows import admission, dk_pr_fix, package, runtime_package
from scripts import check_package_build as build_check
from tests.selected_cold_fixture import cold_fixture, digest, snapshot
from tests.test_plan_admission_engine import SOURCE_FINGERPRINT

HOST = r'''import base64
import copy
import json
import os
from pathlib import Path
from cf_workflows import dk_pr_fix, installed_plans
from cf_workflows.installed_workflows import MainTransport

def dispatch(context, engine):
    # Exclusive fixed journal belongs to this owned cold fixture, never protocol stdout.
    path = Path(context['scope']['original_root']).parent/'default-cold-operations.jsonl'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(directory)
        finally: os.close(directory)
        def encode(value):
            if isinstance(value, bytes):
                return {'kind':'bytes','base64':base64.b64encode(value).decode('ascii')}
            raise TypeError('unsupported cold observation type')
        def capture(event):
            stream.write((json.dumps(event,ensure_ascii=False,allow_nan=False,default=encode)+'\n').encode())
            stream.flush();os.fsync(stream.fileno())
        try: return _dispatch(context, engine, capture)
        except BaseException as error:
            try: capture({'phase':'host_error','error':{'type':type(error).__name__,'message':str(error)}})
            except BaseException: pass  # Keep primary failure and earlier durable observations.
            raise


def _dispatch(context, engine, capture):
    calls, pures = [], []
    class ColdOnly:
        def observed(self, operation, request, invoke):
            number = len(calls)-1
            capture({'sequence':number,'phase':'request','operation':operation,'request':copy.deepcopy(request)})
            try: response = invoke()
            except BaseException as error:
                try: capture({'sequence':number,'phase':'error','operation':operation,
                              'error':{'type':type(error).__name__,'message':str(error)}})
                except BaseException: pass
                raise
            capture({'sequence':number,'phase':'response','operation':operation,'response':response})
            return response
        def read_asset(self, name):
            assert name == 'host/cf_workflows/source-installation.json', name
            calls.append({'operation': 'read_asset', 'name': name})
            return self.observed('read_asset', {'name':name}, lambda: engine.read_asset(name))
        def package_identity(self, **arguments):
            calls.append({'operation': 'package_identity', 'request': copy.deepcopy(arguments)})
            return self.observed('package_identity', arguments, lambda: engine.package_identity(**arguments))
        def inspect_workflow_pure_v1(self, *, workflow):
            assert workflow['intent']['scope']['skill'] == 'dk-pr-fix'
            calls.append({'operation': 'inspect_workflow_pure_v1'})
            captured = copy.deepcopy(workflow)
            result = self.observed('inspect_workflow_pure_v1', captured,
                lambda: engine.inspect_workflow_pure_v1(workflow=copy.deepcopy(workflow)))
            pures.append({'request': captured, 'response': copy.deepcopy(result)})
            return result
        def __getattr__(self, name):
            raise AssertionError('forbidden default cold engine operation: ' + name)

    scope = context['scope']
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    inputs = context['request']['inputs']
    assert set(inputs) == {'schema_version', 'kind', 'phase', 'request', 'configuration', 'invocation', 'deployment'}
    assert inputs['kind'] == 'cf-workflows-admission' and inputs['phase'] == 'inspect'
    assert inputs['configuration'] is inputs['invocation'] is None
    transport = MainTransport(context, ColdOnly(),
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, install=install)
    ledger = transport.deferred_ledger()
    try:
        result = dk_pr_fix.preflight(request=copy.deepcopy(inputs['request']), configuration=None,
            invocation=None, deployment=copy.deepcopy(inputs['deployment']), repository=repository,
            transport=transport, install=install, ledger=ledger)
        assert result['preflight'] == 'admitted', result
        assert result['structural'] == 'accepted' and result['semantic'] is None
        assert not any(result['snapshot']['custom'].values())
        assert ledger.ledger is None, 'default structural admission opened canonical Ledger'
        assert transport._validator_binding is transport._question_binding is None
        assert transport._packages == {}
        assert len(pures) == 2 and pures[0]['response'] == pures[1]['response']
        assert {k:v for k,v in pures[1]['request'].items() if k != 'expected_pure_identity'} == pures[0]['request']
        assert pures[1]['request']['expected_pure_identity'] == pures[0]['response']['identity']
        pure = transport.pure
        assert pure == pures[0]['response']
        assert pure['bound'] is True and pure['pending'] is True and pure['admitted'] is False
        assert pure['execution_authority'] == 'none'
        assert pure['boundaries'] and all(item['status'] == 'pending_execution_admission'
            for item in pure['boundaries'])
        assert transport.workflow['intent']['inputs'] == result['inputs']
        assert pure['inputs_digest'] == installed_plans.inputs_digest(result['inputs'])
        retained = transport.retained_root
        assert all(not (retained / name).exists() for name in
            ('semantic', 'sessions', 'workflows', 'outer-request.json', 'selected-proposals'))
        assert not (retained.parents[1] / 'configuration.sqlite3').exists()
        assert not (repository / '.agent-workflow').exists()
        return {'result': result, 'calls': calls, 'pures': pures,
            'workflow': transport.workflow, 'identity': transport.identity,
            'retained_root': str(retained), 'deferred_ledger_opened': False,
            'target_execution': 'not_requested', 'whole_main_readiness': 'not_checked'}
    finally:
        ledger.close()
'''


def request():
    return {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'inspect',
        'request': {'pr': 'https://github.com/fixture/one-leaf/pull/17',
            'instructions': 'Inspect the complete default fix graph without executing it.',
            'authorizations': {}}, 'configuration': None, 'invocation': None,
        'deployment': {'execution': {'mode': 'container',
            'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
            'agents': {'task': {'provider': admission.CODEX_PROVIDER,
                'sandbox': 'read-only', 'execution': {'mode': 'local'}}}}}}


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and
                     os.environ.get('CF_DEFAULT_PREFLIGHT_BINDING') and
                     os.environ.get('CF_DEFAULT_PREFLIGHT_RECEIPT'),
                     'requires a separately approved exact cold engine artifact')
class DefaultPreflightEngine(unittest.TestCase):
    def _case(self, host):
        destination = Path(os.environ['CF_DEFAULT_PREFLIGHT_RECEIPT'])
        receipt = {'host': host, 'commands': [], 'qualification': 'default-structural-preflight-only',
            'configured_inspection': None, 'semantic_validator': None, 'target_execution': None,
            'whole_main_readiness': None}
        with cold_fixture(self, prefix='default-cold-' + host + '-', receipt=receipt,
                          directory=destination.parent) as owned:
            base, command = owned['base'], owned['command']
            binding_path = Path(os.environ['CF_DEFAULT_PREFLIGHT_BINDING'])
            self.assertTrue(binding_path.is_absolute())
            binding = json.loads(binding_path.read_bytes())
            self.assertEqual(set(binding), {'engine_commit', 'source_fingerprint', 'engine_sha256',
                'consumer_tree', 'test_source_sha256', 'cold_fixture_sha256'})
            self.assertEqual(binding['engine_commit'], build_check.TOOLCHAIN_COMMIT)
            self.assertEqual(binding['source_fingerprint'], SOURCE_FINGERPRINT)
            for name in ('source_fingerprint', 'engine_sha256', 'test_source_sha256', 'cold_fixture_sha256'):
                self.assertRegex(binding[name], r'^[0-9a-f]{64}$')
            self.assertRegex(binding['consumer_tree'], r'^[0-9a-f]{40}$')
            self.assertEqual(binding['test_source_sha256'], digest(Path(__file__).read_bytes()))
            self.assertEqual(binding['cold_fixture_sha256'], digest(
                (Path(__file__).parent / 'selected_cold_fixture.py').read_bytes()))
            cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True))
            self.assertEqual(digest(Path(cli).read_bytes()), binding['engine_sha256'])
            self.assertTrue(destination.is_absolute() and not destination.exists())
            self.assertFalse(destination.resolve().is_relative_to(Path(__file__).resolve().parents[1]))
            self.assertFalse(destination.resolve().is_relative_to(base))
            owned['destination'] = destination
            tools = base / 'forbidden processes'
            tools.mkdir()
            marker = base / 'unexpected effect'
            for name in ('probe', 'codex', 'claude', 'node', 'gh', 'podman', 'docker', 'curl', 'wget'):
                path = tools / name
                path.write_text('#!/bin/sh\nprintf invoked >> ' + "'" + str(marker) + "'" + '\nexit 91\n')
                path.chmod(0o700)
            owned['environment'] = {'PATH': str(tools), 'HOME': str(base / 'absent home'),
                'XDG_CONFIG_HOME': str(base / 'absent configuration'),
                'XDG_STATE_HOME': str(base / 'owned state'), 'TMPDIR': str(base),
                'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
                'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable}
            # Read-only Git binds this exact consumer before any artifact command.
            source_root = Path(__file__).resolve().parents[1]
            git_environment = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
            git_environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
            for arguments, expected in ((['rev-parse', 'HEAD^{tree}'], binding['consumer_tree']),
                                         (['status', '--porcelain=v1'], '')):
                remaining = min(owned['work_end'], owned['prior_end'] or owned['work_end']) - time.monotonic()
                self.assertGreater(remaining, 0)
                actual = subprocess.run(['git', *arguments], cwd=source_root, env=git_environment,
                    capture_output=True, text=True, check=True, timeout=min(2, remaining)).stdout.strip()
                self.assertEqual(actual, expected)
            metadata = json.loads(command([cli, 'version'], base, 2))
            self.assertEqual((metadata['commit'], metadata['source_fingerprint'], metadata['dirty']),
                (build_check.TOOLCHAIN_COMMIT, SOURCE_FINGERPRINT, 'false'))
            source = runtime_package.stage(base / 'source')
            (source / 'host/main.py').write_text(HOST)
            dk_pr_fix.write_closure(source)
            staged = snapshot(source)
            generated = base / 'generated'
            command([cli, 'plugin', 'build', '--target', host, '--output', str(generated), str(source)], base, 12)
            self.assertEqual(snapshot(source), staged)
            install = base / 'relocated installation'
            shutil.copytree(generated / 'cf-workflows/plugins/cf-workflows', install)
            descriptor = package.parse_descriptor((source / 'plugin.yaml').read_bytes())
            binding_entry = next(item for item in descriptor['skills'] if item['name'] == 'dk-pr-fix')
            self.assertEqual(json.loads((install / 'dispatchers/dk-pr-fix.json').read_bytes()),
                package.dispatcher_manifest(source, binding_entry, build_modes=True))
            self.assertEqual(package.parse_descriptor((install / 'plugin.yaml').read_bytes())['hosts'], [host])
            self.assertEqual((install / 'workflows/main.yml').read_bytes(),
                             (source / 'workflows/main.yml').read_bytes())
            repository = base / 'repository'
            repository.mkdir()
            (repository / 'agents.yml').write_text('agent-runtime: task\nagents:\n  task:\n'
                '    provider: codex-app-server\n    model: gpt-5.4\n    sandbox: read-only\n'
                '    command: ' + json.dumps(str(tools / 'probe')) + '\n'
                '    authentication: {mode: native}\n')
            document = base / 'request.json'
            document.write_text(json.dumps(request()))
            before = [snapshot(install), snapshot(repository)]
            actual = json.loads(command([cli, 'plugin', 'dispatch', '--plugin-root', str(install),
                '--workspace', str(repository), '--request-id', 'default-cold-' + host,
                '--request-file', str(document), 'dk-pr-fix'], repository, 45))
            self.assertEqual(actual['result']['preflight'], 'admitted')
            self.assertEqual(actual['result']['structural'], 'accepted')
            self.assertIsNone(actual['result']['semantic'])
            self.assertFalse(actual['deferred_ledger_opened'])
            self.assertEqual(actual['target_execution'], 'not_requested')
            self.assertEqual(actual['whole_main_readiness'], 'not_checked')
            self.assertEqual({item['operation'] for item in actual['calls']},
                {'read_asset', 'package_identity', 'inspect_workflow_pure_v1'})
            self.assertEqual(actual['pures'][0]['response'], actual['pures'][1]['response'])
            pure = actual['pures'][0]['response']
            self.assertEqual((pure['bound'], pure['pending'], pure['admitted']), (True, True, False))
            self.assertEqual(pure['execution_authority'], 'none')
            self.assertTrue(pure['boundaries'])
            self.assertEqual(before, [snapshot(install), snapshot(repository)])
            self.assertFalse(marker.exists())
            self.assertFalse((repository / '.agent-workflow').exists())
            self.assertFalse(list((base / 'owned state').rglob('configuration.sqlite3')))
            self.assertFalse(list((base / 'owned state').rglob('sessions.sqlite3')))
            self.assertTrue(all(not (base / name).exists() for name in ('absent home', 'absent configuration')))
            journal = base/'default-cold-operations.jsonl'
            raw_journal = journal.read_bytes()
            self.assertTrue(stat.S_ISREG(journal.lstat().st_mode) and journal.stat().st_nlink == 1)
            self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
            receipt.update(success=True, result=actual, binding=binding, engine=metadata,
                operation_journal={'relative':journal.name, 'sha256':digest(raw_journal),
                    'base64':base64.b64encode(raw_journal).decode()},
                helper_sha256=binding['cold_fixture_sha256'], test_source_sha256=binding['test_source_sha256'],
                host_driver_sha256=digest(HOST.encode()), input_sha256=digest(document.read_bytes()),
                main_workflow_sha256=digest((source / 'workflows/main.yml').read_bytes()))

    def test_codex_no_custom_original_main_preflight(self):
        self._case('codex')

    def test_claude_no_custom_original_main_preflight(self):
        self._case('claude')
