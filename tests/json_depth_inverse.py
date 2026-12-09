"""Restore only the reviewed depth guard before historical admission inverses."""
import hashlib
import json
from pathlib import Path

FIXTURE = Path(__file__).parent / 'fixtures/json_depth_guard/inverse.json'
ORIGINAL_SHA256 = '7f8f4745286dc04a9085106c5c44f5013aa0cb528e043459bb74d228d114d1be'


def restore(raw):
    witness = json.loads(FIXTURE.read_bytes())
    if witness['original_sha256'] != ORIGINAL_SHA256:
        raise AssertionError('JSON depth inverse target differs')
    text = raw.decode()
    for change in reversed(witness['changes']):
        if not change['new'] or text.count(change['new']) != 1:
            raise AssertionError('JSON depth guard differs from its exact inverse')
        text = text.replace(change['new'], change['old'])
    original = text.encode()
    if hashlib.sha256(original).hexdigest() != ORIGINAL_SHA256:
        raise AssertionError('admission changed outside its JSON depth guard')
    return original
