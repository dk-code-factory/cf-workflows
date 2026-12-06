"""Finite package-owned helper sources shared with the captured host loader."""
from pathlib import Path

NAMES = ('alignment', 'alternatives', 'issue_original', 'issue_restore')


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
