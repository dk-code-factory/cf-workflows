"""Fixed I3 source fit; historical recipes never run on the activated root.

These owned test copies carry no engine authority or runtime qualification.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch

import yaml
from cf_workflows import dk_pr_fix, package

ROOT = 'workflows/issue-alternatives-repository.yml'
ACTIVE = 'f84074c7860c5c66d92a8d8f790e6b17da3241bb70eee4bd135693c19e7d6876'
HELD = 'a149223f9a8a4cb2d04d30cfe89c81e9bda1e737148bf66eb743d91ba4114456'


def _active_bytes():
    raw = (package.ROOT / ROOT).read_bytes()
    if hashlib.sha256(raw).hexdigest() != ACTIVE:
        raise ValueError('exact authored I3 finalizer root differs')
    return raw


def activated_source(destination):
    """Consume the real activated root directly; no source activation recipe."""
    raw = _active_bytes()
    shutil.copytree(package.ROOT, destination)
    if (Path(destination) / ROOT).read_bytes() != raw:
        raise ValueError('original I3 source copy differs')
    package.check(destination)
    return {'kind': 'issue-authored-two-step-finalizer-source-v1',
            'workflow': ROOT, 'sha256': ACTIVE, 'source_change': 'none',
            'disposal': 'held-unregistered', 'runtime': 'unqualified'}


@contextmanager
def held_original():
    """Exact old root in an owned copy, solely for unchanged historical recipes."""
    raw = _active_bytes()
    marker = b'    if: ${{ true }}\n'
    if raw.count(marker) != 1:
        raise ValueError('exact authored I3 finalizer gate differs')
    held = raw.replace(marker, b'    if: ${{ false }}\n')
    if hashlib.sha256(held).hexdigest() != HELD:
        raise ValueError('exact historical held finalizer root differs')
    with tempfile.TemporaryDirectory(prefix='cf-issue-held-original-') as temporary:
        source = Path(temporary) / 'source'
        shutil.copytree(package.ROOT, source)
        (source / ROOT).write_bytes(held)
        graph = source / 'skill-graph.json'
        value = json.loads(graph.read_bytes())
        if value[ROOT]['sha256'] != ACTIVE:
            raise ValueError('exact authored I3 graph differs')
        value[ROOT] = {'sha256': HELD, 'document': yaml.safe_load(held)}
        graph.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')
        dk_pr_fix.write_closure(source)
        package.check(source)
        with patch.object(package, 'ROOT', source):
            yield source
