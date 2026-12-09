"""Closed whole014 inverse; no branch/name based stripping."""
import ast
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
MANIFEST=ROOT/'tests/fixtures/selected_current_continuation/inverse.json'


def restore(path,raw):
    row=json.loads(MANIFEST.read_bytes())['files'][path]
    if path=='cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py' and \
        hashlib.sha256(raw).hexdigest()!=row['current_sha256']:
        from shared_source_inverse_composition import restore as restore_shared
        raw=restore_shared('selected',path,raw)
    if hashlib.sha256(raw).hexdigest()!=row['current_sha256']:
        raise ValueError('current selected continuation source changed')
    lines=raw.decode().splitlines(keepends=True)
    for change in reversed(row['changes']):
        if ''.join(lines[change['start']:change['stop']])!=change['current']:
            raise ValueError('current selected continuation seam changed')
        lines[change['start']:change['stop']]=change['original'].splitlines(keepends=True)
    result=''.join(lines).encode()
    if result!=row['original'].encode()or hashlib.sha256(result).hexdigest()!=row['original_sha256']or \
        ast.dump(ast.parse(result))!=ast.dump(ast.parse(row['original'])):
        raise ValueError('whole original selected action source changed')
    return result
