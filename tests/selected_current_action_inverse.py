"""Exact finite action-join inverse, retaining whole original source witnesses."""
import ast
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
MANIFEST=Path(__file__).with_name('fixtures')/'selected_current_action/inverse.json'


def restore(path,raw):
    import selected_current_continuation_inverse as continuation
    if path == continuation.PREFIX+'prfix/selected_applied.py':
        raw=continuation.restore_current(path,raw,pre_activation=True)
    row=json.loads(MANIFEST.read_bytes())['files'][path]
    from repository_issue_original_inverse import original
    raw = original(None, path, raw)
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
