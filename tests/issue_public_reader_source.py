"""Exact historical four-output root for original public-analysis fixtures."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import yaml
from cf_workflows import dk_pr_fix, package

ROOT = 'workflows/issue-alternatives-repository.yml'
CURRENT = 'ecaa12f01ef89006e824ad9b4ad3a56c45a2f229d740797fd7b00412ed761d86'
ORIGINAL = 'f84074c7860c5c66d92a8d8f790e6b17da3241bb70eee4bd135693c19e7d6876'


@contextmanager
def historical_source():
    """Remove only the exact typed disposal addition, then prove the old root."""
    raw = (package.ROOT / ROOT).read_bytes()
    if hashlib.sha256(raw).hexdigest() != CURRENT:
        raise ValueError('exact authored public disposal root differs')
    cut = b'    - id: dispose\n'
    if raw.count(cut) != 1:
        raise ValueError('exact authored disposal step differs')
    raw = raw[:raw.index(cut)]
    changes = (
        (b'# alternatives Walk. Owner-bound assessment cleanup follows native handle closure.\n',
         b'# alternatives Walk. Assessment disposal is held pending native handle closure.\n'),
        (b'      assessment_disposition:\n        value: ${{ jobs.finalize_assessments.outputs.assessment_disposition }}\n', b''),
        (b'    # Finalize handles and retain their original receipt before assessment cleanup.\n',
         b'    # COMPONENT HOLD: source preparation only. Enable only after the genuine\n    # original-scope close/join and issue consumer tuple are qualified together.\n'),
        (b'    outputs:\n      assessment_disposition: ${{ steps.dispose.outputs }}\n', b''))
    for new, old in changes:
        if raw.count(new) != 1:
            raise ValueError('exact authored disposal output differs')
        raw = raw.replace(new, old)
    if hashlib.sha256(raw).hexdigest() != ORIGINAL:
        raise ValueError('exact original four-output root differs')
    with tempfile.TemporaryDirectory(prefix='cf-public-four-output-') as temporary:
        source = Path(temporary) / 'historical'
        shutil.copytree(package.ROOT, source)
        (source / ROOT).write_bytes(raw)
        graph = source / 'skill-graph.json'
        value = json.loads(graph.read_bytes())
        if value[ROOT]['sha256'] != CURRENT:
            raise ValueError('exact authored public graph differs')
        value[ROOT] = {'sha256': ORIGINAL, 'document': yaml.safe_load(raw)}
        graph.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')
        dk_pr_fix.write_closure(source)
        package.check(source)
        yield source
