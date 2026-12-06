"""Fixed CURRENT pure-helper witness; historical/image datasets stay unchanged."""
import copy
import hashlib
import json
from pathlib import Path

from tests import public_entry_reply_fixture as historical
from tests.ci_grant_witness import closed_schedule

ROOT = Path(__file__).parent / 'fixtures'
PREFIX_SHA = '08152e4490c0c82302022940270e94349d6c0aa81c297045977102d236c8b83f'
FULL_SHA = 'a31c1d39924775a17619d8b50971e486f27974baf4c55c2356f4cb6b303368ea'


def _load(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('unchanged historical Reply witness required')
    return json.loads(raw)


def _derive(commands, schedule, *, full):
    """Remove only the two source-proved duplicate same-operation captures."""
    if type(full) is not bool or len(commands) != (233 if full else 98):
        raise ValueError('fixed historical Reply command count required')
    closed_schedule(commands, commands, schedule)
    starts = (91, 105) if full else (91,)
    for start in starts:
        if commands[start:start + 7] != commands[start - 7:start]:
            raise ValueError('designated capture is not its same-operation duplicate')
    removed = {index for start in starts for index in range(start, start + 7)}
    remap = {old: new for new, old in enumerate(index for index in range(len(commands))
                                               if index not in removed)}
    result = []
    omitted = []
    for segment in schedule:
        if 'capture' in segment:
            epoch = segment['capture']
            indexes = epoch['prefix'] + sum(epoch['branches'], []) + epoch['suffix']
        else:
            indexes = segment['serial']
        if removed.intersection(indexes):
            if ('capture' not in segment or indexes[0] not in starts
                    or indexes != list(range(indexes[0], indexes[0] + 7))):
                raise ValueError('only the designated complete capture may be omitted')
            omitted.append(indexes[0])
            continue
        if 'serial' in segment:
            result.append({'serial': [remap[index] for index in indexes]})
        else:
            result.append({'capture': {
                'prefix': [remap[index] for index in epoch['prefix']],
                'branches': [[remap[index] for index in branch] for branch in epoch['branches']],
                'suffix': [remap[index] for index in epoch['suffix']]}})
    if tuple(omitted) != starts:
        raise ValueError('both original-position duplicate captures required')
    current = [command for index, command in enumerate(commands) if index not in removed]
    if len(current) != (219 if full else 91):
        raise ValueError('complete CURRENT Reply witness required')
    closed_schedule(current, current, result)
    return current, result


def prefix():
    old = _load(ROOT / 'public_entry_reply/expected-gh.json', PREFIX_SHA)
    if sum(phase['captures'] for phase in old['phases']) != 14:
        raise ValueError('original fourteen-capture prefix required')
    commands = [(row['argv'], None if row['body'] is None else historical.canonical(row['body']))
                for phase in old['phases'] for _ in range(phase['captures']) for row in old['capture']]
    return _derive(commands, historical.witness_schedule(), full=False)


def full(case):
    if case not in {'success', 'lost-ack'}:
        raise ValueError('fixed original Reply case required')
    old = _load(ROOT / 'public_entry_reply_full/expected-gh-full.json', FULL_SHA)
    value = copy.deepcopy(old['cases'][case])
    if value['call_count'] != 233 or value['post_count'] != 1:
        raise ValueError('original complete one-effect Reply witness required')
    commands = [(row['argv'], None if row['body'] is None else historical.canonical(row['body']))
                for row in value['commands']]
    commands, schedule = _derive(commands, value['schedule'], full=True)
    value['commands'] = [{'argv': argv, 'body': None if body is None else json.loads(body)}
                         for argv, body in commands]
    value.update(call_count=219, schedule=schedule)
    return value
