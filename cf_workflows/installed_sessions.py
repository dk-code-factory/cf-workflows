"""Bounded installed sessions through the engine's typed dispatcher operations.

The public dk-config explanation and dk-config/dk-preferences saved-change
procedures use these sessions. The consumer owns retained intent; the engine
owns sessions, policy receipts and one-shot starts.
"""
import copy
import hashlib
import os
import sys
import time
from pathlib import Path

from . import admission, configuration_binding, derived_package, package, scoped_admission, semantic
from .configuration import SessionPending
from .validator_binding import BindingError


def _directory_path(value, name):
    """Validate an absolute canonical directory path without creating it."""
    path = Path(value)
    if not path.is_absolute() or path != path.resolve():
        raise admission.AdmissionError(name, 'requires an absolute canonical path without symlinks')
    for component in [*reversed(path.parents), path]:
        if component.is_symlink() or (component.exists() and not component.is_dir()):
            raise admission.AdmissionError(name, 'cannot traverse a symlink or non-directory')
    return path


def _overlap(first, second):
    return first == second or first in second.parents or second in first.parents


class EngineTransport:
    admission_mode = 'explain'

    def __init__(self, context, engine, *, roots, install, retained_root=None, read_asset=None,
                 inspect_only=False, controls=None):
        self.context, self.engine = copy.deepcopy(context), engine
        # Ephemeral current-invocation control is excluded from staging/retention.
        self._caller_deadline = self.context.pop('caller_deadline', None)
        self.roots = dict(roots)
        self.install = _directory_path(install, 'installation')
        workspace = _directory_path(context['scope']['workspace'], 'workspace')
        # Neither mutable assignment claims nor caller-supplied repository/run
        # values can select another reservation for the same enclosing request.
        self.request_key = admission.digest({'workspace': str(workspace),
            'request_id': context['scope']['request_id'], 'skill': context['skill']})
        if retained_root is None or inspect_only:
            base = os.environ.get('XDG_STATE_HOME')
            base = _directory_path(base if base else Path.home() / '.local/state', 'state home')
            enclosing_root = base / 'cf-workflows/installed-sessions' / self.request_key
            if retained_root is None:
                retained_root = enclosing_root
        else:
            enclosing_root = retained_root
        self.enclosing_root = _directory_path(enclosing_root, 'enclosing state')
        self.retained_root = _directory_path(retained_root, 'retained state')
        if any(_overlap(root, protected) for root in (self.retained_root, self.enclosing_root)
               for protected in (workspace, self.install)):
            raise admission.AdmissionError('retained state',
                                           'must be separate from the workspace and installation')
        self.read_asset, self.inspect_only = read_asset, inspect_only
        self.controls = dict(controls or {})
        self._binding = None
        self._derived = None
        self.admission_scope = {}
        self.admission_engine = None

    def caller_end_ns(self):
        """Return only this live CLI's end; future public readers must require it."""
        value = admission.fields(self._caller_deadline, 'caller_deadline',
                                 ('version', 'clock', 'end_ns', 'scope'))
        admission.require(type(value['version']) is int and value['version'] == 1 and
            type(value['clock']) is str and value['clock'] == 'linux-clock-monotonic-v1' and
            sys.platform == 'linux' and type(value['end_ns']) is int and
            0 < value['end_ns'] < 1 << 63, 'caller_deadline', 'invalid live caller end')
        scope = admission.fields(value['scope'], 'caller_deadline.scope',
            ('version', 'request_id', 'request_digest', 'skill', 'workspace',
             'original_root', 'original_digest', 'host_digest'))
        admission.require(all(type(scope[key]) is (int if key == 'version' else str) for key in scope)
            and scope == self.context['scope'] and scope['version'] == 1
            and scope['skill'] == self.context['skill']
            and scope['original_digest'] == self.context['package_digest']
            and scope['host_digest'] == self.context['host_digest'],
            'caller_deadline.scope', 'deadline belongs to another invocation')
        admission.require(value['end_ns'] > time.clock_gettime_ns(time.CLOCK_MONOTONIC),
                          'caller_deadline', 'original caller end elapsed')
        return value['end_ns']

    def caller_budget(self):
        """Recompute the remainder; do not cache a duration at admission."""
        remaining = self.caller_end_ns() - time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        admission.require(remaining > 0, 'caller_deadline', 'original caller end elapsed')
        return remaining / 1_000_000_000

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
            arguments = {'target': self._configuration_target()[0]} if self.admission_mode == 'onboard' else {}
            self._derived = derived_package.stage(self.context, self.engine, self.retained_root, **arguments)
            _, identity = self._derived
            self.admission_engine = identity['engine_version']
            scope = self.context['scope']
            self.admission_scope = {'original_package_digest': scope['original_digest'],
                'derived_package_digest': identity['digest'], 'host_digest': scope['host_digest'],
                'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        return self._derived

    def _configuration_target(self):
        if (self.context['skill'], self.admission_mode) == ('dk-repo-onboard', 'onboard'):
            return 'workflows/configure-onboard.yml', 'onboard'
        return derived_package.TARGET, 'explain'

    def _session(self, inputs, correlation):
        root, identity = self._package()
        session = {'intent': {'scope': copy.deepcopy(self.context['scope']),
                          'derived_root': root, 'derived_digest': identity['digest'], 'inputs': inputs},
                'correlation_key': correlation, 'purpose': 'configuration',
                'result_workflow': self._configuration_target()[0],
                'result_job': self._configuration_target()[1], 'result_step': 'session'}
        if self.admission_mode == 'onboard' and self._binding is not None:
            session['native_role'] = self._binding['selected_role']
        return session

    def _pure(self, session):
        report = self.engine.inspect_plan_pure_v1(session=copy.deepcopy(session))
        arguments = {}
        if self.admission_mode == 'onboard':
            definition = admission.definition_bytes(self.install, configuration_binding.DEFINITION,
                'configuration_definition', read_asset=self.read_asset)
            arguments = {'definition_sha256': hashlib.sha256(definition).hexdigest(),
                         'model': self.controls.get('model'), 'providers': self._providers}
        binding = scoped_admission.binding(report, scope=self.admission_scope, **arguments)
        if (self.admission_mode == 'onboard' and binding['occurrence']['coordinate'] !=
                'workflows/configure-onboard.yml/jobs/onboard/steps/1'):
            raise BindingError('onboarding capture selected another occurrence')
        return report, binding

    def prepare_admission(self, prepared):
        """Inspect exact structural controls before any configured controller call."""
        if (self.context['skill'], self.admission_mode) not in (
                ('dk-config', 'explain'), ('dk-repo-onboard', 'onboard')):
            raise BindingError('unsupported installed configuration inspection route')
        inputs = {'prompt': configuration_binding.PROMPTS[self.admission_mode],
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
        if (self.context['skill'], self.admission_mode) not in (
                ('dk-config', 'explain'), ('dk-repo-onboard', 'onboard')):
            raise BindingError('unsupported installed configuration inspection route')
        if (task.get('skill'), task.get('mode'), task.get('provider')) != (
                'cf-workflows:' + self.context['skill'], self.admission_mode, admission.CLAUDE_PROVIDER):
            raise BindingError('only the admitted local Claude configuration session is supported')
        if self._binding is None:
            raise BindingError('configuration session has no scoped structural admission')
        if self.admission_mode == 'onboard' and task.get('agent') != self._binding['selected_role']:
            raise BindingError('onboarding task selected another configured role')
        configuration_binding.check_definition(task, self.install, read_asset=self.read_asset)
        inputs = configuration_binding.session_inputs(task, self.roots)
        session = self._session(inputs, task['claim'])
        report, binding = self._pure(session)
        if binding != self._binding:
            raise BindingError('exact session controls differ from structural admission')
        session['expected_pure_identity'] = report['identity']
        if self.inspect_only:
            raise SessionPending('inspected', {'phase': 'pure', 'plan': report})
        parent = derived_package.safe_directory(self.retained_root / 'sessions')
        path = parent / (self.request_key + '.json')
        with derived_package.lock(parent / (self.request_key + '.lock')):
            if os.path.lexists(path):
                record = derived_package.read(path)
                admission.fields(record, 'session_reservation', ('schema_version', 'kind', 'session', 'attempted'))
                if (type(record['schema_version']) is not int or record['schema_version'] != 1
                        or record['kind'] != 'installed_session_request' or type(record['attempted']) is not bool):
                    raise BindingError('invalid original request reservation')
                retained = record['session']
                comparable = {k: v for k, v in retained.items() if k != 'expected_identity'}
                if comparable != session:
                    raise BindingError('enclosing request was reused with different original content')
                session = retained
            else:
                # Reserve the enclosing request before configured inspection,
                # which can enter the existing controller lifecycle on a cold call.
                record = {'schema_version': 1, 'kind': 'installed_session_request',
                          'session': session, 'attempted': False}
                derived_package.write(path, record)
            if record['attempted']:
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
                # An attempted original remains authoritative even if its POST
                # never acknowledges. Missing lookup never authorizes replacement.
                derived_package.write(path, {**record, 'session': session, 'attempted': True})
                try:
                    run = self.engine.start_session(session=copy.deepcopy(session))
                except Exception:
                    raise SessionPending('waiting', {'phase': 'reconciliation', 'uncertain': True}) from None
            return self._result(task, session, run, report)

    @staticmethod
    def _result_reference(session, result):
        """Bind native evidence independently of the enclosing run's lifecycle."""
        evidence = copy.deepcopy(result)
        evidence['session'].pop('status', None)
        return 'agent-run:' + admission.digest({'session': session, 'result': evidence})

    def _session_result(self, session, run_id):
        result = self.engine.session_result(session=copy.deepcopy(session), run_id=run_id)
        role = session.get('native_role')
        if role is not None:
            if (not isinstance(result, dict) or result.get('ready') is True and
                    (result.get('selected_role') != role or
                     not isinstance(result.get('policy'), dict) or result['policy'].get('native_role') != role)):
                raise BindingError('native result or controller policy belongs to another configured role')
        return result

    def configuration_session(self, task, *, session, report, application_request):
        """One genuine change subsidiary per immutable claim in the existing slot journal."""
        if (task.get('mode') != 'change' or task.get('skill') not in
                ('cf-workflows:dk-config', 'cf-workflows:dk-preferences') or
                task.get('provider') != admission.CLAUDE_PROVIDER or session.get('purpose') != 'configuration' or
                session.get('result_workflow') != 'workflows/configure-change.yml' or
                (session.get('result_job'), session.get('result_step')) != ('change', 'session')):
            raise BindingError('unsupported installed configuration change session')
        configuration_binding.check_definition(task, self.install, read_asset=self.read_asset)
        original, run = self._send(session, report, application_request)
        return self._result(task, original, run, report)

    def _result(self, task, session, run, report):
        if not isinstance(run, dict) or not isinstance(run.get('run_id'), str):
            raise BindingError('engine returned no original session run')
        result = self._session_result(session, run['run_id'])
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
        reference = self._result_reference(session, result)
        return {'result_ref': reference, 'output': configuration_binding.output(task, result.get('structured')),
                'observation': {'session_id': result['agent'], 'agent': task['agent'], 'role': task['role'],
                    'definition_sha256': task['definition_sha256'], 'skills_loaded': [], 'operations': None,
                    'tool_policy': policy, 'claim': task['claim'],
                    **({'native': {'model': result['model']}} if 'model' in task.get('native', {}) else {})}}
