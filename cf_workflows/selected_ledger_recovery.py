"""Retain original U0 planning data; never validate execution or repair it."""
import os
from pathlib import Path
import re
import stat

from . import acceptance, admission, dk_pr_fix, semantic, validator_binding
from . import installed_selected_state as state
from . import selected_semantic_ledger as original

CONTAINER = 'selected-ledger-plans'
PLAN = 'installed_selected_ledger_plan'
RESERVATION = 'installed_selected_ledger_reservation'
FIELDS = ('version','kind','scope','raw_request','proposal_key','proposal','prepared_digest',
          'ledger','correlation','application_request','split','assignment','key')


def _require(value, message):
    admission.require(value, 'selected.ledger.recovery', message)


def _directory(path):
    dk_pr_fix._state_directory_chain(path)
    info = path.lstat()
    _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and
        stat.S_IMODE(info.st_mode) == 0o700, 'original planning directory must be private and owned')


def check_file(path, kind):
    """A closed file decoder, not native or application evidence."""
    from .installed_recovery import scope, request_key
    path = Path(path)
    root = path.parent.parent
    _require(path.parent.name == CONTAINER and bool(re.fullmatch('[0-9a-f]{64}',root.name)),
        'original planning file namespace differs')
    _directory(root); _directory(path.parent)
    value = state.read(root,CONTAINER+'/'+path.name)
    if kind == RESERVATION:
        _require(path.suffix == '.reserved' and bool(admission.SHA256.fullmatch(path.stem)),
            'original planning reservation name differs')
        admission.fields(value,'original planning reservation',('key',));state.digest(value['key'])
        return value
    _require(kind == PLAN and path.suffix == '.json', 'unsupported original planning file kind')
    admission.fields(value,'original planning',FIELDS)
    stored = scope(value['scope'])
    _require(type(value['version']) is int and value['version'] == 2 and
        value['kind'] == 'selected-original-assessment-split-v2' and stored['skill'] == 'dk-pr-fix' and
        request_key(stored) == root.name, 'original planning version or request scope differs')
    for name in ('key','proposal_key','prepared_digest'):state.digest(value[name])
    admission.fields(value['proposal'],'original planning proposal',('configuration','invocation'))
    _require(type(value['raw_request']) is dict and type(value['raw_request'].get('inputs')) is dict,
        'original planning raw request differs')
    raw = value['raw_request']['inputs']
    _require(all(name in raw for name in ('request','configuration','invocation','deployment')) and
        value['proposal'] == {name:raw[name] for name in ('configuration','invocation')} and
        state.proposal_key(stored,raw,value['proposal'],None) == value['proposal_key'] and
        admission.digest({k:v for k,v in value.items() if k!='key'}) == value['key'] and
        path.stem == admission.digest({'scope':stored,'proposal_key':value['proposal_key'],
            'raw_request':value['raw_request']}), 'original planning digest or source request differs')
    ledger = value['ledger']
    _require(type(ledger) is str and ledger.startswith('/') and str(Path(ledger)) == ledger and
        '\\' not in ledger and '\0' not in ledger and '..' not in Path(ledger).parts,
        'original planning ledger path differs')
    admission.text(value['application_request'],'original planning application request')
    _require(type(value['correlation']) is str and bool(re.fullmatch('cfg-validation-[0-9a-f]{40}',value['correlation'])),
        'original planning correlation differs')
    split = value['split']
    admission.fields(split,'original planning split',('units','subjects','reused','invalidated'))
    _require(type(split['units']) is list and bool(split['units']) and split['subjects'] == split['units'] and
        split['reused'] == [] and type(split['invalidated']) is dict, 'original planning fresh split differs')
    for unit in split['units']:
        admission.fields(unit,'original planning unit',('key','kind','identity','paths','components'))
        state.digest(unit['key']);admission.text(unit['kind'],'original planning unit kind')
        admission.text(unit['identity'],'original planning unit identity')
        _require(type(unit['paths']) is list and all(type(p) is str for p in unit['paths']) and
            type(unit['components']) is dict, 'original planning unit shape differs')
        for sha in unit['components'].values():state.digest(sha)
    _require(set(split['invalidated']) == {unit['identity'] for unit in split['units']} and
        all(type(reasons) is list and bool(reasons) and all(type(reason) is str and
            0 < len(reason) <= 256 for reason in reasons) for reasons in split['invalidated'].values()) and
        type(value['assignment']) is dict, 'original planning invalidated or assignment shape differs')
    return value


def _marker(inputs):
    admission.fields(inputs,'retained original inputs',('prompt','input'))
    admission.fields(inputs['input'],'retained original input',('assignment','files','original_assessment'))
    value = inputs['input']['original_assessment']
    admission.fields(value,'retained original marker',('version','kind','planning_key'))
    _require(type(value['version']) is int and value['version'] == 2 and
        value['kind'] == 'selected-original-assessment-input-v2', 'retained original marker version differs')
    state.digest(value['planning_key'])
    return value['planning_key']


def audit(root, scope, receipts, *, archive=False):
    """Check retained data associations only; partial publication stays unproven."""
    root = Path(root); container = root/CONTAINER
    plans = {}; reservations = {}; statuses = {}
    if os.path.lexists(container):
        _directory(root);_directory(container)
        for path in sorted(container.iterdir()):
            if path.name.endswith('.lock') or path.name.startswith('.pending-'):
                continue  # The existing exact lock/staging catalog handles these.
            kind = PLAN if path.suffix == '.json' else RESERVATION
            value = check_file(path,kind)
            target = plans if kind == PLAN else reservations
            target[path.stem] = value
    by_key = {}
    for stem in sorted(set(plans)|set(reservations)):
        plan = plans.get(stem); reserved = reservations.get(stem)
        _require(scope is not None and scope['skill'] == 'dk-pr-fix', 'original planning lacks its owned source scope')
        if plan is None:
            statuses[stem] = 'orphan-reservation-unproven'
            key = reserved['key']
        else:
            _require(plan['scope'] == scope, 'original planning outer scope differs')
            key = plan['key']
            if reserved is not None:_require(reserved == {'key':key}, 'original planning pair differs')
            raw = plan['raw_request']['inputs'];missing = set()
            saved,prepared,target,bundle,refs = state.load(root,plan['proposal_key'],scope,raw,
                archive=archive,_missing=missing)
            state._audit_structure(root,saved,prepared,target,bundle,archive=archive,_incomplete=bool(missing))
            original_root = Path(saved['structural']['component']['intent']['derived_root']).parents[1]
            _require(saved['revision'] is None and saved['prepared_digest'] == plan['prepared_digest'] and
                saved['proposal'] == plan['proposal'] and
                all(raw[name] == saved['preparation_inputs'][name] for name in ('request','deployment')) and
                plan['ledger'] == str(original_root.parents[1]/'configuration.sqlite3'),
                'original planning saved source association differs')
            snapshot,data,request,_,_,capability = admission._preparation_data(prepared,saved['structural']['capabilities'])
            units = acceptance._units_data(data,snapshot,capability)
            task = semantic._assignment_data(snapshot,data,request,[],{'subjects':units,'reused':[]})
            _require(plan['split']['units'] == units and plan['assignment'] == task and
                plan['application_request'] == request and plan['correlation'] ==
                'cfg-validation-'+admission.digest({'claim':task['claim'],'answers':[]})[:40],
                'original planning canonical units or task differs')
            receipt = receipts.get(plan['correlation'])
            if receipt is not None:
                inputs = receipt['session']['intent']['inputs']
                _require(receipt['proposal_key'] == plan['proposal_key'] and receipt['application_request'] == request and
                    _marker(inputs) == key and inputs['input']['assignment'] == task,
                    'original planning semantic receipt association differs')
                if not missing:
                    legacy = validator_binding.validate_inputs(task,saved['preparation_inputs']['roots'],
                        _reader=lambda name,sha:state.readable(root,saved,target,refs,name,sha))
                    _require(inputs == original._typed_inputs(task,legacy,plan), 'original planning full native input differs')
            statuses[stem] = ('partial-plan-unproven' if reserved is None else
                'source-missing-unproven' if missing else 'retained-data-only')
        _require(key not in by_key, 'ambiguous original planning key')
        by_key[key] = stem
    for receipt in receipts.values():
        inputs = receipt['session']['intent']['inputs']
        if 'original_assessment' in inputs.get('input',{}):
            _require(_marker(inputs) in by_key, 'original typed input lacks its retained planning witness')
    return statuses
