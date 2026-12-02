"""Installed saved changes through the canonical configuration procedure and CAS.

The default-plan capture uses only the enclosing workflow's pure operation.
It supplies structural evidence, never authority to execute that workflow.
"""
import copy
import hashlib
import os
from pathlib import Path
import stat

from . import (acceptance, admission, configuration, configuration_binding, derived_package,
               dk_pr_fix, entries, entry_inspection, installed_plans, package, scoped_admission, semantic, validator_binding, writes)
from .installed_semantics import SemanticTransport
from .installed_sessions import _directory_path, _overlap
from .validator_binding import BindingError

CHANGE = 'workflows/configure-change.yml'
PLAN = 'workflows/main.yml'


def _file(path):
    """Existing application files must be regular, singly linked and never symlinks."""
    if os.path.lexists(path):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise BindingError('configuration state must be regular files without links')


def state_paths(transport):
    paths = acceptance.locations()
    for path in paths.values():
        parent = _directory_path(path.parent, 'configuration state')
        if any(_overlap(parent, protected) for protected in
               (transport.install, Path(transport.context['scope']['workspace']))):
            raise BindingError('configuration state must be separate from target and installation')
        _file(path)
        for suffix in ('.lock', '-wal', '-shm', '-journal'):
            _file(path.with_name(path.name + suffix))
    return paths


class ConfigurationStore(writes.FileStore):
    """The existing CAS implementation with canonical installed path admission."""
    def __init__(self, transport):
        self.transport = transport
        super().__init__(state_paths(transport)['configuration'])

    def read(self):
        state_paths(self.transport)
        return super().read()

    def write(self, expected_revision, document):
        state_paths(self.transport)
        derived_package.safe_directory(self.path.parent)
        return super().write(expected_revision, document)


class ConfigurationTransport(SemanticTransport):
    admission_mode = 'change'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._configuration_role = None
        self._plan_role = None
        self._change_binding = None
        self._plan_capture = None
        self._plan_evidence = None

    @staticmethod
    def _role(providers, provider):
        roles = sorted(name for name, actual in providers.items() if actual == provider)
        if len(roles) != 1:
            raise BindingError('saved configuration requires exactly one declared role for ' + provider)
        return roles[0]

    def _roles(self, record):
        self._providers = record['runtime']['providers']
        self._configuration_role = self._role(self._providers, admission.CLAUDE_PROVIDER)
        self._plan_role = self._role(self._providers, admission.CODEX_PROVIDER)

    def _semantic_session(self, inputs, correlation, purpose):
        session, scope = super()._semantic_session(inputs, correlation, purpose)
        if self._configuration_role is None:
            raise BindingError('configuration role has no structural admission')
        session['native_role'] = self._configuration_role
        return session, scope

    def _change_session(self, inputs, correlation):
        root, identity = derived_package.stage(self.context, self.engine, self.retained_root, target=CHANGE)
        scope = self.context['scope']
        capture = {'original_package_digest': scope['original_digest'], 'derived_package_digest': identity['digest'],
            'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        self.admission_engine = identity['engine_version']
        session = {'native_role': self._configuration_role,
            'intent': {'scope': copy.deepcopy(scope), 'derived_root': root,
                       'derived_digest': identity['digest'], 'inputs': copy.deepcopy(inputs)},
            'correlation_key': correlation, 'purpose': 'configuration',
            'result_workflow': CHANGE, 'result_job': 'change', 'result_step': 'session'}
        return session, capture

    def _change_report(self, inputs, correlation):
        session, scope = self._change_session(inputs, correlation)
        report = self.engine.inspect_plan_pure_v1(session=copy.deepcopy(session))
        binding = scoped_admission.binding(report, scope=scope,
            definition_sha256=hashlib.sha256(admission.definition_bytes(self.install,
                configuration_binding.DEFINITION, 'configuration_definition', read_asset=self.read_asset)).hexdigest(),
            model=self.controls.get('model'), providers=self._providers)
        if binding['selected_role'] != self._configuration_role:
            raise BindingError('configuration capture selected another configured role')
        [occurrence] = report['occurrences']
        if occurrence['coordinate'] != CHANGE + '/jobs/change/steps/1':
            raise BindingError('configuration capture selected another occurrence')
        return session, report, binding

    def _prospective(self, record):
        # Saved settings do not start this future PR workflow. Preserve the
        # original public caller and catalog; cross-entry inspection explicitly
        # reports pending/unsupported structure instead of granting admission.
        projection = dk_pr_fix.prepared_projection(record, repository_only=True)
        descriptor = package.parse_descriptor((self.install / 'plugin.yaml').read_bytes())
        caller = next(item for item in descriptor['skills'] if item['name'] == self.context['skill'])
        root, identity = derived_package.stage(self.context, self.engine, self.retained_root,
                                               target=caller['workflow'], public=True)
        captured = admission.load_json((Path(root) / 'plugin.yaml').read_bytes())
        if captured['skills'] != descriptor['skills']:
            raise BindingError('prospective public catalog changed')
        scope = self.context['scope']
        self.admission_engine = identity['engine_version']
        expected = {'original_package_digest': scope['original_digest'], 'derived_package_digest': identity['digest'],
            'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
        selection = {'native_role': self._plan_role, 'entry': 'dk-pr-fix',
            'intent': {'scope': copy.deepcopy(scope), 'derived_root': root, 'derived_digest': identity['digest'],
                'inputs': projection['inputs'], 'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}}}
        arguments = dict(caller_scope=scope, catalog=descriptor['skills'], entry='dk-pr-fix', scope=expected,
            config_sha256=hashlib.sha256(config).hexdigest(),
            inputs_sha256=installed_plans.inputs_digest(projection['inputs']), providers=self._providers, workflow=PLAN)
        report = entry_inspection.evidence(
            self.engine.inspect_entry_plan_pure_v1(entry=copy.deepcopy(selection)), **arguments)
        selection['expected_identity'] = report['identity']
        repeated = entry_inspection.evidence(
            self.engine.inspect_entry_plan_pure_v1(entry=copy.deepcopy(selection)), **arguments)
        if (repeated != report or self.engine.package_identity(root=root) != identity or
                admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') != config):
            raise BindingError('prospective entry capture changed during inspection')
        self._plan_capture = (copy.deepcopy(selection), arguments, identity, config)
        self._plan_evidence = copy.deepcopy(report)
        # Actual saved-configuration capability is the reachable configuration
        # subsidiary, not an unsupported future execution graph. Validator and
        # question controls are independently added by structural_admission.
        probe = {'prompt': configuration_binding.PROMPTS['change'], 'model': self.controls.get('model', ''),
                 'input': {'assignment': record, 'files': {}}}
        _, _, binding = self._change_report(probe, 'cf-config-proposed-controls')
        if self._change_binding is not None and binding != self._change_binding:
            raise BindingError('proposed configuration controls differ from original admission')
        self._change_binding = binding
        return self.capability(binding)

    def structural_admission(self, *, defaults=None, **arguments):
        try:
            prepared = admission.prepare(**arguments, defaults=defaults, read_asset=self.read_asset)
            if prepared['preflight'] != 'prepared':
                return prepared
            record = prepared['prepared']
            self.check_enclosing_scope()
            self._roles(record)
            admission.require(not record['custom']['skills'], 'custom.skills', 'installed supplied skills remain unsupported')
            selected = entries.ENTRIES[self.context['skill']]['adapter']
            own_preset = (len(record['tasks']) == 1 and record['tasks'][0]['adapter'] == selected)
            if own_preset:
                admission.require(not any(value['effective'] for value in record['effective_permissions'].values()),
                                  'permissions', 'configuration proposal sessions perform no publication')
                probe = {'prompt': configuration_binding.PROMPTS['change'], 'model': self.controls.get('model', ''),
                         'input': {'assignment': record, 'files': {}}}
                _, _, binding = self._change_report(probe, 'cf-config-change-structural')
                self._change_binding = binding
                target = self.capability(binding)
            else:
                admission.require(all(record['options'][key]['value'] == admission.DEFAULTS[key]
                                      for key in ('tasks', 'finalizers', 'reviewers')),
                                  'configuration.plan', 'saved changes require the complete bundled default plan')
                target = self._prospective(record)
            scoped = {'target': target}
            if record['semantic_required']:
                session, scope = self._semantic_session({'prompt': validator_binding.PROMPT,
                    'input': {'assignment': record, 'files': {}}}, 'semantic-structural-validator', 'validation')
                _, self._validator_binding = self._inspect_semantic(session, scope)
                session, scope = self._semantic_session({'prompt': 'Resolve the exact proposal.', 'evidence_id': 'structural',
                    'payload': {'request_id': 'structural', 'assessment': {}}}, 'semantic-structural-question', 'clarification')
                _, self._question_binding = self._inspect_semantic(session, scope)
                scoped['validator'] = self.capability(self._validator_binding)
                scoped['question'] = {key: copy.deepcopy(self._question_binding[key])
                    for key in ('selected_role', 'selected_runtime', 'policy_revision', 'boundary')}
            else:
                # Proposal questions can arise before semantic custom text exists.
                session, scope = self._semantic_session({'prompt': 'Resolve the exact proposal.', 'evidence_id': 'structural',
                    'payload': {'request_id': 'structural', 'assessment': {}}}, 'semantic-structural-question', 'clarification')
                _, self._question_binding = self._inspect_semantic(session, scope)
            role = self._configuration_role
            bindings = {role: {'provider': admission.CLAUDE_PROVIDER, 'scoped_evidence': scoped}}
            result = admission._finish(record, {'engine': self.admission_engine, 'engine_required': [], 'required': [],
                'bindings': bindings, 'purposes': {'validation': role, 'configuration': role}})
            if not own_preset:
                result['prospective_plan'] = {'identity': self._plan_evidence['identity'],
                    'status': self._plan_evidence['status'], 'execution_authority': 'none',
                    'plan': copy.deepcopy(self._plan_evidence['plan'])}
                result['admission']['evidence_refs'].append('prospective:' + self._plan_evidence['identity'])
            self.check_enclosing_scope(reserve=not self.inspect_only)
            return result
        except admission.AdmissionError as error:
            return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
                    'error': {'path': error.path, 'message': error.message}}
        except (BindingError, KeyError, TypeError, ValueError, OSError) as error:
            return {'preflight': 'blocked', 'structural': 'pending', 'semantic': None,
                    'error': {'path': 'configuration_plan', 'message': str(error)}}

    def verify_configuration_write(self, result, document):
        """Recheck the exact original pure capture after semantic work, before CAS."""
        if (self._plan_capture is None or self._plan_evidence is None or
                result.get('prospective_plan', {}).get('identity') != self._plan_evidence['identity'] or
                admission.digest(document) != result['snapshot']['sources']['configuration_digest']):
            raise BindingError('configuration write lacks its exact prospective document binding')
        selection, arguments, identity, config = self._plan_capture
        report = entry_inspection.evidence(
            self.engine.inspect_entry_plan_pure_v1(entry=copy.deepcopy(selection)), **arguments)
        if (report != self._plan_evidence or
                self.engine.package_identity(root=selection['intent']['derived_root']) != identity or
                admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') != config):
            raise BindingError('prospective default plan changed before configuration write')

    def _send(self, session, report, application_request):
        try:
            return super()._send(session, report, application_request)
        except semantic.SessionPending as pending:
            if session['purpose'] == 'clarification':
                raise semantic.SessionPending(pending.status, {**pending.evidence,
                    'question': copy.deepcopy(session['intent']['inputs'])}) from None
            raise

    def native_session(self, task):
        if self._change_binding is None:
            raise BindingError('configuration proposal has no structural admission')
        inputs = configuration_binding.session_inputs(task, self.roots)
        session, report, binding = self._change_report(inputs, task['claim'])
        if binding != self._change_binding or task.get('agent') != self._configuration_role:
            raise BindingError('configuration proposal controls differ from admission')
        application = task['claim'].rsplit('-', 1)[0]
        return self.configuration_session(task, session=session, report=report, application_request=application)


def dispatch(context, engine):
    """Callable change-only hook; caller cannot select a store, workflow or role."""
    try:
        admission.require(type(context.get('version')) is int and context['version'] == 1 and context.get('skill') in ('dk-config', 'dk-preferences'),
                          'dispatcher', 'only version-one saved configuration changes are supported')
        admission.require(context['scope']['skill'] == context['skill'], 'dispatcher.scope', 'entry scope differs')
        inputs = admission.fields(context['request']['inputs'], 'inputs', ('mode', 'prompt', 'input'), ('model', 'turns'))
        admission.require(inputs['mode'] == 'change', 'inputs.mode', 'requires a saved configuration change')
        admission.require(isinstance(inputs.get('model', ''), str), 'inputs.model', 'must be text')
        admission.require(type(inputs.get('turns', 8)) in (int, float) and inputs.get('turns', 8) == 8,
                          'inputs.turns', 'configuration changes use the declared eight-turn bound')
        payload = admission.fields(inputs['input'], 'inputs.input',
            ('schema_version', 'request', 'deployment', 'configuration'), ('invocation', 'options'))
        admission.require(type(payload['schema_version']) is int and payload['schema_version'] == 1,
                          'inputs.input.schema_version', 'unsupported change schema')
        request = copy.deepcopy(payload['request'])
        original = admission.resolve_request(request)
        admission.require(original['original_instructions'] == inputs['prompt'], 'inputs.prompt', 'must preserve original ask')
        admission.require(not original['authorizations'], 'request.authorizations', 'saved settings grant no remote authority')
        admission.resolve_deployment(payload['deployment'])
        controls = entries.check_controls(context['skill'], {'model': inputs['model']} if inputs.get('model') else None)
        entries.check_options(context['skill'], payload.get('options'))
        invocation = {} if payload.get('invocation') is None else payload['invocation']
        admission.fields(invocation, 'invocation', (), ('prompts',))
        admission.require(payload['configuration'] is None, 'configuration', 'saved changes read the canonical suite store')
        install, repository = Path(context['scope']['original_root']), Path(context['scope']['workspace'])
        transport = ConfigurationTransport(context, engine, install=install, roots={'repository': repository}, controls=controls)
        transport.check_enclosing_scope()
        state_paths(transport)
        # Captured documents are not the write base. Require null to avoid an
        # ambiguous imported configuration competing with canonical readback.
        local = admission.prepare(request=request, configuration=None,
            invocation={'options': entries.preset(context['skill'], entries.ENTRIES[context['skill']]['adapter']),
                        'prompts': copy.deepcopy(invocation.get('prompts', []))},
            deployment=payload['deployment'], roles=dk_pr_fix.role_catalog(install),
            roots={**transport.roots, dk_pr_fix.INSTALL_ROOT: install}, read_asset=transport.read_asset)
        if local['preflight'] != 'prepared':
            return {'status': local['preflight'], 'admission': local}
        transport._roles(local['prepared'])
        transport.verify_installation()
        transport.check_enclosing_scope(reserve=True)
        ledger = transport.open_ledger()
        try:
            return configuration.configure(context['skill'], request=request, store=ConfigurationStore(transport),
                ledger=ledger, deployment=payload['deployment'], repository=repository, transport=transport,
                options=payload.get('options'), invocation=invocation, install=install, controls=controls)
        finally:
            ledger.close()
    except semantic.SessionPending as pending:
        return {'status': pending.status, 'session': copy.deepcopy(pending.evidence)}
    except (BindingError, acceptance.LedgerError) as error:
        return {'status': 'blocked', 'error': {'path': 'configuration_state', 'message': str(error)}}
    except admission.AdmissionError as error:
        return {'status': 'rejected', 'error': {'path': error.path, 'message': error.message}}
    except (KeyError, TypeError, ValueError, OSError) as error:
        return {'status': 'blocked', 'error': {'path': 'configuration', 'message': str(error)}}
