"""One real authenticated plaintext hook; no subprocess/provider/network calls."""
import json
import os
from pathlib import Path
import stat
import sys
import time


def owned(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise ValueError('owned original fixture file required')
    return path


spec = json.loads(owned(Path(sys.argv[1])).read_bytes())
assert sys.argv[2] == 'probe'
request = json.load(sys.stdin)
control = request['caller_deadline']
assert control['scope']['phase'] == request['phase']
assert control['scope']['runtime_owner'] == request['runtime_owner']
assert request['phase'] in ('bindings', 'execute', 'validate_checkpoint', 'reconcile')
root = Path(spec['workspace'])
assert root == root.resolve(strict=True)
# Do not retain capability credentials; exact original deadline, identity and
# paired clocks are private causal evidence, not authenticated result authority.
event = {'phase': request['phase'], 'caller_deadline': control,
         'context': request['context'], 'runtime_owner': request['runtime_owner'],
         'monotonic_ns': time.clock_gettime_ns(time.CLOCK_MONOTONIC), 'wall_ns': time.time_ns()}
with owned(Path(spec['log'])).open('a') as output:
    output.write(json.dumps(event, sort_keys=True) + '\n')
assert control['end_ns'] > time.clock_gettime_ns(time.CLOCK_MONOTONIC)
if request['phase'] == 'bindings':
    response = {'protocol': 'action-v1', 'bindings': {'original': 'probe'}}
elif request['phase'] == 'validate_checkpoint':
    response = {'protocol': 'action-v1', 'valid': True}
elif request['phase'] == 'reconcile':
    response = {'protocol': 'action-v1', 'outcome': 'no_effect', 'proof': {'original': 'probe'}}
else:
    release = root / 'probe-release.json'
    while not release.exists():
        remaining = (control['end_ns'] - time.clock_gettime_ns(time.CLOCK_MONOTONIC)) / 1e9
        if remaining <= 0:
            raise TimeoutError('original probe work end elapsed')
        time.sleep(min(.01, remaining))
    assert json.loads(owned(release).read_bytes()) == {'release': 'original'}
    response = {'protocol': 'action-v1', 'result': {'output': {
        'complete': True, 'ready': False, 'provisional': False}, 'evidence': {'original': 'probe'}}}
response.update(phase=request['phase'], capabilities=['bindings', 'execute', 'validate_checkpoint', 'reconcile'],
                read_only_phases=['bindings', 'validate_checkpoint', 'reconcile'])
print(json.dumps(response))
