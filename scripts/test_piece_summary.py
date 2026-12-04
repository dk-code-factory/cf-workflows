"""Publish test identities and outcomes without runner diagnostics or output."""
import argparse
import hashlib
import json
from pathlib import Path


FORMAT = 'cf-test-piece-outcomes-v1'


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
        item['tests'] = [{key: test[key] for key in ('id', 'outcome', 'duration_seconds')}
                         for test in piece['tests']]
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
