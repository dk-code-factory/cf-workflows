"""Finite package-owned helper sources shared with the captured host loader."""
from pathlib import Path
import hashlib
import sys
import types

NAMES = ('alignment', 'alternatives', 'issue_original', 'issue_restore', 'persistence')


def load(name):
    """Load a dependency-free shared module from the same captured source closure."""
    if name != 'persistence':
        raise ValueError('unsupported shared module')
    path = Path(__file__).resolve()
    root = path.parents[2] if path.parent.parent.name == 'host' else path.parent / 'workflows/dk-pr-fix'
    source = read(name, root)
    key = '_cf_workflows_' + name + '_' + hashlib.sha256(source).hexdigest()
    if key not in sys.modules:
        module = types.ModuleType(key)
        module.__file__ = 'captured:shared/' + name + '.py'
        sys.modules[key] = module
        try:
            exec(compile(source, module.__file__, 'exec'), module.__dict__)
        except BaseException:
            del sys.modules[key]
            raise
    return sys.modules[key]


def read(name, root):
    if name not in NAMES:
        raise ValueError('unsupported package helper source')
    if __file__.startswith('captured:'):
        # Generated only by runtime_package.stage from these exact owned files.
        # An ordinary captured Python import verifies the host manifest bytes.
        from ._retained_helper_sources import SOURCES
        if set(SOURCES) != set(NAMES) or type(SOURCES[name]) is not bytes:
            raise ValueError('captured helper source closure differs')
        return SOURCES[name]
    return (Path(root) / ('workflows/helpers/prfix/' + name + '.py')).read_bytes()
