"""Fixed captured child; no caller/env switch selects another implementation."""
from pathlib import Path
import sys

# -I deliberately excludes ambient/script import paths. Only this retained
# sibling source becomes importable; no workspace module is consulted.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import action
from prfix import capture, core, ordinary_process


def main():
    if len(sys.argv) != 3:
        raise ValueError('fixed ordinary worker requires operation and original end')
    operation, raw_end = sys.argv[1:]
    envelope = core.bounded_json(sys.stdin.buffer.read(core.MAX_JSON + 1))
    end = ordinary_process.worker_end(operation, envelope, raw_end)
    with capture._read_deadline(end):
        result = action._handle(operation, envelope)
        output = core.canonical(result)
        if len(output) > core.MAX_JSON:
            raise ValueError('helper response exceeds 1 MiB')
        sys.stdout.buffer.write(output + b'\n')
        sys.stdout.buffer.flush()


if __name__ == '__main__':
    main()
