"""Bounded installed sessions through the engine's typed dispatcher operations.

Only the public dk-config explain procedure is admitted here. The consumer owns
retained intent; the engine owns sessions, policy receipts and one-shot starts.
"""
import copy
import hashlib
import os
from pathlib import Path

from . import admission, configuration_binding, derived_package, package, scoped_admission, semantic
from .configuration import SessionPending
from .validator_binding import BindingError


class EngineTransport:
    admission_mode = 'explain'

    def __init__(self, context, engine, *, roots, install, retained_root=None, read_asset=None,
                 inspect_only=False, controls=None):
        self.context, self.engine = copy.deepcopy(context), engine
        self.roots, self.install = dict(roots), Path(install)
        self.read_asset, self.inspect_only = read_asset, inspect_only
        self.controls = dict(controls or {})
        self.retained_root = Path(retained_root or Path(context['scope']['workspace']) /
                                  '.agent-workflow/cf-workflows/installed-sessions')
        self._binding = None
        self._derived = None
        self.admission_scope = {}
        self.admission_engine = None

    def verify_installation(self):
        """Check canonical source bytes locally inside the captured installed host.

        Toolchain-generated entry suffixes and resource declarations are allowed;
        original role/workflow bytes and the staged descriptor remain exact.
        The subsequent pure capture independently seals the complete package.
        """
        raw = self.engine.read_asset('host/cf_workflows/source-installation.json')
        record = admission.load_json(raw)
        admission.fields(record, 'source_installation', ('version', 'files', 'descriptor', 'entries'))
        admission.require(type(record['version']) is int and record['version'] == 1,
                          'source_installation.version', 'unsupported source installation record')
        admission.require(isinstance(record['files'], dict) and isinstance(record['entries'], dict),
                          'source_installation', 'expected original files and entry bytes')
        expected = package.parse_descriptor(record['descriptor'].encode('utf-8'))
        actual = package.parse_descriptor(admission.read_file(self.install, 'plugin.yaml', 'installation'))
        admission.require({key: value for key, value in actual.items() if key not in ('resources', 'hosts')} ==
                          {key: value for key, value in expected.items() if key not in ('resources', 'hosts')},
                          'installation', 'installed descriptor differs from the staged source')
        admission.require(isinstance(actual.get('hosts'), list) and actual['hosts'] and
                          len(actual['hosts']) == len(set(actual['hosts'])) and
                          set(actual['hosts']) <= set(expected['hosts']), 'installation',
                          'installed host selection differs from the source descriptor')
        resources = [package.local_path(name, 'installation.resources')
                     for name in actual.get('resources', [])]
        for name in expected.get('resources', []):
            resource = package.local_path(name, 'installation.resources')
            members = [name for name in record['files']
                       if name == resource or name.startswith(resource + '/')]
            # Builds canonicalize directory spellings and can expand resources
            # into individual captured files. Every original member stays covered.
            admission.require(all(any(member == root or member.startswith(root + '/')
                                      for root in resources) for member in members or [resource]),
                              'installation', 'installed descriptor dropped a declared resource')
        expected_entries = {item['path'] for item in expected['skills']}
        admission.require(set(record['entries']) == expected_entries, 'installation',
                          'source entry record differs from the descriptor')
        for name, digest in record['files'].items():
            admission.require(isinstance(digest, str) and admission.SHA256.fullmatch(digest),
                              'installation', 'invalid original file digest')
            content = admission.read_file(self.install, name, 'installation')
            if name == 'plugin.yaml':
                continue
            if name in record['entries']:
                original = record['entries'][name].encode('utf-8')
                admission.require(hashlib.sha256(original).hexdigest() == digest and content.startswith(original),
                                  'installation', 'installed skill does not preserve its original entry')
            else:
                admission.require(hashlib.sha256(content).hexdigest() == digest,
                                  'installation', 'installed source file differs: ' + name)
        return admission.digest(record['files'])

    def _package(self):
        if self._derived is None:
            self._derived = derived_package.stage(self.context, self.engine, self.retained_root)
            _, identity = self._derived
            self.admission_engine = identity['engine_version']
            scope = self.context['scope']
            self.admission_scope = {'original_package_digest': scope['original_digest'],
                'derived_package_digest': identity['digest'], 'host_digest': scope['host_digest'],
                'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        return self._derived

    def _session(self, inputs, correlation):
        root, identity = self._package()
        return {'intent': {'scope': copy.deepcopy(self.context['scope']),
                          'derived_root': root, 'derived_digest': identity['digest'], 'inputs': inputs},
                'correlation_key': correlation, 'purpose': 'configuration',
                'result_workflow': derived_package.TARGET, 'result_job': 'explain', 'result_step': 'session'}

    def _pure(self, session):
        report = self.engine.inspect_plan_pure_v1(session=copy.deepcopy(session))
        binding = scoped_admission.binding(report, scope=self.admission_scope)
        return report, binding

    def prepare_admission(self, prepared):
        """Inspect exact structural controls before any configured controller call."""
        if self.context['skill'] != 'dk-config':
            raise BindingError('only dk-config explain has an installed session route')
        inputs = {'prompt': configuration_binding.PROMPTS['explain'],
                  'model': self.controls.get('model', ''),
                  'input': {'assignment': copy.deepcopy(prepared), 'files': {}}}
        session = self._session(inputs, 'cf-config-structural')
        report, binding = self._pure(session)
        if self._binding is not None and self._binding != binding:
            raise BindingError('structural configuration session changed during admission')
        self._binding = binding
        return report

    def capabilities(self):
        raise BindingError('installed admission requires exact scoped plan evidence')

    def validator_session(self, task):
        raise BindingError('installed validation is not admitted by this bounded route')

    def input_gates(self, request_id):
        raise BindingError('installed clarification is not admitted by this bounded route')

    def open_input_gate(self, request):
        raise BindingError('installed clarification is not admitted by this bounded route')

    def native_session(self, task):
        if (task.get('skill'), task.get('mode'), task.get('provider')) != (
                'cf-workflows:dk-config', 'explain', admission.CLAUDE_PROVIDER):
            raise BindingError('only the local Claude dk-config explain session is admitted')
        if self._binding is None:
            raise BindingError('configuration session has no scoped structural admission')
        configuration_binding.check_definition(task, self.install, read_asset=self.read_asset)
        inputs = configuration_binding.session_inputs(task, self.roots)
        session = self._session(inputs, task['claim'])
        report, binding = self._pure(session)
        if binding != self._binding:
            raise BindingError('exact session controls differ from structural admission')
        session['expected_pure_identity'] = report['identity']
        if self.inspect_only:
            raise SessionPending('inspected', {'phase': 'pure', 'plan': report})
        key = admission.digest({'request': self.context['scope']['request_id'], 'claim': task['claim']})
        parent = derived_package.safe_directory(self.retained_root / 'sessions')
        path = parent / (key + '.json')
        with derived_package.lock(parent / (key + '.lock')):
            if os.path.lexists(path):
                record = derived_package.read(path)
                retained = record['session']
                comparable = {k: v for k, v in retained.items() if k != 'expected_identity'}
                if comparable != session:
                    raise BindingError('session claim was reused with different original content')
                session = retained
                found = self.engine.lookup_session(session=copy.deepcopy(session))
                if not found.get('found'):
                    raise SessionPending('waiting', {'phase': 'reconciliation', 'uncertain': True})
                run = found['retained']
            else:
                plan = self.engine.inspect_plan(session=copy.deepcopy(session))
                if (not plan.get('bound') or plan.get('pending') or not plan.get('admitted')
                        or plan.get('selection_binding') != 'actual-configured-runner'
                        or plan.get('selected_role') != report['selected_role']
                        or plan.get('selected_runtime') != report['selected_runtime']):
                    raise BindingError('configured controller did not bind the admitted session')
                session['expected_identity'] = plan['identity']
                # This receipt is authoritative even if a POST never acknowledges.
                # Absence on lookup after this point never authorizes another POST.
                derived_package.write(path, {'schema_version': 1, 'session': session})
                try:
                    run = self.engine.start_session(session=copy.deepcopy(session))
                except Exception:
                    raise SessionPending('waiting', {'phase': 'reconciliation', 'uncertain': True}) from None
            return self._result(task, session, run, report)

    def _result(self, task, session, run, report):
        if not isinstance(run, dict) or not isinstance(run.get('run_id'), str):
            raise BindingError('engine returned no original session run')
        result = self.engine.session_result(session=copy.deepcopy(session), run_id=run['run_id'])
        if (not isinstance(result, dict) or result.get('version') != 1
                or result.get('plan_identity') != session['expected_identity']
                or result.get('session', {}).get('run_id') != run['run_id']):
            raise BindingError('engine result belongs to another original session')
        status = result['session'].get('status')
        if status in ('failed', 'canceled', 'skipped'):
            raise BindingError('original native session is ' + status + '; its claim remains retained')
        if result.get('ready') is not True:
            if status not in ('queued', 'running', 'waiting'):
                raise BindingError('original native session cannot provide a completed result: ' + str(status))
            raise SessionPending('waiting', {'phase': 'native', 'run_id': run['run_id'], 'status': status})
        actual_definition = admission.definition_bytes(self.install, configuration_binding.DEFINITION,
                                                      'configuration_definition', read_asset=self.read_asset)
        if result.get('definition_sha256') != hashlib.sha256(actual_definition).hexdigest():
            raise BindingError('native result has another admitted definition')
        policy = result.get('policy')
        semantic.check_tool_policy(policy, result.get('agent'), task,
                                   at='session.policy', subject='configuration entry')
        if (result.get('task_attempt_id') != policy['task_attempt_id']
                or result.get('invocation_id') != policy['invocation_id']):
            raise BindingError('native result and independent policy identities differ')
        [occurrence] = report['occurrences']
        if result.get('model') != occurrence['effective_controls']['model']:
            raise BindingError('native result did not use the structurally admitted model')
        reference = 'agent-run:' + admission.digest({'session': session, 'result': result})
        return {'result_ref': reference, 'output': configuration_binding.output(task, result.get('structured')),
                'observation': {'session_id': result['agent'], 'agent': task['agent'], 'role': task['role'],
                    'definition_sha256': task['definition_sha256'], 'skills_loaded': [], 'operations': None,
                    'tool_policy': policy, 'claim': task['claim'],
                    **({'native': {'model': result['model']}} if 'model' in task.get('native', {}) else {})}}
