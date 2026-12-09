"""Restore only the reviewed depth guard before historical admission inverses."""
import hashlib
import json
from pathlib import Path

FIXTURE = Path(__file__).parent / 'fixtures/json_depth_guard/inverse.json'
ORIGINAL_SHA256 = '7f8f4745286dc04a9085106c5c44f5013aa0cb528e043459bb74d228d114d1be'
CORE_FIXTURE = FIXTURE.with_name('core-inverse.json')
CORE_ORIGINAL_SHA256 = '496663345c2f98d75f83515d9563fa0f884ca1e9d4428b9b0c7a0af714c8f10b'


def restore(raw):
    return _restore(raw, FIXTURE, ORIGINAL_SHA256)


def restore_core(raw):
    return _restore(raw, CORE_FIXTURE, CORE_ORIGINAL_SHA256)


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
