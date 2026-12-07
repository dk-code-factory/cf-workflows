"""Finite read-only guard for the actual Iter capture and routed run family."""
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import sqlite3

from cf_workflows import admission


def database_rows(path):
    with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        raw = {name: [dict(row) for row in db.execute('SELECT * FROM "' + name.replace('"', '""') + '"')]
               for name in tables}
    def wire(value):
        return {'bytes': len(value), 'sha256': hashlib.sha256(value).hexdigest()} if isinstance(value, bytes) else value
    return raw, {name: sorted(({key: wire(value) for key, value in row.items()} for row in rows),
                             key=admission.canonical) for name, rows in raw.items()}


def completed_end(tables, *, capture, workflow, original_deadline, now_ns):
    assert type(now_ns) is int and now_ns >= original_deadline['end_ns'], 'original end has not expired'
    assert capture['attempted'] is workflow['attempted'] is True, 'original attempt missing'
    plan = capture['capture']['expected_identity']
    assert workflow['workflow']['capture_identity'] == plan, 'foreign configured capture join'
    assert capture['binding']['scope'] == workflow['binding']['scope'], 'foreign original scope'
    records = {row['id']: json.loads(row['record']) for row in tables['runs']}
    snapshots = {row['id']: json.loads(row['snapshot']) for row in tables['runs']}
    captures = [row for row in records.values() if row['native_plan_sha'] == plan and
                row['workflow_ref'] == 'workflows/iter-identity.yml']
    roots = [row for row in records.values() if row['native_plan_sha'] == workflow['workflow']['expected_identity'] and
             row['workflow_ref'] == 'workflows/iter.yml']
    assert len(captures) == len(roots) == 1, 'original capture/root inventory differs'
    original_roots = {captures[0]['id'], roots[0]['id']}
    assert all(row['id'] == row['origin_run_id'] for row in captures + roots), 'foreign original root'
    assert all(row['id'] == key and row['origin_run_id'] in original_roots and row['status'] == 'succeeded'
               for key, row in records.items()), 'foreign or incomplete run family'
    assert all(snapshots[key]['caller_deadline'] == original_deadline for key in original_roots), 'original end changed'
    executions = tables['executions']
    assert {row['run_id'] for row in executions} == set(records), 'execution inventory differs'
    assert all(row['status'] == 'succeeded' and row['finalizing'] in (0, 1) for row in executions), 'active execution'
    workers = tables['workers']
    assert all(row['run_id'] in records and row['status'] in ('idle', 'closed') and
        not json.loads(row['record']).get('skill_turn_uncertain', False) for row in workers), 'active or uncertain worker'
    assert {row['worker_id'] for row in tables['messages']} == {row['id'] for row in workers}, 'native inventory differs'
    assert all(row['status'] == 'succeeded' and json.loads(row['record']).get('finished_at') and
        not json.loads(row['record']).get('unsafe_failure_class') for row in tables['messages']), 'active native message'
    assert all(row['run_id'] in records and row['state'] == 'cleaned' for row in tables['invocations']), 'active invocation'
    assert all(row['closed'] == 1 for row in tables['task_groups']), 'active assessment writer'
    assert all(row['root_id'] in original_roots for row in tables['native_handle_scopes']), 'foreign handle scope'
    return math.nextafter((now_ns + 30_000_000_000) / 1e9, -math.inf), roots[0]['id'], captures[0]['id']


def unchanged(before, after):
    assert before == after, 'completed observation changed original execution or evidence'
