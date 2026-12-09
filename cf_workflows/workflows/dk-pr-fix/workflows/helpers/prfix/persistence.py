"""Shared JSON codec and SQLite primitives for host and installed operations."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass, is_dataclass
import hashlib
import json
import math
from pathlib import Path
import sqlite3


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('duplicate JSON key: ' + key)
        result[key] = value
    return result


def _constant(value):
    raise ValueError('nonfinite JSON number: ' + value)


def _float(value):
    result = float(value)
    if not math.isfinite(result):
        _constant(value)
    return result


def _entity(value):
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError('not a JSON entity: ' + type(value).__name__)


def loads(raw, *, limit=None, **options):
    if limit is not None and len(raw.encode('utf-8') if isinstance(raw, str) else raw) > limit:
        raise ValueError('JSON exceeds byte bound')
    try:
        return json.loads(raw, object_pairs_hook=options.pop('object_pairs_hook', _pairs),
                          parse_constant=options.pop('parse_constant', _constant),
                          parse_float=options.pop('parse_float', _float), **options)
    except RecursionError:
        raise ValueError('JSON nesting exceeds depth limit') from None


def dumps(value, **options):
    options.pop('allow_nan', None)
    return json.dumps(value, allow_nan=False, default=options.pop('default', _entity), **options)


def canonical(value):
    return dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def connect(database, *args, **options):
    """Open a connection; callers retain path checks and explicit transaction policy."""
    return sqlite3.connect(database, *args, **options)


@dataclass(frozen=True)
class Database:
    """Connection settings of an application store, separate from its wire records."""
    path: Path
    timeout: float = 30
    read_only: bool = False

    def open(self):
        path = self.path.resolve().as_uri() + ('?mode=ro' if self.read_only else '?mode=rwc')
        database = connect(path, uri=True, isolation_level=None, timeout=self.timeout)
        database.row_factory = sqlite3.Row
        return database


@contextmanager
def transaction(database):
    """Own one immediate transaction and roll it back on every exceptional exit."""
    database.execute('BEGIN IMMEDIATE')
    try:
        yield database
        database.execute('COMMIT')
    except BaseException as error:
        try:
            if getattr(database, 'in_transaction', True):
                database.execute('ROLLBACK')
        except BaseException as cleanup:
            error.add_note('SQLite rollback also failed: ' + str(cleanup))
        raise
