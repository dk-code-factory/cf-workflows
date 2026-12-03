"""Installed PR-fix main execution through the engine's enclosing-workflow API.

The engine owns the original root and its imminent occurrence admission. This
route retains one exact intent before starting it. Its status deliberately
reports engine lifecycle separately from application completion and readiness.
"""
import copy
import hashlib
import re

from . import admission, derived_package, dk_pr_fix, installed_plans
from .installed_semantics import SemanticTransport
from .validator_binding import BindingError


class WorkflowTransport(SemanticTransport):
    """The default, no-custom-input PR-fix path; subsidiary routes stay separate."""

    def structural_admission(self, *, defaults=None, **arguments):
        try:
            prepared = admission.prepare(**arguments, defaults=defaults, read_asset=self.read_asset)
            if prepared['preflight'] != 'prepared':
                return prepared
            record = prepared['prepared']
            self.check_enclosing_scope()
            admission.require(self.context['skill'] == 'dk-pr-fix', 'target.procedure',
                              'only the installed dk-pr-fix main procedure is supported')
            admission.require(not record['semantic_required'], 'custom',
                'the installed main execution route does not yet support custom prompts or supplied skills')
            rejected = dk_pr_fix._constraints({'snapshot': dk_pr_fix.prepared_snapshot(record)},
                                               'fix', dk_pr_fix.WORKFLOW)
            if rejected:
                raise admission.AdmissionError(*rejected)
            projection = dk_pr_fix.prepared_projection(record)
            root, identity = derived_package.stage(self.context, self.engine, self.retained_root,
                                                    target=dk_pr_fix.ENTRY, public=True)
            scope = self.context['scope']
            workflow = {'intent': {'scope': copy.deepcopy(scope), 'derived_root': root,
                'derived_digest': identity['digest'], 'inputs': projection['inputs'],
                'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}}}
            expected_scope = {'original_package_digest': scope['original_digest'],
                'derived_package_digest': identity['digest'], 'host_digest': scope['host_digest'],
                'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
            config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
            pure = installed_plans.evidence(self.engine.inspect_workflow_pure_v1(workflow=copy.deepcopy(workflow)),
                scope=expected_scope, config_sha256=hashlib.sha256(config).hexdigest(),
                inputs_sha256=installed_plans.inputs_digest(projection['inputs']),
                providers=record['runtime']['providers'], workflow=dk_pr_fix.ENTRY)
            if not pure['bound']:
                raise BindingError('engine rejected the complete installed main plan')
            workflow['expected_pure_identity'] = pure['identity']
            # A pending graph is captured, not a claim that future occurrences
            # have already been admitted. The engine rechecks them at dispatch.
            selected = pure['selected_role']
            capability = {'engine': identity['engine_version'], 'required': [], 'engine_required': [],
                'bindings': {selected: {'provider': record['runtime']['providers'][selected],
                    'scoped_evidence': {'workflow': pure}}}}
            self.workflow, self.pure, self.package_identity = workflow, pure, identity
            self.check_enclosing_scope(reserve=True)
            return admission._finish(record, capability)
        except admission.AdmissionError as error:
            return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
                    'error': {'path': error.path, 'message': error.message}}
        except (BindingError, KeyError, TypeError, ValueError, OSError, RuntimeError) as error:
            return {'preflight': 'blocked', 'structural': 'pending', 'semantic': None,
                    'error': {'path': 'workflow_plan', 'message': str(error)}}

    def _projection(self, projection, workflow, *, run_id=None):
        admission.fields(projection, 'workflow', ('version', 'run_id', 'status', 'package', 'provenance'))
        admission.require(type(projection['version']) is int and projection['version'] == 1 and
            isinstance(projection['run_id'], str) and re.fullmatch('[0-9a-f]{32}', projection['run_id']) and
            projection['status'] in ('queued', 'running', 'waiting', 'interrupted', 'needs_attention',
                                     'succeeded', 'failed', 'canceled', 'skipped'),
            'workflow', 'invalid original root projection')
        if run_id is not None:
            admission.require(projection['run_id'] == run_id, 'workflow.run_id', 'original root changed')
        scope = self.context['scope']
        provenance = projection['provenance']
        admission.fields(provenance, 'workflow.provenance', ('version', 'request_id', 'request_digest',
            'workspace_digest', 'source_digest', 'host_digest', 'skill', 'purpose'), ('native_role',))
        expected = {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
            'skill': 'dk-pr-fix', 'purpose': 'workflow'}
        admission.require({key: provenance[key] for key in expected} == expected and
            provenance.get('native_role', '') == workflow.get('native_role', ''),
            'workflow.provenance', 'retained root belongs to another original request')
        package_identity = projection['package']
        admission.fields(package_identity, 'workflow.package',
            ('name', 'version', 'engine_version', 'skill', 'workflow', 'digest', 'host_digest'))
        admission.require(package_identity['name'] == 'cf-workflows' and package_identity['skill'] == 'dk-pr-fix' and
            all(package_identity[key] == self.package_identity[key] for key in ('version', 'engine_version')) and
            package_identity['workflow'] == dk_pr_fix.ENTRY and package_identity['digest'] == workflow['intent']['derived_digest'] and
            package_identity['host_digest'] == scope['host_digest'], 'workflow.package',
            'retained root has another captured package')
        return projection

    def execute(self, prepared):
        """Reserve once; uncertain starts reconcile only through original lookup."""
        workflow = copy.deepcopy(self.workflow)
        admission.require(workflow['intent']['inputs'] == prepared['inputs'], 'workflow.inputs',
                          'admitted projection differs from the captured main plan')
        dk_pr_fix.stage_request(prepared)
        parent = derived_package.safe_directory(self.retained_root / 'workflows')
        path = parent / 'main.json'
        with derived_package.lock(parent / 'main.lock'):
            if path.exists() or path.is_symlink():
                record = derived_package.read(path)
                admission.fields(record, 'workflow_reservation', ('schema_version', 'workflow', 'attempted', 'run_id'))
                admission.require(type(record['schema_version']) is int and record['schema_version'] == 1 and
                    type(record['attempted']) is bool and isinstance(record['run_id'], str),
                    'workflow_reservation', 'invalid retained main reservation')
                original = record['workflow']
                admission.require(isinstance(original, dict) and
                    (not record['attempted'] or (isinstance(original.get('expected_identity'), str) and
                        admission.SHA256.fullmatch(original['expected_identity']))) and
                    (not record['run_id'] or (record['attempted'] and
                        re.fullmatch('[0-9a-f]{32}', record['run_id']))),
                    'workflow_reservation', 'invalid retained main plan identity')
                admission.require({key: value for key, value in original.items() if key != 'expected_identity'} == workflow,
                    'workflow_reservation', 'original main intent changed')
                workflow = original
            else:
                record = {'schema_version': 1, 'workflow': workflow, 'attempted': False, 'run_id': ''}
                derived_package.write(path, record)
            if record['attempted']:
                found = self.engine.lookup_workflow(workflow=copy.deepcopy(workflow))
                admission.require(isinstance(found, dict) and type(found.get('found')) is bool,
                                  'workflow.lookup', 'invalid original lookup')
                if not found['found']:
                    return {'status': 'waiting', 'phase': 'reconciliation', 'uncertain': True,
                            'application_completion': 'pending', 'ready': None,
                            **({'run_id': record['run_id']} if record['run_id'] else {})}
                run = found['retained']
            else:
                configured = self.engine.inspect_workflow(workflow=copy.deepcopy(workflow))
                admission.require(isinstance(configured, dict) and configured.get('bound') is True and
                    configured.get('selection_binding') == 'actual-configured-runner' and
                    configured.get('selected_role') == self.pure['selected_role'] and
                    configured.get('selected_runtime') == self.pure['selected_runtime'] and
                    configured.get('pending') == self.pure['pending'] and
                    configured.get('admitted') == self.pure['admitted'] and
                    isinstance(configured.get('identity'), str) and admission.SHA256.fullmatch(configured['identity']),
                    'workflow.plan', 'configured engine did not bind the exact main plan')
                workflow['expected_identity'] = configured['identity']
                record = {**record, 'workflow': workflow, 'attempted': True}
                derived_package.write(path, record)
                try:
                    run = self.engine.start_workflow(workflow=copy.deepcopy(workflow))
                except Exception as error:
                    return {'status': 'waiting', 'phase': 'reconciliation', 'uncertain': True,
                            'application_completion': 'pending', 'ready': None,
                            'error': {'path': 'workflow.start', 'message': str(error)}}
            run = self._projection(run, workflow, run_id=record['run_id'] or None)
            if not record['run_id']:
                record = {**record, 'run_id': run['run_id']}
                derived_package.write(path, record)
            status = self.engine.workflow_status(workflow=copy.deepcopy(workflow), run_id=run['run_id'])
            admission.fields(status, 'workflow_status', ('version', 'workflow', 'plan_identity', 'terminal', 'succeeded'))
            self._projection(status['workflow'], workflow, run_id=run['run_id'])
            actual = status['workflow']['status']
            admission.require(type(status['version']) is int and status['version'] == 1 and
                status['plan_identity'] == workflow['expected_identity'] and type(status['terminal']) is bool and
                type(status['succeeded']) is bool and status['terminal'] == (actual in
                    ('succeeded', 'failed', 'canceled', 'skipped')) and status['succeeded'] == (actual == 'succeeded'),
                'workflow_status', 'inconsistent original root lifecycle')
            gates = self.engine.read_workflow_gates(workflow=copy.deepcopy(workflow), run_id=run['run_id'])
            admission.fields(gates, 'workflow_gates', ('version', 'session', 'plan_identity', 'gates'))
            self._projection(gates['session'], workflow, run_id=run['run_id'])
            admission.require(type(gates['version']) is int and gates['version'] == 1 and
                gates['plan_identity'] == workflow['expected_identity'] and isinstance(gates['gates'], list) and
                all(isinstance(gate, dict) for gate in gates['gates']),
                'workflow_gates', 'question records belong to another original main plan')
            return {'status': 'engine_complete' if status['succeeded'] else 'blocked'
                    if status['terminal'] or actual == 'needs_attention' else 'waiting',
                'run_id': run['run_id'], 'engine_status': actual, 'engine_terminal': status['terminal'],
                'engine_succeeded': status['succeeded'], 'plan_identity': workflow['expected_identity'],
                'application_completion': 'pending', 'ready': None, 'gates': gates}
