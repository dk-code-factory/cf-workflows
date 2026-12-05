"""Closed original-draft proof data only; public execution/caller remains held."""
import re

from . import admission


def check_proof(value):
    """The host accepts coordinates, never requested paths, draft text or readiness."""
    admission.fields(value, 'repository_drafting', ('version', 'kind', 'plan', 'completion_operation',
        'plan_fingerprint', 'logical_run', 'target_digest', 'input_digest', 'reports'))
    admission.require(type(value['version']) is int and value['version'] == 1 and
        value['kind'] == 'repository-drafting-public-proof-v1' and
        isinstance(value['plan'], str) and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', value['plan']) and
        all(isinstance(value[k], str) and admission.SHA256.fullmatch(value[k]) for k in
            ('completion_operation', 'plan_fingerprint', 'target_digest', 'input_digest')) and
        isinstance(value['logical_run'], str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value['logical_run']) and
        isinstance(value['reports'], list) and len(value['reports']) == 1 and
        all(isinstance(ref, str) and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', ref)
            for ref in value['reports']), 'repository_drafting', 'closed original completion proof differs')
    return value
