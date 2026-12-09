#!/usr/bin/env python3
"""Verify complete directory-suite coverage on each CI Python without rerunning tests."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import test_suite  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite-reports', type=Path, required=True)
    parser.add_argument('--ci-run', required=True)
    parser.add_argument('--ci-attempt', required=True)
    args = parser.parse_args(argv)
    outcomes = test_suite.verify_reports(args.suite_reports, run=args.ci_run, attempt=args.ci_attempt)
    print(json.dumps({
        'format': 'cf-unit-union-v1', 'outcome': 'passed',
        'commit': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
        'python': sys.version, 'ci_run': args.ci_run, 'ci_attempt': args.ci_attempt,
        'test_count': len(outcomes),
        'report_count': len(list(args.suite_reports.rglob('*.json')))}, indent=2))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        print(f'unit reports rejected: {error}', file=sys.stderr)
        sys.exit(1)
