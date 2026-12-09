"""Verify the closed issue family factor before historical whole-source proofs."""
import hashlib
import json
from pathlib import Path


def original(case, name, raw):
    from tests.runtime_json_scalar_inverse import FILES, restore
    # Compose this exact later source factor before the unchanged older pins.
    # Other historical closures remain the responsibility of their own factor.
    if name == FILES[0] or (name == FILES[1] and hashlib.sha256(raw).hexdigest() ==
                           'ae542d4de672eb8a66cf5e43ac8e6d793a47e5b73b41f3abdb35c89921b077b8'):
        raw = restore(name, raw)
    body = (Path(__file__).parent / 'fixtures/repository_issue_original_inverse.json').read_bytes()
    case.assertEqual(hashlib.sha256(body).hexdigest(),
                     '110e47c9728ae6aafedde5ad27a5c2c5b3af65c92e951f10451882f4afd27ad9')
    witness = json.loads(body)
    case.assertEqual((witness['version'], witness['kind']),
                     (1, 'repository-issue-original-source-v1'))
    row = witness['files'].get(name)
    if row is None:
        return raw
    if hashlib.sha256(raw).hexdigest() == row['before_sha256']:
        return raw
    if hashlib.sha256(raw).hexdigest() != row['after_sha256']:
        from shared_source_inverse_composition import FILES, restore
        if name in FILES:
            raw = restore('repository', name, raw)
    case.assertEqual(hashlib.sha256(raw).hexdigest(), row['after_sha256'], name)
    for change in row['changes']:
        newer, older = change['new'].encode(), change['old'].encode()
        case.assertEqual(raw.count(newer), 1, name)
        raw = raw.replace(newer, older, 1)
    case.assertEqual(hashlib.sha256(raw).hexdigest(), row['before_sha256'], name)
    return raw
