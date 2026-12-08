"""Restore only the exact revised assessment pure factors for historical witnesses."""
import hashlib
import json
from pathlib import Path

FIXTURE = Path(__file__).parent / 'fixtures/selected_revised_rules/inverse.json'


def restore(raw, module='selected_semantic_revised'):
    fixtures = {'selected_semantic_revised': FIXTURE,
                'selected_semantic_ledger': FIXTURE.with_name('ledger-inverse.json')}
    witness = json.loads(fixtures[module].read_bytes())
    text = raw.decode()
    for change in reversed(witness['changes']):
        if text.count(change['new']) != 1:
            raise AssertionError('revised assessment factor differs from its exact inverse')
        text = text.replace(change['new'], change['old'])
    original = text.encode()
    if hashlib.sha256(original).hexdigest() != witness['original_sha256']:
        raise AssertionError('revised assessment changed outside its pure factors')
    return original
