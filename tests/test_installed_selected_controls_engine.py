"""Opt-in genuine cold selected controls; no target or semantic session runs.

The generated TEST host invokes the original SelectedSemanticTransport. Every
receipt comes from the actual engine API. Both host targets use the existing
Codex no-child subset; this does not qualify Claude skills, children, native
consumption, configured semantic execution or the complete issue12/16 scope.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from cf_workflows import admission, dk_pr_fix, package, runtime_package
from scripts import run_test_pieces as runner

ENGINE_COMMIT = '892388848493d3b76b6b58beb7bb285e7b3100c4'
HOST = r'''import copy
import hashlib
from pathlib import Path
from cf_workflows import admission, dk_pr_fix, skills, installed_selected_state
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport, selected_binding
from cf_workflows.validator_binding import BindingError

def dispatch(context, engine):
    calls, components, pures = [], [], []
    class ColdOnly:
        def read_asset(self, name):
            assert name in ('host/cf_workflows/source-installation.json',
                            'host/cf_workflows/bootstrap/configuration-validator.toml'), name
            calls.append({'operation': 'read_asset', 'name': name})
            return engine.read_asset(name)
        def package_identity(self, **kw):
            calls.append({'operation': 'package_identity', 'request': copy.deepcopy(kw)})
            return engine.package_identity(**kw)
        def inspect_component_controls_v1(self, *, component):
            call = {'operation': 'inspect_component_controls_v1', 'request': copy.deepcopy(component)}
            calls.append(call)
            try:
                result = engine.inspect_component_controls_v1(component=component)
            except Exception as error:
                call['error'] = str(error)
                raise
            components.append({'request': copy.deepcopy(component), 'response': copy.deepcopy(result)})
            return result
        def inspect_plan_pure_v1(self, *, session):
            assert session['purpose'] in ('validation', 'clarification')
            assert session['native_role'] == 'configuration-validator'
            calls.append({'operation': 'inspect_plan_pure_v1', 'request': copy.deepcopy(session)})
            result = engine.inspect_plan_pure_v1(session=session)
            pures.append({'request': copy.deepcopy(session), 'response': copy.deepcopy(result)})
            return result
        def __getattr__(self, name):
            raise AssertionError('forbidden cold engine operation: ' + name)

    scope = context['scope']
    install, workspace = Path(scope['original_root']), Path(scope['workspace'])
    inputs = context['request']['inputs']
    assert set(inputs) == {'schema_version', 'kind', 'phase', 'request', 'configuration', 'invocation', 'deployment'}
    assert inputs['kind'] == 'cf-workflows-admission' and inputs['phase'] == 'inspect'
    roots = {'repository': workspace, dk_pr_fix.INSTALL_ROOT: install}
    port = ColdOnly()
    transport = SelectedSemanticTransport(context, port, roots=roots, install=install)
    result = transport.structural_admission(**{k: copy.deepcopy(inputs[k]) for k in
        ('request', 'configuration', 'invocation', 'deployment')},
        roles=dk_pr_fix.role_catalog(install), roots=roots)
    assert result['preflight'] == 'semantic_required', result
    assert result['structural'] == 'accepted' and result['semantic'] == 'blocked'
    target = transport._selected_target
    record = transport._selected_prepared['prepared']
    plan = skills.prepared_session_plan(record)
    [selected] = [item for item in plan['occurrences'] if item['skills']]
    [sibling] = [item for item in plan['occurrences'] if not item['skills']]
    verification = plan['verification']
    assert verification['sources'] == [selected['occurrence']] and verification['skills'] == []
    native = admission.load_json((Path(target['root']) / 'workflows/native.yml').read_bytes())
    assert native['jobs'][target['component']['job']]['steps'][0]['with']['skill']['input'] in target['inputs']
    # Inspect actual baseline dispatch coordinate/definitions retained by the
    # materializer. The verifier is the independent original plan's verifier.
    plain = []
    for binding in (sibling, verification):
        definition = binding['definition']
        assert native['jobs']['initial']['steps'][0]['with']['agent']['definitions'][definition] == 'agents/' + definition + '.yaml'
        component = copy.deepcopy(target['component'])
        component['job'] = 'initial'
        component['inputs'] = {'mode': 'initial', 'definition': definition,
            'turns': target['inputs']['turns'], 'task_input': {'task': {'id': binding['occurrence']}}}
        report = port.inspect_component_controls_v1(component=component)
        assert report['status'] == 'controls_admitted', report
        assert report['scoped']['skill_status'] == 'none', report
        assert report['execution_authority'] == 'none' and report['task_payload'] == 'not_validated'
        assert report['definition_sha256'] == hashlib.sha256(
            (Path(target['root']) / 'workflows/agents' / (definition + '.yaml')).read_bytes()).hexdigest()
        repeated = port.inspect_component_controls_v1(component={**copy.deepcopy(component),
            'expected_identity': report['identity']})
        assert repeated == report
        plain.append({'binding': binding, 'component': component, 'report': report})

    # Alter real requests/fixture configuration, never returned receipts.
    negatives = []
    def refused(name, component, *, reason=None, original_role=False):
        try:
            report = port.inspect_component_controls_v1(component=component)
        except Exception as error:
            assert not original_role, ('configured alternate-role inspection failed before its binding check', str(error))
            assert reason is not None and reason in str(error), (name, str(error))
            negatives.append({'name': name, 'request': component, 'error': str(error)})
        else:
            if original_role:
                # Another genuinely supported provider/role is not globally
                # forbidden. It still cannot satisfy this original selection.
                assert report['selected_role'] == component['native_role'], report
                try:
                    selected_binding(report, target=target, config=(workspace / 'agents.yml').read_bytes(),
                                     selected_role='task')
                except BindingError as error:
                    negatives.append({'name': name, 'request': component, 'response': report,
                                      'consumer_error': str(error)})
                else:
                    raise AssertionError('foreign role satisfied original selected binding')
            else:
                raise AssertionError((name, 'expected exact engine boundary refusal', report))
    foreign = copy.deepcopy(target['component'])
    [selection] = target['manifest']['bindings'].values()
    foreign['inputs'][selection['input_name']] = {'directory': str(workspace / 'supplied/lint')}
    refused('foreign_skill_directory', foreign, reason='foreign_component_skill_source')
    wrong_source = copy.deepcopy(target['component'])
    wrong_source['derived_component_file_sha256'] = '0' * 64
    refused('wrong_component_source', wrong_source, reason='component_file_identity_changed')
    wrong_role = copy.deepcopy(target['component'])
    wrong_role['native_role'] = 'configuration-validator'
    refused('wrong_selected_role', wrong_role, original_role=True)
    config_path = workspace / 'agents.yml'
    config = config_path.read_bytes()
    try:
        config_path.write_bytes(config.replace(b'model: gpt-5.4', b'model: changed-model', 1))
        assert config_path.read_bytes() != config
        changed = {**copy.deepcopy(target['component']), 'expected_identity': components[0]['response']['identity']}
        refused('changed_configuration_expected_identity', changed, reason='component_inspection_identity_changed')
    finally:
        config_path.write_bytes(config)
    # Validate genuine E2 Q/F/bytes and structural association with no engine
    # calls. No semantic slot, accepted ledger or target journal was created.
    saved, reopened, reopened_target, bundle, refs = installed_selected_state.load(
        transport.retained_root, transport._selected_record['key'], scope, inputs)
    assert reopened == record and reopened_target['manifest'] == target['manifest']
    assert saved['preparation_validation']['key'] == bundle['key'] and refs
    assert not (transport.retained_root / 'semantic').exists()
    assert not (transport.retained_root / 'workflows').exists()
    assert not (transport.retained_root / 'outer-request.json').exists()
    return {'result': result, 'calls': calls, 'components': components, 'pures': pures,
        'selected': selected, 'plain': plain, 'negatives': negatives,
        'target': target, 'proposal': saved, 'preparation': bundle,
        'retained_root': str(transport.retained_root), 'target_execution': 'not_requested'}
'''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(root):
    result = {}
    for path in sorted(root.rglob('*')):
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            result[path.relative_to(root).as_posix()] = [mode & 0o777, digest(path.read_bytes())]
        elif stat.S_ISDIR(mode):
            result[path.relative_to(root).as_posix()] = [mode & 0o777, None]
        else:
            raise AssertionError('nonregular cold fixture path: ' + str(path))
    return result


def finish_fixture(base, destination, receipt, *, disposable):
    """Release only this successful fixture after exact durable receipt readback."""
    receipt['base'] = str(base)
    receipt['base_disposal'] = 'eligible' if disposable else 'preserved'
    if destination is not None:
        raw = (json.dumps(receipt, indent=2) + '\n').encode()
        with destination.open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        if destination.read_bytes() != raw:
            raise ValueError('cold receipt readback differs')
        if disposable:
            shutil.rmtree(base)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'requires an explicitly approved current engine artifact')
class SelectedControlsEngine(unittest.TestCase):
    def _case(self, host):
        started = time.monotonic()
        work_end, cleanup_end = started + 45, started + 60
        prior_handler = signal.getsignal(signal.SIGALRM)
        prior_delay, prior_interval = signal.getitimer(signal.ITIMER_REAL)
        prior_end = started + prior_delay if prior_delay else None
        # Explicit ownership has no TemporaryDirectory finalizer: failure
        # evidence remains until a reviewer disposes this exact fixture.
        base = Path(tempfile.mkdtemp(prefix='selected-cold-' + host + '-')).resolve()
        process = None
        receipt = {'host': host, 'commands': [], 'qualification': 'cold-controls-only',
                   'configured_semantic_execution': None, 'native_consumption': None}
        def expired(_signum, _frame):
            raise TimeoutError('selected cold controls original case deadline expired')
        signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, max(.001, min(work_end, prior_end or work_end) - time.monotonic()))
        destination = None
        primary = None
        cleanup_deadline = None
        def begin_cleanup():
            nonlocal cleanup_deadline
            if cleanup_deadline is None:
                cleanup_deadline = min(cleanup_end, time.monotonic() + 15, prior_end or cleanup_end)
            signal.setitimer(signal.ITIMER_REAL, max(.001, cleanup_deadline - time.monotonic()))
        try:
            # Mandatory external exact-artifact binding. No source build,
            # fallback binary, historical pin or implicit execution opt-in.
            binding_path = Path(os.environ['CF_SELECTED_CONTROLS_BINDING'])
            self.assertTrue(binding_path.is_absolute())
            binding = json.loads(binding_path.read_bytes())
            self.assertEqual(set(binding), {'engine_commit', 'source_fingerprint', 'engine_sha256',
                                           'consumer_tree', 'test_source_sha256'})
            self.assertEqual(binding['engine_commit'], ENGINE_COMMIT)
            for name in ('source_fingerprint', 'engine_sha256', 'test_source_sha256'):
                self.assertRegex(binding[name], r'^[0-9a-f]{64}$')
            self.assertEqual(binding['test_source_sha256'], digest(Path(__file__).read_bytes()))
            cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True))
            self.assertEqual(digest(Path(cli).read_bytes()), binding['engine_sha256'])
            requested_receipt = Path(os.environ['CF_SELECTED_CONTROLS_RECEIPT'])
            self.assertTrue(requested_receipt.is_absolute() and not requested_receipt.exists())
            self.assertFalse(requested_receipt.resolve().is_relative_to(Path(__file__).resolve().parents[1]))
            destination = requested_receipt
            tools = base / 'forbidden processes'
            tools.mkdir()
            marker = base / 'unexpected effect'
            for name in ('probe', 'codex', 'claude', 'node', 'gh', 'podman', 'docker', 'curl', 'wget'):
                path = tools / name
                path.write_text('#!/bin/sh\nprintf invoked >> ' + "'" + str(marker) + "'" + '\nexit 91\n')
                path.chmod(0o700)
            environment = {'PATH': str(tools), 'HOME': str(base / 'absent home'),
                'XDG_CONFIG_HOME': str(base / 'absent config'), 'XDG_STATE_HOME': str(base / 'owned state'),
                'TMPDIR': str(base), 'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
                'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable}

            def command(argv, cwd, limit):
                nonlocal process
                remaining = min(work_end, prior_end or work_end) - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('cold command has no original work budget')
                end = time.monotonic() + min(limit, remaining)
                at = time.monotonic()
                number = len(receipt['commands'])
                record = {'argv': argv, 'cwd': str(cwd), 'returncode': None,
                    'stdout_path': f'command-{number}.stdout', 'stderr_path': f'command-{number}.stderr',
                    'capture_complete': False, 'stopped': False}
                receipt['commands'].append(record)  # Reserve identity before launch.
                failure = None
                stdout = stderr = ''
                with (base / record['stdout_path']).open('x+b') as output, \
                        (base / record['stderr_path']).open('x+b') as errors:
                    try:
                        process = subprocess.Popen(argv, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                            stdout=output, stderr=errors, start_new_session=True)
                        while not runner._leader_exited(process):
                            if time.monotonic() >= end:
                                raise TimeoutError('bounded cold command expired')
                            time.sleep(.01)
                    except BaseException as error:
                        failure = error
                        record['failure'] = type(error).__name__ + ': ' + str(error)
                        begin_cleanup()
                        raise
                    finally:
                        cleanup_error = None
                        try:
                            if process is not None:
                                runner._stop(process)
                                record.update(returncode=process.returncode, stopped=process.returncode is not None)
                        except BaseException as error:
                            record['stop_failure'] = type(error).__name__ + ': ' + str(error)
                            cleanup_error = error
                            # A work alarm may have interrupted stop itself;
                            # raw capture still uses the original cleanup end.
                            begin_cleanup()
                        finally:
                            # Persistent owned files survive every failed stop/read/write.
                            # Capture while handles still exist, including on alarm unwind.
                            try:
                                for stream in (output, errors):
                                    stream.flush()
                                    os.fsync(stream.fileno())
                                raw = [os.pread(stream.fileno(), (16 << 20) + 1, 0) for stream in (output, errors)]
                                stdout, stderr = [value.decode('utf-8', errors='replace') for value in raw]
                                record.update(stdout=stdout, stderr=stderr,
                                    stdout_sha256=digest(raw[0]), stderr_sha256=digest(raw[1]))
                                if any(len(value) > 16 << 20 for value in raw):
                                    raise ValueError('cold command raw capture exceeds bound')
                                record['capture_complete'] = True
                            except BaseException as error:
                                record['capture_failure'] = type(error).__name__ + ': ' + str(error)
                                cleanup_error = cleanup_error or error
                            record['seconds'] = time.monotonic() - at
                        if cleanup_error is not None and failure is None:
                            raise cleanup_error
                self.assertEqual(process.returncode, 0, stdout + stderr)
                process = None
                return stdout

            source_root = Path(__file__).resolve().parents[1]
            git_environment = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
            git_environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
            tree = subprocess.run(['git', 'rev-parse', 'HEAD^{tree}'], cwd=source_root,
                env=git_environment, capture_output=True, check=True, text=True,
                timeout=min(2, work_end - time.monotonic())).stdout.strip()
            self.assertEqual(tree, binding['consumer_tree'])
            status = subprocess.run(['git', 'status', '--porcelain=v1'], cwd=source_root,
                env=git_environment, capture_output=True, check=True, text=True,
                timeout=min(2, work_end - time.monotonic())).stdout
            self.assertEqual(status, '', 'artifact binding requires clean exact consumer source')
            metadata = json.loads(command([cli, 'version'], base, 2))
            self.assertEqual((metadata['commit'], metadata['source_fingerprint'], metadata['dirty']),
                             (binding['engine_commit'], binding['source_fingerprint'], 'false'))
            source = runtime_package.stage(base / 'source')
            (source / 'host/main.py').write_text(HOST)
            dk_pr_fix.write_closure(source)
            staged = snapshot(source)
            output = base / 'generated'
            command([cli, 'plugin', 'build', '--target', host, '--output', str(output), str(source)], base, 12)
            self.assertEqual(snapshot(source), staged)
            install = base / 'relocated installed'
            shutil.copytree(output / 'cf-workflows/plugins/cf-workflows', install)
            descriptor = package.parse_descriptor((source / 'plugin.yaml').read_bytes())
            public = next(item for item in descriptor['skills'] if item['name'] == 'dk-pr-fix')
            expected_manifest = package.dispatcher_manifest(source, public, build_modes=True)
            self.assertEqual(json.loads((install / 'dispatchers/dk-pr-fix.json').read_bytes()), expected_manifest)
            repository = base / 'repository'
            skill_root = repository / 'supplied/lint'
            skill_root.mkdir(parents=True)
            body = b'---\nname: lint\ndescription: Review captured fixture material.\n---\nUse [rules](refs/rules.md).\n'
            (skill_root / 'refs').mkdir()
            (skill_root / 'SKILL.md').write_bytes(body)
            (skill_root / 'refs/rules.md').write_text('Only review; never change or publish.\n')
            files = {str(at.relative_to(skill_root)): digest(at.read_bytes()) for at in sorted(skill_root.rglob('*')) if at.is_file()}
            bridge = repository / 'bridge/bridge.mjs'
            bridge.parent.mkdir()
            bridge.write_text('throw new Error("cold controls must never execute a provider");\n')
            sdk = bridge.parent / 'node_modules/@anthropic-ai/claude-agent-sdk/package.json'
            sdk.parent.mkdir(parents=True)
            sdk.write_text('{"version":"0.3.332"}\n')
            (repository / 'agents.yml').write_text('agent-runtime: task\nagents:\n  task:\n'
                '    provider: codex-app-server\n    model: gpt-5.4\n    sandbox: read-only\n'
                '    command: ' + json.dumps(str(tools / 'probe')) + '\n    authentication: {mode: native}\n'
                '  configuration-validator:\n    provider: claude-sdk\n    model: validator-model\n'
                '    bridge: bridge/bridge.mjs\n    tools: []\n    limits: {max-turns: 8}\n'
                '    authentication: {mode: native, credential-file: absent-auth.json}\n')
            request = {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'inspect',
                'request': {'pr': 'https://github.com/fixture/one-leaf/pull/17',
                    'instructions': 'Inspect the selected reviewer controls only.', 'authorizations': {}},
                'configuration': None, 'deployment': {'execution': {'mode': 'container',
                    'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                    'agents': {'task': {'provider': admission.CODEX_PROVIDER, 'execution': {'mode': 'local'}}}},
                'invocation': {'skills': [{'id': 'lint-skill', 'name': 'lint', 'root': 'repository',
                    'path': 'supplied/lint', 'model': 'gpt-5.4', 'sha256': admission.skill_digest(files),
                    'files': [{'path': name, 'sha256': value} for name, value in sorted(files.items())]}],
                    'options': {'tasks': [{'stage': 'reviews', 'reviewers': [[
                        {'task': 'review', 'skill': 'lint-skill'}, 'review']]}], 'finalizers': []}}}}
            document = base / 'request.json'
            document.write_text(json.dumps(request))
            before = [snapshot(install), snapshot(repository)]
            actual = json.loads(command([cli, 'plugin', 'dispatch', '--plugin-root', str(install),
                '--workspace', str(repository), '--request-id', 'selected-cold-' + host,
                '--request-file', str(document), 'dk-pr-fix'], repository, 45))
            self.assertEqual(actual['target_execution'], 'not_requested')
            self.assertEqual(actual['result']['preflight'], 'semantic_required')
            selected = actual['components'][0]['response']
            self.assertEqual(actual['components'][1]['response'], selected)
            self.assertEqual(actual['components'][1]['request']['expected_identity'], selected['identity'])
            self.assertEqual(selected['scoped']['skill_status'], 'admitted')
            self.assertRegex(selected['scoped']['skill_identity'], r'^[0-9a-f]{64}$')
            self.assertEqual(selected['effective_controls']['model'], 'gpt-5.4')
            self.assertEqual(selected['effective_controls']['native_tools'], [])
            self.assertEqual(selected['effective_controls']['broker_grants'], [])
            self.assertEqual(selected['execution_authority'], 'none')
            self.assertEqual(selected['task_payload'], 'not_validated')
            target = actual['target']
            [selected_binding] = target['manifest']['bindings'].values()
            self.assertEqual(selected['definition_sha256'], digest(
                (Path(target['root']) / selected_binding['role']).read_bytes()))
            self.assertEqual(selected['provenance']['original_component_file_sha256'],
                             digest((install / 'workflows/native.yml').read_bytes()))
            self.assertEqual(selected['provenance']['derived_component_file_sha256'],
                             digest((Path(target['root']) / 'workflows/native.yml').read_bytes()))
            self.assertEqual(selected['provenance']['config_sha256'], digest((repository / 'agents.yml').read_bytes()))
            self.assertEqual(actual['proposal']['target']['manifest_key'], target['manifest']['key'])
            self.assertEqual(actual['preparation']['prepared_digest'], actual['proposal']['prepared_digest'])
            self.assertEqual([item['binding']['definition'] for item in actual['plain']], ['reviewer', 'verifier'])
            self.assertTrue(all(item['report']['scoped']['skill_status'] == 'none' for item in actual['plain']))
            self.assertEqual(len(actual['pures']), 2)
            self.assertEqual([item['request']['purpose'] for item in actual['pures']], ['validation', 'clarification'])
            self.assertTrue(all(item['response']['selected_role'] == 'configuration-validator' for item in actual['pures']))
            self.assertEqual({item['name'] for item in actual['negatives']}, {'foreign_skill_directory',
                'wrong_component_source', 'wrong_selected_role', 'changed_configuration_expected_identity'})
            self.assertEqual(before, [snapshot(install), snapshot(repository)])
            self.assertFalse(marker.exists())
            self.assertFalse((repository / '.agent-workflow').exists())
            self.assertFalse((base / 'absent home').exists())
            self.assertFalse((base / 'absent config').exists())
            retained = Path(actual['retained_root'])
            self.assertTrue(retained.is_relative_to(base / 'owned state/cf-workflows/installed-sessions'))
            self.assertEqual({at.name for at in retained.iterdir()}, {'selected-targets', 'packages',
                'selected-preparations', 'selected-preparation-blobs', 'selected-proposals'})
            receipt.update(binding=binding, engine_metadata=metadata, request=request, actual=actual,
                staged_source=staged, generated_manifest=expected_manifest, before=before,
                retained=snapshot(retained), source_workspace_unchanged=True,
                forbidden_processes=False, controller_state_created=False, success=True)
        except BaseException as error:
            primary = error
            receipt.update(success=False, failure=type(error).__name__ + ': ' + str(error))
            raise
        finally:
            # Existing runner ports retain each CLI leader until owned-group
            # stop; no controller, provider or unowned process is discovered.
            try:
                begin_cleanup()
                if process is not None and process.returncode is None:
                    runner._stop(process)
                receipt['seconds'] = time.monotonic() - started
                disposable = primary is None and receipt.get('success') is True and all(
                    item['capture_complete'] and item['stopped'] for item in receipt['commands'])
                finish_fixture(base, destination, receipt, disposable=disposable)
            except BaseException:
                if primary is None:
                    raise
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
                signal.signal(signal.SIGALRM, prior_handler)
                if prior_end is not None:
                    signal.setitimer(signal.ITIMER_REAL, max(.001, prior_end - time.monotonic()), prior_interval)

    def test_codex_host_selected_controls_and_plain_sibling_verifier(self):
        self._case('codex')

    def test_claude_host_selected_controls_and_plain_sibling_verifier(self):
        self._case('claude')
