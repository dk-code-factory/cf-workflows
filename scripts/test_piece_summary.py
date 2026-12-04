"""Publish test identities and outcomes without runner diagnostics or output."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re


FORMAT = 'cf-test-piece-outcomes-v1'
ROOT = Path(__file__).resolve().parents[1]


def failure_locations(test):
    """Publish owned test-file coordinates only, never diagnostic text."""
    if test.get('outcome') not in ('failed', 'error'):
        return []
    test_id = test.get('id')
    if not isinstance(test_id, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*){2,}', test_id):
        return []
    parts = test_id.removeprefix('tests.').split('.')
    if len(parts) < 3 or not parts[-3].startswith('test_') or not parts[-1].startswith('test'):
        return []
    relative = Path('tests', *parts[:-2]).with_suffix('.py')
    source = ROOT / relative
    try:
        if any(ROOT.joinpath(*relative.parts[:end]).is_symlink()
               for end in range(1, len(relative.parts) + 1)):
            return []
        lines = source.read_text().splitlines()
        tree = ast.parse('\n'.join(lines))
    except (OSError, ValueError, SyntaxError):
        return []
    if not any(isinstance(node, ast.ClassDef) and node.name == parts[-2]
               and any(isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and method.name == parts[-1] for method in node.body) for node in tree.body):
        return []
    frames = test.get('failure_frames', [])
    if not isinstance(frames, list):
        return []
    locations = []
    for frame in frames:
        if (isinstance(frame, dict) and set(frame) == {'path', 'line'}
                and frame['path'] == relative.as_posix() and type(frame['line']) is int
                and 0 < frame['line'] <= len(lines) and frame not in locations):
            locations.append({'path': relative.as_posix(), 'line': frame['line']})
    return locations


def summarize(report):
    """Keep stable test fields; arbitrary diagnostic strings stay private."""
    configuration = json.dumps(report['configuration'], sort_keys=True).encode()
    public = {key: report[key] for key in
              ('run_id', 'context_unchanged', 'source_unchanged', 'duration_seconds', 'outcome')}
    public.update(format=FORMAT,
                  source={key: report['source'][key] for key in ('commit', 'fingerprint')},
                  python={key: report['python'][key] for key in ('executable', 'version')},
                  configuration_sha256=hashlib.sha256(configuration).hexdigest(), pieces=[])
    for piece in report['pieces']:
        item = {key: piece[key] for key in
                ('id', 'tier', 'selectors', 'outcome', 'exit_code', 'duration_seconds')}
        item['error_count'] = len(piece['errors'])
        item['tests'] = []
        for test in piece['tests']:
            outcome = {key: test[key] for key in ('id', 'outcome', 'duration_seconds')}
            locations = failure_locations(test)
            if locations:
                outcome['failure_locations'] = locations
            item['tests'].append(outcome)
        public['pieces'].append(item)
    return public


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        public = summarize(json.loads(args.report.read_text()))
    except FileNotFoundError:
        public = {'format': FORMAT, 'outcome': 'missing', 'pieces': []}
    except (OSError, ValueError, TypeError, KeyError):
        public = {'format': FORMAT, 'outcome': 'invalid', 'pieces': []}
    args.output.write_text(json.dumps(public, indent=2) + '\n')
    return int(public['outcome'] in ('missing', 'invalid'))


if __name__ == '__main__':
    raise SystemExit(main())
