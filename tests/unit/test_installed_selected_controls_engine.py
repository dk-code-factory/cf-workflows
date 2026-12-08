"""Opt-in genuine cold selected controls; no target or semantic session runs.

The generated TEST host invokes the original SelectedSemanticTransport. Every
receipt comes from the actual engine API. Both host targets use the existing
Codex no-child subset; this does not qualify Claude skills, children, native
consumption, configured semantic execution or the complete issue12/16 scope.
"""
import base64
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
from tests.selected_cold_fixture import cold_fixture, digest, snapshot, finish_fixture

ENGINE_COMMIT = '892388848493d3b76b6b58beb7bb285e7b3100c4'
HOST = r'''import base64
import copy
import hashlib
import json
import os
from pathlib import Path
from cf_workflows import admission, dk_pr_fix, skills, installed_selected_state
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport, selected_binding
from cf_workflows.validator_binding import BindingError

def dispatch(context, engine):
    base = Path(context['scope']['original_root']).parent
    path = base / 'selected-cold-operations.jsonl'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        directory = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try: os.fsync(directory)
        finally: os.close(directory)
        def encode(value):
            if isinstance(value, bytes):
                return {'kind': 'bytes', 'base64': base64.b64encode(value).decode('ascii')}
            raise TypeError('unsupported cold raw response type')
        def capture(value):
            raw = (json.dumps(value, ensure_ascii=False, allow_nan=False, default=encode) + '\n').encode()
            if len(raw) > 1048576 or stream.tell() + len(raw) > 16 << 20:
                raise ValueError('cold raw observation exceeds bound')
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        try:
            return _dispatch(context, engine, capture)
        except BaseException as error:
            try: capture({'phase': 'host_error', 'error': {'type': type(error).__name__, 'message': str(error)}})
            except BaseException: pass
            raise


def _dispatch(context, engine, capture):
    calls, components, pures = [], [], []
    sequence = 0
    def observe(operation, *args, **kw):
        nonlocal sequence
        number = sequence; sequence += 1
        capture({'sequence': number, 'phase': 'request', 'operation': operation,
                 'arguments': copy.deepcopy(kw), 'positional': copy.deepcopy(list(args))})
        try:
            value = getattr(engine, operation)(*args, **kw)
        except BaseException as error:
            try: capture({'sequence': number, 'phase': 'error', 'operation': operation,
                          'error': {'type': type(error).__name__, 'message': str(error)}})
            except BaseException: pass
            raise
        capture({'sequence': number, 'phase': 'response', 'operation': operation, 'response': value})
        return value
    class ColdOnly:
        def read_asset(self, name):
            assert name in ('host/cf_workflows/source-installation.json',
                            'host/cf_workflows/bootstrap/configuration-validator.toml'), name
            calls.append({'operation': 'read_asset', 'name': name})
            return observe('read_asset', name)
        def package_identity(self, **kw):
            calls.append({'operation': 'package_identity', 'request': copy.deepcopy(kw)})
            return observe('package_identity', **kw)
        def inspect_component_controls_v1(self, *, component):
            call = {'operation': 'inspect_component_controls_v1', 'request': copy.deepcopy(component)}
            calls.append(call)
            try:
                result = observe('inspect_component_controls_v1', component=component)
            except Exception as error:
                call['error'] = str(error)
                raise
            components.append({'request': copy.deepcopy(component), 'response': copy.deepcopy(result)})
            return result
        def inspect_plan_pure_v1(self, *, session):
            assert session['purpose'] in ('validation', 'clarification')
            assert session['native_role'] == 'configuration-validator'
            calls.append({'operation': 'inspect_plan_pure_v1', 'request': copy.deepcopy(session)})
            result = observe('inspect_plan_pure_v1', session=session)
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


def retain_controls(base, roots):
    """Capture only this A case's original bytes before its existing disposal."""
    base = Path(base)
    def read(path, maximum, *, private=False):
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, 'rb') as stream:
            first = os.fstat(stream.fileno())
            if (not stat.S_ISREG(first.st_mode) or first.st_nlink != 1 or
                    first.st_uid != os.getuid() or first.st_gid != os.getgid() or
                    (private and stat.S_IMODE(first.st_mode) != 0o600)):
                raise ValueError('cold capture requires original owned regular files')
            if first.st_size > maximum:
                raise ValueError('cold capture exceeds byte bound')
            raw = stream.read(maximum + 1)
            def identity(value):
                return (value.st_dev, value.st_ino, value.st_mode, value.st_uid, value.st_gid,
                        value.st_nlink, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
            if (len(raw) > maximum or identity(first) != identity(os.fstat(stream.fileno())) or
                    identity(first) != identity(path.lstat())):
                raise ValueError('cold capture original file changed or exceeds bound')
            return raw, stat.S_IMODE(first.st_mode)
    journal = base / 'selected-cold-operations.jsonl'
    raw_journal, _ = read(journal, 16 << 20, private=True)
    files, total, unique, locations, content = {}, 0, 0, {}, {}
    selected = dict(roots)
    for path in sorted(base.glob('command-*.stdout')) + sorted(base.glob('command-*.stderr')):
        selected['raw-' + path.name] = path
    for name, root in selected.items():
        root = Path(root)
        if root != root.resolve(strict=True) or not root.is_relative_to(base):
            raise ValueError('cold capture requires regular owned source roots')
        locations[name] = root.relative_to(base).as_posix()
        for path in [root, *sorted(root.rglob('*'))] if root.is_dir() else [root]:
            relative = path.relative_to(base).as_posix()
            if relative in files: continue
            if len(files) >= 4096:
                raise ValueError('cold source capture exceeds file bound')
            info = path.lstat()
            if (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_gid == os.getgid()):
                files[relative] = {'kind': 'directory', 'mode': stat.S_IMODE(info.st_mode)}
            elif stat.S_ISREG(info.st_mode):
                if info.st_size > (16 << 20) - total:
                    raise ValueError('cold capture exceeds logical byte bound')
                raw, mode = read(path, min(8 << 20, (16 << 20) - total))
                total += len(raw)
                key = digest(raw)
                row = {'kind': 'file', 'mode': mode, 'sha256': key, 'bytes': len(raw)}
                if key in content:
                    first, original = content[key]
                    if raw != original:
                        raise ValueError('cold capture content identity differs')
                    row['same_as'] = first
                else:
                    if len(raw) > (8 << 20) - unique:
                        raise ValueError('cold capture exceeds unique byte bound')
                    unique += len(raw)
                    content[key] = (relative, raw)
                    row['base64'] = base64.b64encode(raw).decode('ascii')
                files[relative] = row
            else:
                raise ValueError('cold capture requires original owned regular files')
    return {'operation_journal': {'relative': journal.name, 'sha256': digest(raw_journal),
                'bytes': len(raw_journal), 'base64': base64.b64encode(raw_journal).decode('ascii')},
            'retained_source_roots': locations, 'retained_source_bytes': files,
            'retained_source_total_bytes': total, 'retained_source_unique_bytes': unique}




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
