"""Restore only the reviewed depth guard before historical admission inverses."""
import hashlib
import json
from pathlib import Path

FIXTURE = Path(__file__).parent / 'fixtures/json_depth_guard/inverse.json'
ORIGINAL_SHA256 = 'a239583c2986b6e2d2ac5e4ff00f4935b16369c7db8908d102d7f68b440248ef'
CORE_FIXTURE = FIXTURE.with_name('core-inverse.json')
CORE_ORIGINAL_SHA256 = 'a3b90108d5031d6138325bc035028627ed14e716ce9f0ec7057710ca17779859'


def restore(raw):
    from repository_issue_original_inverse import restore_admission
    return _restore(restore_admission(raw), FIXTURE, ORIGINAL_SHA256)


def restore_core(raw):
    from ledger_schema_inverse import restore as restore_schema
    return _restore(restore_schema(raw), CORE_FIXTURE, CORE_ORIGINAL_SHA256)


def _restore(raw, fixture, expected):
    witness = json.loads(fixture.read_bytes())
    if witness['original_sha256'] != expected:
        raise AssertionError('JSON depth inverse target differs')
    text = raw.decode()
    for change in reversed(witness['changes']):
        if not change['new'] or text.count(change['new']) != 1:
            raise AssertionError('JSON depth guard differs from its exact inverse')
        text = text.replace(change['new'], change['old'])
    original = text.encode()
    if hashlib.sha256(original).hexdigest() != expected:
        raise AssertionError('source changed outside its JSON depth guard')
    return original
