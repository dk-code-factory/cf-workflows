"""One public current selected main through the original engine workflow API.

The canonical producer admits and captures the original supplied occurrence.
Only the engine starts the unchanged main workflow. Attempted starts reopen by
lookup alone; absent or partial retained evidence is never rebuilt as authority.
"""
import copy
import hashlib
import os
from pathlib import Path

from . import (admission, derived_package, dk_pr_fix, installed_plans,
               installed_workflow_state, selected_current_capsule,
               selected_current_workflow_state as state)
from .installed_workflows import MainTransport
from .selected_current_inputs import CurrentInitialSelectedTransport
from .validator_binding import BindingError


def applicable(context):
    """Select by the original declaration, never a caller runtime/profile flag."""
    inputs = context.get('request', {}).get('inputs')
    invocation = inputs.get('invocation') if type(inputs) is dict else None
    return (context.get('skill') == 'dk-pr-fix' and type(invocation) is dict
        and type(invocation.get('skills')) is list and bool(invocation['skills']))


class CurrentSelectedMain(MainTransport):
    """Reuse the original public observer; keep selected admission separately sealed."""
    def __init__(self, context, engine, *, retained_root=None):
        state.require(applicable(context), 'current selected main declaration required')
        scope = context['scope']
        super().__init__(context, engine, install=Path(scope['original_root']),
            roots={'repository': Path(scope['workspace']), dk_pr_fix.INSTALL_ROOT: Path(scope['original_root'])},
            retained_root=retained_root)
        self.directory = self.retained_root / state.DIRECTORY
        self.path = self.directory / (self.request_key + '.json')
        self.witness_path = self.directory / (self.request_key + '.reserved')

    def _end(self):
        return self.caller_end_ns()

    def _read(self):
        # These exact two names are the whole start association, not a scan for
        # any matching result. A first-write cut is retained uncertainty.
        exists = [os.path.lexists(path) for path in (self.witness_path, self.path)]
        state.require(all(exists), 'partial current selected workflow state; restore original evidence')
        state.require(derived_package.read(self.witness_path) == state.witness(self.context),
            'current selected workflow reservation differs')
        record = derived_package.read(self.path)
        state.validate(record, self.retained_root, self.context)
        return record

    def _current_package(self, record):
        self._end()
        basis = state.validate(record, self.retained_root, self.context)
        state.require(basis is not None, 'current selected preparation interrupted; restore original evidence')
        state.require(self.engine.package_identity(root=record['capsule_root']) == record['identity'],
            'original current selected package changed')
        self._end()
        # Check the source again AFTER the external engine observation.
        state.validate(record, self.retained_root, self.context)
        self.identity, self.pure = record['identity'], record['pure']
        self.workflow = record['workflow']
        return basis

    def _producer(self):
        producer = CurrentInitialSelectedTransport(self.context, self.engine, roots=self.roots,
            install=self.install, retained_root=self.retained_root)
        # The live caller coordinate belongs to this invocation. The base
        # transport removed it only from its durable context copy.
        producer._caller_deadline = copy.deepcopy(self._caller_deadline)
        return producer

    def resume(self):
        self._end(); self.check_enclosing_scope(reserve=False)
        exists = [os.path.lexists(path) for path in (self.witness_path, self.path)]
        if not any(exists):
            return None
        derived_package.safe_directory(self.directory)
        with derived_package.lock(self.directory / (self.request_key + '.lock')):
            record = self._read()
            if record['state'] == 'waiting':
                producer = self._producer()
                state.require(producer._selected_slots() == record['semantic_slots'],
                    'original pending selected semantic session changed; restore retained evidence')
                pending = self._prepare_original(producer)
            else:
                self._current_package(record)
                if record['state'] == 'prepared' and self.context['request']['inputs'].get('phase', 'admit') == 'admit':
                    return self.finish(record['admission'], record)
                if record['state'] != 'attempted':
                    # A cut without a published pending session remains held.
                    raise BindingError('unattempted current selected workflow requires original recovery')
                result = self.lookup(record['workflow'])
                self._end(); self._read()
                return result
        return self.finish(*pending)

    def prepare(self):
        self._end(); self.check_enclosing_scope(reserve=True)
        derived_package.safe_directory(self.directory)
        with derived_package.lock(self.directory / (self.request_key + '.lock')):
            state.require(not any(os.path.lexists(p) for p in (self.witness_path, self.path)),
                'original current selected workflow already reserved')
            derived_package.write(self.witness_path, state.witness(self.context))
            derived_package.write(self.path, state.preparing(self.context))
            return self._prepare_original(self._producer())

    def _prepare_original(self, producer):
        self._end()
        inputs = self.context['request']['inputs']
        prepared = dk_pr_fix.preflight(request=copy.deepcopy(inputs['request']),
            configuration=copy.deepcopy(inputs['configuration']),
            invocation=copy.deepcopy(inputs['invocation']),
            deployment=copy.deepcopy(inputs['deployment']), repository=self.roots['repository'],
            transport=producer, install=self.install)
        self._end()
        if prepared['preflight'] != 'admitted':
            if prepared['preflight'] == 'waiting' and prepared.get('pending', {}).get('phase') in ('validator', 'reconciliation'):
                record = state.waiting(self.context, producer._selected_slots())
                state.validate(record, self.retained_root, self.context)
                derived_package.write(self.path, record)
            return prepared, None
        published = selected_current_capsule.stage(producer)
        self._end()
        _, capsule, _, _, _ = state.capsule_basis(self.retained_root, self.context, published['root'])
        state.require(capsule == published['capsule'], 'current selected publication changed')
        identity = self.engine.package_identity(root=published['root'])
        self._end()
        workflow = {'intent': {'scope': copy.deepcopy(self.context['scope']),
            'derived_root': published['root'], 'derived_digest': identity['digest'],
            'inputs': copy.deepcopy(capsule['original']['projection']['inputs']),
            'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}}}
        raw = self.engine.inspect_workflow_pure_v1(workflow=copy.deepcopy(workflow))
        self._end()
        config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
        pure = state.pure(raw, context=self.context, identity=identity, capsule=capsule,
            config_sha256=hashlib.sha256(config).hexdigest())
        state.require(hashlib.sha256(config).hexdigest() ==
            capsule['original']['source_proposal']['structural']['config_sha256'],
            'selected public configuration changed after canonical preparation')
        workflow['expected_pure_identity'] = pure['identity']
        record = {**state.preparing(self.context), 'state': 'prepared',
            'capsule_root': published['root'], 'capsule_key': capsule['key'],
            'identity': identity, 'pure': pure, 'workflow': workflow, 'admission': copy.deepcopy(prepared)}
        self._current_package(record)
        state.require(self.engine.inspect_workflow_pure_v1(workflow=copy.deepcopy(workflow)) == raw,
            'current selected full-plan capture changed')
        self._end(); state.validate(record, self.retained_root, self.context)
        derived_package.write(self.path, record)
        return prepared, record

    def finish(self, prepared, record):
        if record is None:
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        if self.context['request']['inputs'].get('phase', 'admit') == 'admit':
            return {'status': 'admitted', 'admission': prepared, 'target_execution': 'not_requested'}
        return self.execute(prepared)

    def execute(self, prepared):
        self._end()
        with derived_package.lock(self.directory / (self.request_key + '.lock')):
            record = self._read(); self._current_package(record)
            state.require(record['state'] == 'prepared'
                and prepared['selected_specialization']['inputs'] == record['workflow']['intent']['inputs']
                and prepared['inputs'] == record['workflow']['intent']['inputs'],
                'selected execution differs from the actual admitted original')
            workflow = copy.deepcopy(record['workflow'])
            configured = installed_workflow_state.configured(
                self.engine.inspect_workflow(workflow=copy.deepcopy(workflow)), record['pure'])
            self._end(); self._current_package(record)
            workflow['expected_identity'] = configured['identity']
            attempted = {**record, 'state': 'attempted', 'workflow': workflow, 'configured': configured}
            state.validate(attempted, self.retained_root, self.context)
            # Keep the original request publication, original helper guards and
            # actual source/HostDigest. This performs no claim/report operation.
            dk_pr_fix.stage_request(prepared)
            self._end(); state.validate(attempted, self.retained_root, self.context)
            derived_package.write(self.path, attempted)
            try:
                run = self.engine.start_workflow(workflow=copy.deepcopy(workflow))
            except Exception:
                return {'status': 'waiting', 'phase': 'reconciliation', 'uncertain': True}
            self._end(); self._read()
            self.identity, self.pure, self.workflow = record['identity'], record['pure'], workflow
            result = self.observe(workflow, run, _once=True)
            self._end(); self._read()
            return result


def dispatch(context, engine, *, retained_root=None):
    """Fixed public entry; arbitrary runtime, workflow and result selectors do not exist."""
    transport = CurrentSelectedMain(context, engine, retained_root=retained_root)
    try:
        if context['request']['inputs'].get('phase', 'admit') == 'run':
            admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                'installed main requires the separately pinned workflow-result API')
        result = transport.resume()
        if result is not None:
            return result
        return transport.finish(*transport.prepare())
    except (BindingError, admission.AdmissionError, OSError, RuntimeError, AttributeError, KeyError, TypeError, ValueError) as error:
        return {'status': 'blocked', 'error': {'path': 'current_selected_workflow', 'message': str(error)}}
