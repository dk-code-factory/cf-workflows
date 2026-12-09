"""One lifecycle for installed public workflow entries."""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import admission, dk_pr_fix
from .validator_binding import BindingError


@dataclass(frozen=True)
class WorkflowEntry:
    entries: tuple[str, ...]
    transport: Callable
    prepare: Callable
    label: str
    validate: Callable | None = None


def dispatch(context, engine, spec, *, retained_root=None):
    entry = context['skill']
    scope = context['scope']
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        entry in spec.entries and scope['skill'] == entry,
        'dispatcher.scope', spec.label + ' scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed ' + spec.label + ' requires the pinned workflow-result API')
    if spec.validate is not None:
        spec.validate(context['request']['inputs'])
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = spec.transport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        prepared = spec.prepare(entry, context['request']['inputs'], repository=repository,
                                transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
