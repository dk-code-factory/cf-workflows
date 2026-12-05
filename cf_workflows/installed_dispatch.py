"""Captured host entry for configuration inspection and shared typed admission.

Inputs preserve the public workflow's envelope. Its ``input`` object contains
the original suite request, deployment and captured configuration document.
No filesystem configuration path, write operation or remote authorization is
accepted here. Other entry modes retain separate delivery obligations.
"""
import copy
from pathlib import Path
import tempfile

from . import acceptance, admission, configuration, writes
from .validator_binding import BindingError


class SnapshotStore:
    """A read-only view of the configuration document in the enclosing request."""

    def __init__(self, document):
        self.document = copy.deepcopy(document)

    def read(self):
        if self.document is None:
            return None
        return {**copy.deepcopy(self.document), 'revision': writes.revision(self.document)}


def dispatch(context, engine):
    """Execute the existing configuration procedure through the installed bridge."""
    try:
        if isinstance(context.get('request', {}).get('inputs'), dict) and context['request']['inputs'].get('kind') == 'cf-workflows-admission':
            from . import installed_admission
            admission.require(context.get('version') == 1, 'dispatcher', 'unsupported context version')
            return installed_admission.dispatch(context, engine)
        inputs = context.get('request', {}).get('inputs')
        if (context.get('skill') in ('dk-config', 'dk-preferences') and
                isinstance(inputs, dict) and inputs.get('mode') == 'change'):
            from . import installed_configuration
            return installed_configuration.dispatch(context, engine)
        skill = context.get('skill')
        admission.require(type(context.get('version')) is int and context['version'] == 1 and
                          skill in ('dk-config', 'dk-repo-onboard'),
                          'dispatcher', 'only version 1 configuration inspection is supported')
        scope = context['scope']
        admission.require(isinstance(scope, dict) and scope.get('skill') == skill,
                          'dispatcher.scope', 'the enclosing engine scope must select the public entry')
        inputs = context['request']['inputs']
        required = ('prompt', 'input') if skill == 'dk-repo-onboard' else ('mode', 'prompt', 'input')
        optional = ('mode', 'model', 'turns') if skill == 'dk-repo-onboard' else ('model', 'turns')
        admission.fields(inputs, 'inputs', required, optional)
        mode = 'onboard' if skill == 'dk-repo-onboard' else 'explain'
        admission.require(inputs.get('mode', mode) == mode, 'inputs.mode', 'mode differs from the public entry')
        admission.require(isinstance(inputs.get('model', ''), str), 'inputs.model', 'must be text')
        admission.require(inputs.get('turns', 8) == 8 and type(inputs.get('turns', 8)) in (int, float),
                          'inputs.turns', 'this route uses the declared eight-turn bound')
        payload = admission.fields(inputs['input'], 'inputs.input',
                                   ('schema_version', 'request', 'deployment', 'configuration'), ('phase', 'invocation'))
        admission.require(type(payload['schema_version']) is int and payload['schema_version'] == 1,
                          'inputs.input.schema_version', 'unsupported request schema')
        admission.require(payload.get('phase', 'run') in ('inspect', 'run'),
                          'inputs.input.phase', 'expected inspect or run')
        request = copy.deepcopy(payload['request'])
        admission.resolve_request(request)
        admission.require(request['instructions'] == inputs['prompt'], 'inputs.prompt',
                          'must preserve the exact original request instruction')
        admission.require(not request.get('authorizations'), 'request.authorizations',
                          'configuration inspection accepts no remote-write authorization')
        admission.resolve_deployment(payload['deployment'])
        if mode == 'onboard':
            admission.require(payload['configuration'] is None, 'configuration',
                              'onboarding reads the canonical suite store')
        elif payload['configuration'] is not None:
            admission.check_configuration(payload['configuration'])
        install = Path(scope['original_root'])
        repository = Path(scope['workspace'])
        # These paths originate in the verified enclosing scope, never request data.
        from .installed_semantics import SemanticTransport
        controls = {'model': inputs['model']} if inputs.get('model') else {}
        def inspect_configuration(retained_root=None):
            transport = SemanticTransport(context, engine, roots={'repository': repository, 'cf-workflows': install},
                                        install=install, retained_root=retained_root, controls=controls,
                                        inspect_only=payload.get('phase') == 'inspect')
            transport.admission_mode = mode
            invocation = copy.deepcopy(payload.get('invocation'))
            admission.require(invocation is None or isinstance(invocation, dict), 'invocation', 'must be an object')
            if mode == 'onboard':
                from .installed_configuration import ConfigurationStore
                store = ConfigurationStore(transport)
                return configuration.onboard(request=request, store=store, deployment=payload['deployment'],
                                             repository=repository, transport=transport, install=install,
                                             controls=controls, invocation=invocation)
            ledger = None
            if not transport.inspect_only and invocation and invocation.get('prompts'):
                ledger = transport.deferred_ledger()
            try:
                return configuration.explain(request=request, store=SnapshotStore(payload['configuration']),
                                             deployment=payload['deployment'], repository=repository, transport=transport,
                                             install=install, controls=controls, invocation=invocation, ledger=ledger)
            finally:
                if ledger is not None:
                    ledger.close()
        if payload.get('phase') == 'inspect':
            # Pure inspection needs a derived package, never a retained target journal.
            with tempfile.TemporaryDirectory(prefix='cf-workflows-inspection-') as scratch:
                return inspect_configuration(Path(scratch))
        return inspect_configuration()
    except configuration.SessionPending as pending:
        return {'status': pending.status, 'session': pending.evidence}
    except BindingError as error:
        return {'status': 'blocked', 'error': {'path': 'installed_session', 'message': str(error)}}
    except acceptance.LedgerError as error:
        return {'status': 'blocked', 'error': {'path': 'configuration_ledger', 'message': str(error)}}
    except admission.AdmissionError as error:
        return {'status': 'rejected', 'error': {'path': error.path, 'message': error.message}}
    except (KeyError, TypeError, ValueError, OSError) as error:
        return {'status': 'rejected', 'error': {'path': 'dispatcher',
                                               'message': 'malformed installed request: ' + type(error).__name__}}
