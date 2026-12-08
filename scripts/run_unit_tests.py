#!/usr/bin/env python3
"""Run tests/unit without an agent-workflow installation or service."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import test_suite


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shard', type=int, default=0)
    parser.add_argument('--shards', type=int, default=1)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--test', action='append', help='optional module, class or method selector')
    parser.add_argument('--failfast', action='store_true')
    parser.add_argument('-v', '--verbose', action='store_true')
    args = parser.parse_args(argv)
    # Caller opt-ins must never turn an offline test into engine execution.
    for key in list(os.environ):
        if key == 'CF_AGENT_WORKFLOW' or key.startswith('CF_') and key.endswith('_ENGINE'):
            del os.environ[key]
    with tempfile.TemporaryDirectory(prefix='cf-unit-') as directory:
        root = Path(directory)
        environment = {}
        for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR'):
            path = root / name.lower()
            path.mkdir(mode=0o700)
            environment[name] = str(path)
        git_config = root / 'gitconfig'
        git_config.write_text('[user]\n\tname = Unit Test\n\temail = unit@localhost\n'
                              '[init]\n\tdefaultBranch = main\n[commit]\n\tgpgSign = false\n')
        temporary = root / 'tmp'
        temporary.mkdir(mode=0o700)
        environment.update(GIT_CONFIG_GLOBAL=str(git_config), GIT_CONFIG_NOSYSTEM='1',
            TMPDIR=str(temporary), PYTHONDONTWRITEBYTECODE='1',
            PYTHONPYCACHEPREFIX=str(root / 'bytecode'),
            PYTHONPATH=os.pathsep.join((str(test_suite.ROOT / 'tests/unit'),
                str(test_suite.ROOT / 'tests/integration'), str(test_suite.ROOT / 'tests'), str(test_suite.ROOT))))
        inherited = {key: value for key, value in os.environ.items()
                     if not key.startswith('GIT_') and key not in ('CF_WORKFLOWS_STATE', 'CF_MAIN_ARTIFACTS')}
        with patch.dict(os.environ, {**inherited, **environment}, clear=True), \
                patch.object(tempfile, 'tempdir', str(temporary)), \
                patch.object(sys, 'pycache_prefix', str(root / 'bytecode')):
            suite = test_suite.discover(test_suite.ROOT / 'tests/unit', shard=args.shard, shards=args.shards)
            try:
                suite = test_suite.select(suite, args.test)
            except ValueError as error:
                parser.error(str(error))
            if args.list:
                print('\n'.join(test.id() for test in test_suite.flatten(suite)))
                return 0
            return test_suite.execute(suite, report=args.report,
                                      verbosity=2 if args.verbose else 1, failfast=args.failfast)


if __name__ == '__main__':
    sys.exit(main())
