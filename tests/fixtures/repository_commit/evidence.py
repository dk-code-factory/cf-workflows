"""Lossless typed SQLite evidence for the fixed component's final report."""
import json
from pathlib import Path

from cf_workflows import admission


def cell(value):
    if value is None:
        return ['null']
    if type(value) is bytes:
        return ['blob', value.hex()]
    if type(value) is str:
        return ['text', value]
    if type(value) is int:
        return ['integer', value]
    if type(value) is float:
        return ['real', value.hex()]
    raise TypeError('unsupported SQLite evidence cell type: ' + type(value).__name__)


def family(tables):
    return {'version': 1, 'kind': 'repository-commit-sqlite-rows-v1', 'tables': {
        table: sorted(({key: cell(value) for key, value in row.items()} for row in rows),
                      key=admission.canonical)
        for table, rows in tables.items()}}


def write_report(path, report, *, family_before, family_after):
    """Serialize real BLOB bytes with type tags; never stringify their repr."""
    before, after = family(family_before), family(family_after)
    value = {**report, 'family_before_sha256': admission.digest(before),
             'family_after_sha256': admission.digest(after)}
    Path(path).write_text(json.dumps(value, indent=2) + '\n')
    return value
