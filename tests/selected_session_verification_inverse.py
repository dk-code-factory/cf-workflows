"""Restore the exact pre-factor state source for historical source witnesses."""
import hashlib
import json
from pathlib import Path

FIXTURE = Path(__file__).parent / 'fixtures/selected_session_verification/inverse.json'


def restore(raw):
    witness = json.loads(FIXTURE.read_bytes())
    text = raw.decode()
    for change in reversed(witness['changes']):
        if text.count(change['new']) != 1:
            raise AssertionError('selected session factor differs from its exact inverse')
        text = text.replace(change['new'], change['old'])
    original = text.encode()
    if hashlib.sha256(original).hexdigest() != witness['original_sha256']:
        raise AssertionError('selected state changed outside its session factor')
    return original
