"""Closed historical Issue fixture inputs; never current runtime authority."""
from contextlib import contextmanager
from functools import wraps
import hashlib
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from cf_workflows import dk_pr_fix, package
from tests.issue_public_reader_source import historical_source


def authored_two_step(test):
    """Run an old two-step assertion on the authenticated original package."""
    @wraps(test)
    def run(*args, **kwargs):
        with historical_source() as original:
            # Historical recipes append their one derived root to exactly the
            # original two-root declaration, not the shipped public third root.
            receipt = original / 'workflows/helpers/prfix/issue_finalization_commit.py'
            raw = receipt.read_bytes()
            if hashlib.sha256(raw).hexdigest() != '245d35dbca87ea8d1431016211ccabb6a2af391a398e371b3bb8e43b61a689cc':
                raise ValueError('whole current finalizer receipt source differs')
            addition = b", 'ecaa12f01ef89006e824ad9b4ad3a56c45a2f229d740797fd7b00412ed761d86'"
            if raw.count(addition) != 1:
                raise ValueError('exact public receipt root addition differs')
            raw = raw.replace(addition, b'')
            if hashlib.sha256(raw).hexdigest() != '819b6e8c79d50dcaf5f81eba42ee763ab0ad8465bdd8b4825bdc257e807130b5':
                raise ValueError('whole historical finalizer receipt source differs')
            receipt.write_bytes(raw)
            dk_pr_fix.write_closure(original)
            package.check(original)
            with patch.object(package, 'ROOT', original), patch.object(dk_pr_fix, 'INSTALL', original):
                return test(*args, **kwargs)
    return run


@contextmanager
def unregistered_disposal():
    """Restore only the exact old helper branch, proving the entire old file."""
    from prfix import issue_alternatives as issue
    raw = Path(issue.__file__).read_bytes()
    if hashlib.sha256(raw).hexdigest() != '5641d842da3161e28dabf5b89bc2d61959de84b3383593ec4f5fb82f34e60ee7':
        raise ValueError('whole current Issue routing source differs')
    addition = (b"    if operation == 'issue_alternatives_dispose_finalized':\n"
                b'        from .issue_disposition import handle as dispose\n'
                b'        return dispose(root, plan, inputs, envelope)\n')
    if raw.count(addition) != 1:
        raise ValueError('exact typed disposal routing addition differs')
    original = raw.replace(addition, b'')
    if hashlib.sha256(original).hexdigest() != 'f2538cef56cce4f7e8307724ed4d2cbb8b4ae934038ce4e85b08ded9f1fc5a35':
        raise ValueError('whole historical Issue routing source differs')
    namespace = dict(issue.__dict__)
    exec(compile(original, '<authenticated-historical-Issue-routing>', 'exec'), namespace)
    with patch.object(issue, 'handle', namespace['handle']):
        yield


def reply_helper_manifest():
    """Return the fixed original manifest DATA, never a current helper claim."""
    path = Path(__file__).parent / 'fixtures/issue_alternatives/historical_reply_helper_manifest.json'
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != '732c0f8aee1e3fe41fc2ef4be2429a0e8028fdd2eb456878e73ac9ddd07fcc1e':
        raise ValueError('historical Reply helper manifest differs')
    value = json.loads(raw)
    if (value['version'], value['kind'], value['source_commit'], len(value['files'])) != (
            1, 'historical-reply-canonical-helper-manifest-v1',
            'f327e8fdb6c91e37f00fa2c43703ab6665d0680a', 82):
        raise ValueError('historical Reply helper manifest scope differs')
    return value


@contextmanager
def reply_helpers():
    """Stage the exact old 82-file helper bundle by closed literal inverses."""
    witness = reply_helper_manifest()
    with tempfile.TemporaryDirectory(prefix='cf-original-reply-helpers-') as temporary:
        target = Path(temporary) / 'helpers'
        target.mkdir()
        for name, expected in witness['files'].items():
            relative = Path(name)
            if relative.is_absolute() or any(p in ('.', '..') for p in relative.parts):
                raise ValueError('historical Reply helper path differs')
            raw = (package.ROOT / 'workflows/helpers' / relative).read_bytes()
            if name == 'prfix/runtime_controls.py':
                from tests.runtime_json_scalar_inverse import restore
                raw = restore('cf_workflows/workflows/dk-pr-fix/workflows/helpers/' + name, raw)
            change = witness['changed_files'].get(name)
            if change is not None:
                if hashlib.sha256(raw).hexdigest() != change['current_sha256']:
                    raise ValueError('whole current Reply helper source differs')
                lines = raw.decode().splitlines(keepends=True)
                for cut in reversed(change['changes']):
                    if ''.join(lines[cut['start']:cut['stop']]) != cut['current']:
                        raise ValueError('historical Reply helper seam differs')
                    lines[cut['start']:cut['stop']] = cut['original'].splitlines(keepends=True)
                raw = ''.join(lines).encode()
            if hashlib.sha256(raw).hexdigest() != expected:
                raise ValueError('whole historical Reply helper source differs')
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        yield target
