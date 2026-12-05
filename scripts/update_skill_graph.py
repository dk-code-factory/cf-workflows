"""Regenerate parsed graph templates after changing installed YAML (test-only PyYAML)."""
import hashlib
import json
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parents[1] / 'cf_workflows/workflows/dk-pr-fix'

def generated():
    return {path.relative_to(ROOT).as_posix(): {
        'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'document': yaml.safe_load(path.read_text()),
    } for path in sorted([*(ROOT / 'workflows').glob('*.yml'), ROOT / 'skill-specialization.yaml',
                                     ROOT / 'native-control-specialization.yaml'])}

if __name__ == '__main__':
    path = ROOT / 'skill-graph.json'
    data = json.dumps(generated(), ensure_ascii=False, separators=(',', ':')) + '\n'
    if '--check' in sys.argv:
        if path.read_text() != data:
            raise SystemExit('skill-graph.json is stale; run scripts/update_skill_graph.py')
    else:
        path.write_text(data)
