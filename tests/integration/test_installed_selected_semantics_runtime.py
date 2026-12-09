"""Tests that require the real agent-workflow engine."""
from test_installed_selected_semantics import *
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from unittest.mock import patch
from test_admission import Fixture
from test_selected_skill_target_runtime import GeneratedCase, IdentityPort, local_preparation
from test_scoped_admission import report as pure_report
from cf_workflows import (acceptance, admission, component_controls, derived_package,
                          scoped_admission, semantic, validator_binding, dk_pr_fix, runtime_package, installed_sessions)
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport, VALIDATOR_ROLE
from cf_workflows.validator_binding import BindingError
from test_installed_selected_semantics import SelectedChecks
import test_installed_selected_semantics as _offline


def component_report(component, install, repository):
    """Independent scripted wire producer, using actual captured files/inputs."""
    scope = component['intent']['scope']
    workspace = hashlib.sha256(scope['workspace'].encode()).hexdigest()
    # Go struct order in workflows.DispatchProvenance, not map-key order.
    provenance = {'version': scope['version'], 'request_id': scope['request_id'],
        'request_digest': scope['request_digest'], 'workspace_digest': workspace,
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'], 'skill': scope['skill']}
    encoded = json.dumps(provenance, ensure_ascii=False, separators=(',', ':'))
    for char, escaped in (('&', '\\u0026'), ('<', '\\u003c'), ('>', '\\u003e'),
                          ('\u2028', '\\u2028'), ('\u2029', '\\u2029')):
        encoded = encoded.replace(char, escaped)
    caller = hashlib.sha256(b'dispatcher-component-controls-v1\0' + encoded.encode()).hexdigest()
    root = Path(component['intent']['derived_root'])
    # The real specializer maps the literal definition name to a generated role.
    manifest = admission.load_json((root / derived_package.SELECTED_MANIFEST).read_bytes())
    [selected] = manifest['bindings'].values()
    definition = root / selected['role']
    domain = 'native-occurrence-reuse-v1'
    workspace_identity = component_controls.digest(scope['workspace'], domain)
    evidence = {'version': 1, 'kind': 'dispatcher-component-controls-v1', 'identity': 'a' * 64,
        'status': 'controls_admitted', 'execution_authority': 'none', 'task_payload': 'not_validated',
        'provenance': {'caller_digest': caller, 'original_package_digest': scope['original_digest'],
            'derived_package_digest': component['intent']['derived_digest'], 'host_digest': scope['host_digest'],
            'request_digest': scope['request_digest'], 'workspace_digest': workspace,
            'component': component['component'],
            'coordinate': component['component'] + '/jobs/' + component['job'] + '/steps/' + str(component['step']),
            'original_component_file_sha256': hashlib.sha256((install / component['component']).read_bytes()).hexdigest(),
            'derived_component_file_sha256': hashlib.sha256((root / component['component']).read_bytes()).hexdigest(),
            'original_closure_digest': 'c' * 64, 'derived_closure_digest': 'd' * 64, 'catalog_digest': 'e' * 64,
            'config_sha256': hashlib.sha256((repository / 'agents.yml').read_bytes()).hexdigest(),
            'sources_digest': 'f' * 64,
            'inputs_digest': component_controls.digest(component['inputs'], 'dispatcher-component-controls-v1')},
        'definition_sha256': hashlib.sha256(definition.read_bytes()).hexdigest(), 'definition_digest': '1' * 64,
        'output_digest': '2' * 64, 'selected_role': 'task', 'selected_runtime': 'codex-app-server@0.172.0',
        'effective_controls': {'model': selected['model'], 'effort': '', 'native_tools': [], 'broker_grants': [],
            'turns': component['inputs']['turns'], 'turn_ceiling': component['inputs']['turns'], 'formatting_tool': True},
        'scoped': {'version': 1, 'status': 'admitted', 'runtime_identity': '3' * 64,
            'workspace_identity': workspace_identity, 'skill_status': 'admitted', 'skill_identity': '4' * 64,
            'identity': component_controls.digest(['3' * 64, workspace_identity, 'admitted', '4' * 64], domain)}}
    # Scripted identity binds all inputs, including the outer input projection.
    evidence['identity'] = admission.digest({'evidence': evidence, 'intent': component['intent']})
    return evidence


class CodexSelected(SelectedChecks, GeneratedCase):
    host = 'codex'


class ClaudeSelected(SelectedChecks, GeneratedCase):
    host = 'claude'
