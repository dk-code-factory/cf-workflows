#!/usr/bin/env python3
"""Build/reuse the pinned deterministic artifacts and run only their Address component."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import check_package_build as build_check
from scripts import container_component_artifacts as artifacts
from scripts import test_piece_catalog as catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--agent-workflow', type=Path, required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    args.cache = args.cache.resolve()
    args.cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='address-artifact-component-') as directory:
        work = Path(directory)
        cli = build_check.build_cli(args.agent_workflow, work,
                                   cache_dir=args.cache / 'cli-cache')
        bundle = artifacts.build_bundle(args.agent_workflow, build_check.TOOLCHAIN_COMMIT,
                                        cli, args.cache / 'bundle-cache')
        consumer = artifacts.stage_bundle(bundle, work / 'consumer')
        plan = catalog.select(catalog.load(), ids=['address-current-engine-artifact-binding'])
        environment = {**os.environ, 'CF_PLAN_ENGINE': str(consumer), 'CF_F03F_BUNDLE': str(bundle)}
        plan_file = work / 'plan.json'
        plan_file.write_text(json.dumps(plan))
        completed = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/run_test_pieces.py'),
            '--plan', str(plan_file), '--jobs', '1', '--run-id', 'address-engine-artifact-component',
            '--report', str(args.report.resolve()), '--engine', str(consumer)], cwd=ROOT, env=environment, timeout=30)
        return completed.returncode


if __name__ == '__main__':
    sys.exit(main())
