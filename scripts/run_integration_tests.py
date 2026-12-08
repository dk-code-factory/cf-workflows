#!/usr/bin/env python3
"""Run tests/integration against an explicitly supplied agent-workflow engine."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import test_suite


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', type=Path, help='agent-workflow executable')
    parser.add_argument('--source', type=Path, help='pinned agent-workflow source checkout')
    parser.add_argument('--test', action='append', help='optional unittest selector within integration')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('-v', '--verbose', action='store_true')
    args = parser.parse_args(argv)
    if not args.list:
        if args.engine is None or args.source is None:
            parser.error('integration requires --engine and --source')
        engine = args.engine.resolve(strict=True)
        subprocess.run([str(engine), 'version'], check=True, capture_output=True, timeout=10)
        source = args.source.resolve(strict=True)
        os.environ['CF_AGENT_WORKFLOW'] = str(source)
        for key in ('CF_PLAN_ENGINE', 'CF_ASSESS_ENGINE', 'CF_CONFIG_ENGINE',
                    'CF_REVIEW_SKILL_ENGINE', 'CF_SKILL_ENGINE'):
            os.environ[key] = str(engine)
    suite = test_suite.discover(test_suite.ROOT / 'tests/integration')
    try:
        suite = test_suite.select(suite, args.test)
    except ValueError as error:
        parser.error(str(error))
    if args.list:
        print('\n'.join(test.id() for test in test_suite.flatten(suite)))
        return 0
    return test_suite.execute(suite, report=args.report, verbosity=2 if args.verbose else 1)


if __name__ == '__main__':
    sys.exit(main())
