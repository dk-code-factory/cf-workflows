"""Exact finite action-join inverse, retaining whole original source witnesses."""
import ast
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
MANIFEST=Path(__file__).with_name('fixtures')/'selected_current_action/inverse.json'


def restore(path,raw):
    from current_main_aggregate_inverse import is_current, restore as restore_join
    if is_current(path, raw):
        raw = restore_join('aggregate', path, raw)
    import selected_current_continuation_inverse as continuation
    current=json.loads(continuation.MANIFEST.read_bytes())['files']
    if path in current:
        if hashlib.sha256(raw).hexdigest()!=current[path]['current_sha256']:
            from shared_source_inverse_composition import restore
            raw=restore('selected',path,raw)
        raw=continuation.restore(path,raw)
    row=json.loads(MANIFEST.read_bytes())['files'][path]
    lines=raw.decode().splitlines(keepends=True)
    for change in reversed(row['changes']):
        start,stop=change['start'],change['stop']
        if ''.join(lines[start:stop])!=change['current']:
            raise ValueError('finite current action seam changed')
        lines[start:stop]=change['original'].splitlines(keepends=True)
    result=''.join(lines).encode()
    if result!=row['original'].encode() or hashlib.sha256(result).hexdigest()!=row['original_sha256']:
        raise ValueError('whole original action source changed')
    if ast.dump(ast.parse(result))!=ast.dump(ast.parse(row['original'])):
        raise ValueError('whole original action AST changed')
    return result
