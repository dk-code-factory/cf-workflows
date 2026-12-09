"""Authenticate the exact schema-observation change before frozen core inverses."""
import hashlib

BASE_SHA256 = '9863bd329558ce45874ccfafbb2dedaef5c9988acbe7c50b31ce9715ce9333a4'
CURRENT_SHA256 = '5d65b03d8abb6ba96967113ff609fb82195c8c50bb851f02943718d416028697'
OLD = b'def _schema_version(db):\n    version = db.execute("PRAGMA user_version").fetchone()[0]\n    if version > SCHEMA_VERSION:\n        raise ValueError("ledger schema is newer than this helper")\n    if version not in (0, SCHEMA_VERSION):\n        raise ValueError("unsupported ledger schema; initialize state with the current workflow")\n    if version == 0 and db.execute("SELECT count(*) FROM sqlite_master WHERE type=\'table\'").fetchone()[0]:\n        raise ValueError(\'unversioned existing ledger is unsupported\')\n    return version\n'
NEW = b'def _schema_version(db):\n    # The TEMP namespace selects SQLite\'s pragma module rather than a table\n    # in the ledger. A single statement keeps both values in one read snapshot.\n    row = db.execute("SELECT user_version, "\n        "(SELECT count(*) FROM main.sqlite_master WHERE type=\'table\') "\n        "FROM temp.pragma_user_version() WHERE NOT EXISTS "\n        "(SELECT 1 FROM temp.sqlite_master WHERE name=\'pragma_user_version\' COLLATE NOCASE)").fetchone()\n    if row is None:\n        raise ValueError("ledger schema metadata source is shadowed")\n    version, tables = row\n    if version > SCHEMA_VERSION:\n        raise ValueError("ledger schema is newer than this helper")\n    if version not in (0, SCHEMA_VERSION):\n        raise ValueError("unsupported ledger schema; initialize state with the current workflow")\n    if version == 0 and tables:\n        raise ValueError(\'unversioned existing ledger is unsupported\')\n    return version\n'


def restore(raw):
    if type(raw) is not bytes:
        raise AssertionError('schema observation source must be bytes')
    digest = hashlib.sha256(raw).hexdigest()
    if digest == BASE_SHA256:
        return raw
    if digest != CURRENT_SHA256 or raw.count(NEW) != 1:
        raise AssertionError('whole schema observation source changed')
    original = raw.replace(NEW, OLD, 1)
    if hashlib.sha256(original).hexdigest() != BASE_SHA256:
        raise AssertionError('schema observation inverse target changed')
    return original
