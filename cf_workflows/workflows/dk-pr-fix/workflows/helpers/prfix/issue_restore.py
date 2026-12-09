"""Closed suite-restore authority chain for original issue assessment directories.

Only the verified, empty-target suite restore writer issues these operations.
Helpers consume them under the authenticated original owner; this decoder cannot
create authority or change the historical scratch marker.
"""
try:
    from . import persistence
except ImportError:  # Source captured by the host loader.
    persistence = globals()['_PERSISTENCE']
import hashlib
import json
import re

KIND = 'issue_assessment_restore'
PROOF = 'issue-assessment-restore-v1'
FORMAT = 'cf-workflows-state-backup-v3'
ABSENCE_KIND = 'issue_assessment_absence_restore'
ABSENCE_PROOF = 'issue-assessment-absence-restore-v1'
UNKNOWN_ABSENCE_PROOF = 'issue-assessment-absence-restore-v2'


def require(value, message):
    if not value:
        raise ValueError('issue restore: ' + message)


digest = persistence.digest


def fields(value, names):
    require(type(value) is dict and set(value) == set(names), 'closed fields differ')


def sha(value):
    require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value), 'invalid digest')


def physical(value):
    require(type(value) is list and len(value) == 4 and all(type(v) is int and v >= 0 for v in value)
            and value[-1] == 0o700, 'unsafe physical directory identity')


def operation(key, proof):
    return digest([KIND, key, digest(proof)])


def chain(rows, *, owner, marker, marker_reference, namespace, read):
    """Validate every retained restore event and return the single complete tip."""
    key = digest(owner)
    fields(marker, ('version', 'kind', 'owner', 'key', 'path', 'parent', 'directory'))
    physical(marker['parent']); physical(marker['directory'])
    require(marker['key'] == key and marker['path'] == 'issue-assessments/' + key, 'original marker differs')
    by_reference, previous = {}, set()
    require(len(rows) <= 128, 'restore history exceeds its bounded reader')
    for row in rows:
        fields(row, ('id', 'kind', 'input', 'state', 'result'))
        proof = read(row['result'])
        fields(proof, ('version', 'kind', 'key', 'owner', 'marker', 'namespace', 'backup',
                       'previous', 'parent', 'directory', 'run_sha256', 'assessment_sha256'))
        require(type(proof['version']) is int and proof['version'] == 1 and proof['kind'] == PROOF
            and proof['key'] == key and proof['owner'] == marker['owner'] and proof['marker'] == marker_reference
            and proof['namespace'] == str(namespace) and row['id'] == operation(key, proof)
            and row['kind'] == KIND and row['input'] == digest(proof) and row['state'] == 'complete',
            'restored ownership operation association differs')
        physical(proof['parent']); physical(proof['directory'])
        sha(proof['run_sha256']); sha(proof['assessment_sha256'])
        manifest = read(proof['backup'])
        fields(manifest, ('format', 'suite', 'installation', 'engine', 'configuration', 'stores', 'files', 'directories'))
        require(manifest['format'] == FORMAT and manifest['suite'] == 'cf-workflows'
            and isinstance(manifest['stores'], dict) and isinstance(manifest['files'], dict)
            and isinstance(manifest['directories'], dict), 'backup authority differs')
        prefix = 'mounted/' + owner['provenance']['workspace_digest'] + '/'
        run = 'runs/' + hashlib.sha256(owner['logical_run'].encode()).hexdigest() + '.sqlite'
        assessment = marker['path'] + '/issue.alignment.sqlite'
        require(manifest['stores'].get(prefix + run) == {'store': 'run', 'schema_version': 3,
                'sha256': proof['run_sha256']} and
            manifest['stores'].get(prefix + assessment) == {'store': 'issue_assessment', 'schema_version': 1,
                'sha256': proof['assessment_sha256']} and
            all(manifest['files'].get(prefix + reference) == {'file': 'artifact',
                'sha256': reference.removeprefix('artifacts/').removesuffix('.json')}
                for reference in (marker_reference, marker['owner'])) and
            all(manifest['directories'].get(prefix + path) == 0o700 for path in ('issue-assessments', marker['path'])),
            'verified backup does not contain this original owner and both stores')
        require(row['result'] not in by_reference, 'duplicate restore reference')
        by_reference[row['result']] = proof
        if proof['previous'] is not None:
            require(type(proof['previous']) is str, 'invalid previous restore reference')
            require(manifest['files'].get(prefix + proof['previous']) == {'file': 'artifact',
                'sha256': proof['previous'].removeprefix('artifacts/').removesuffix('.json')},
                'verified backup does not retain the previous restore authority')
            previous.add(proof['previous'])
    if not by_reference:
        return None
    require(previous <= set(by_reference), 'restore predecessor missing')
    tips = set(by_reference) - previous
    require(len(tips) == 1, 'restored ownership history forks or cycles')
    tip = next(iter(tips)); visited = set(); current = tip
    while current is not None:
        require(current not in visited and current in by_reference, 'restore predecessor cycle')
        visited.add(current); current = by_reference[current]['previous']
    require(visited == set(by_reference), 'disconnected restore history')
    return tip, by_reference[tip]


def current(rows, *, owner, marker, marker_reference, namespace, parent, directory, read):
    tip = chain(rows, owner=owner, marker=marker, marker_reference=marker_reference, namespace=namespace, read=read)
    require(tip is not None and tip[1]['parent'] == list(parent) and tip[1]['directory'] == list(directory),
            'current physical directories lack verified suite restore authority')
    return tip


def disposition(rows, *, owner, marker, marker_reference, plan, read):
    """Retained disposition association only, never native or removal authority."""
    key=digest(owner);owner_ref=marker['owner'];original_read=read;evidence_refs=set()
    def read(reference):
        require(type(reference) is str and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json',reference),
                'invalid retained disposition reference')
        evidence_refs.add(reference);require(len(evidence_refs)<=8192,'disposition evidence is unbounded')
        return original_read(reference)
    require(len(rows)<=8192,'canonical disposition journal is unbounded')
    by_id={row['id']:row for row in rows}
    require(len(by_id)==len(rows), 'duplicate canonical operation')
    def retained(row):
        require(row['state']=='complete', 'ordinary receipt is not committed')
        value=read(row['result']);fields(value,('operation','input','request','result'))
        request=read(value['request']);fields(request,('plan','owner','inputs'))
        result=value['result'];fields(result,('output','evidence'))
        require(value['operation']==row['id'] and value['input']==row['input'] and
            result['evidence']=={'operation':row['id'],'input':row['input']} and
            request['plan']==plan['fingerprint'] and request['owner']==owner_ref and
            row['input']==digest([request['plan'],owner_ref,request['inputs']]), 'ordinary receipt differs')
        return request,result['output']
    fence=by_id.get(digest(['issue_assessment_disposition',key]))
    require(fence is not None and fence['kind']=='issue_assessment_disposition' and
        fence['input']==key and fence['state'] in ('uncertain','complete'), 'original disposition missing')
    tombstone=None;reference=fence['result']
    if fence['state']=='complete':
        tombstone=read(reference)
        fields(tombstone,('version','kind','intent','owner','key','terminal','absent'))
        require(type(tombstone['version']) is int and tombstone['version']==1 and
            tombstone['kind']=='issue-assessment-disposed-v1' and tombstone['owner']==owner_ref and
            tombstone['key']==key and tombstone['absent'] is True, 'committed tombstone differs')
        reference=tombstone['intent']
    intent=read(reference)
    fields(intent,('version','kind','owner','key','operation','input','inputs','receipt','status','terminal',
        'marker_reference','marker','physical_marker','restore_tip','files'))
    inputs=intent['inputs'];fields(inputs,('plan','task','terminal'))
    require(type(intent['version']) is int and intent['version']==1 and
        intent['kind']=='issue-assessment-finalized-disposition-v1' and intent['owner']==owner_ref and
        intent['key']==key and intent['marker_reference']==marker_reference and intent['marker']==marker and
        inputs['terminal']==intent['terminal'] and read(inputs['plan'])==plan and
        inputs['task'] in [task['id'] for task in plan['tasks']] and
        intent['input']==digest([plan['fingerprint'],owner_ref,inputs]) and
        intent['operation']==digest(['issue_alternatives_dispose_finalized',owner_ref,intent['receipt']]),
        'original disposition intent differs')
    physical(intent['physical_marker']['parent']);physical(intent['physical_marker']['directory'])
    require({k:v for k,v in intent['physical_marker'].items() if k not in ('parent','directory')}==
        {k:v for k,v in marker.items() if k not in ('parent','directory')}, 'physical marker differs')
    require(type(intent['files']) is dict and 'issue.alignment.sqlite' in intent['files'] and
        not set(intent['files'])-{'issue.alignment.sqlite','issue.alignment.sqlite-wal','issue.alignment.sqlite-shm'},
        'disposition file set differs')
    for value in intent['files'].values():
        fields(value,('dev','ino','uid','mode','size','sha256'));sha(value['sha256'])
        require(all(type(value[k]) is int and value[k]>=0 for k in ('dev','ino','uid','mode','size')) and
            value['mode']==0o600, 'disposition file identity differs')
    operation=by_id.get(intent['operation'])
    require(operation is not None and operation['kind']=='issue_alternatives_dispose_finalized' and
        operation['input']==intent['input'] and operation['state']==fence['state'], 'disposition operation pair differs')
    if tombstone is None:
        require(operation['result']==reference, 'uncertain disposition intent differs')
    else:
        request,output=retained(operation)
        require(request['inputs']==inputs and output=={'disposed':True,'tombstone':fence['result']} and
            tombstone['terminal']==intent['terminal'], 'committed disposition result differs')
    status=read(intent['status']);status_row=by_id.get(status.get('operation'))
    require(status_row is not None and status_row['kind']=='alternatives_status' and
        status_row['result']==intent['status'], 'committed terminal operation missing')
    _,output=retained(status_row)
    require(output.get('complete') is True and output.get('terminal')==intent['terminal'], 'terminal output differs')
    terminal=read(intent['terminal'])
    require(terminal.get('kind')=='issue-alternatives-terminal-v1' and terminal.get('complete') is True and
        terminal.get('plan')==plan['fingerprint'] and terminal.get('owner')==owner_ref and terminal.get('key')==key and
        read(terminal['source'])=={'plan':plan,'owner':owner,'snapshot':plan['snapshot']} and
        all(terminal.get(k) is False for k in ('persisted','ready','clean_review','publication')), 'terminal history differs')
    for name in ('attempts','operations'):
        require(type(terminal[name]) is list and len(terminal[name])<=8192, 'terminal history is unbounded')
        for ref in terminal[name]:read(ref)
    record=read(terminal['record']);fields(record,('meta','requests','reservations','grants','answers'))
    for references in record.values():
        require(type(references) is list and len(references)<=8192, 'terminal record is unbounded')
        for ref in references:read(ref)
    receipt=read(intent['receipt']);final=by_id.get(receipt.get('operation'))
    require(final is not None and final['kind']=='issue_alternatives_finalize' and
        final['result']==intent['receipt'], 'original finalization receipt missing')
    request,output=retained(final)
    require(request['inputs']==inputs and output.get('finalized') is True and
        output.get('terminal')==intent['terminal'] and output.get('disposal')=='held', 'finalization receipt differs')
    require(output['native_handles']['finalized'] is True and
        output['native_handles']['root_run_id']==owner['root_run_id'] and
        output['native_handles']['native_plan_identity']==owner['native_plan_identity'], 'retained native scope differs')
    final_intent=by_id.get(digest(['issue_assessment_finalization',key]))
    require(final_intent is not None and final_intent['kind']=='issue_assessment_finalization' and
        final_intent['state']=='complete' and final_intent['input']==key and
        output.get('receipt')=={'operation':final['id'],'input':final['input'],'intent':final_intent['result']},
        'finalization intent pair differs')
    final_proof=read(final_intent['result'])
    fields(final_proof,('version','kind','owner','operation','input','inputs','scope'))
    require(type(final_proof['version']) is int and final_proof['version']==1 and
        final_proof['kind']=='issue-assessment-finalization-intent-v1' and final_proof['owner']==owner_ref and
        final_proof['operation']==final['id'] and final_proof['input']==final['input'] and
        final_proof['inputs']==inputs and final_proof['scope']=={name:output['native_handles'][name] for name in
            ('root_run_id','native_plan_identity','scope_digest','capture_identity')}, 'finalization intent differs')
    return {'state':fence['state'],'intent':reference,'result':fence['result'] if tombstone else None,
            'inputs':inputs,'physical_marker':intent['physical_marker'],'evidence':sorted(evidence_refs)}


def absence_operation(key,proof):
    return digest([ABSENCE_KIND,key,digest(proof)])


def absence_chain(rows, *, owner, marker, marker_reference, namespace, binding, read):
    """Separate bounded restore chain for retained empty/absent disposition."""
    key=digest(owner);by_reference={};previous=set()
    require(len(rows)<=128, 'absence restore history exceeds its bounded reader')
    for row in rows:
        fields(row,('id','kind','input','state','result'));proof=read(row['result'])
        unknown_absent=type(proof) is dict and type(proof.get('version')) is int and proof['version']==2
        fields(proof,('version','kind','key','owner','marker','namespace','backup','previous','run_sha256',
            'disposition_intent','disposition_state','disposition_result','parent','directory')+
            (('geometry',) if unknown_absent else ()))
        require((type(proof['version']) is int and proof['version']==1 and proof['kind']==ABSENCE_PROOF or
            unknown_absent and proof['kind']==UNKNOWN_ABSENCE_PROOF and proof['geometry']=='uncertain-absent' and
            binding['state']=='uncertain' and binding['result'] is None and proof['directory'] is None) and
            proof['key']==key and proof['owner']==marker['owner'] and proof['marker']==marker_reference and
            proof['namespace']==str(namespace) and row['id']==absence_operation(key,proof) and
            row['kind']==ABSENCE_KIND and row['input']==digest(proof) and row['state']=='complete' and
            (proof['disposition_intent'],proof['disposition_state'],proof['disposition_result'])==
            (binding['intent'],binding['state'],binding['result']), 'absence restore association differs')
        physical(proof['parent']);sha(proof['run_sha256'])
        if proof['directory'] is not None:physical(proof['directory'])
        require(unknown_absent or (proof['directory'] is None)==(binding['state']=='complete'), 'absence state differs')
        manifest=read(proof['backup'])
        fields(manifest,('format','suite','installation','engine','configuration','stores','files','directories'))
        require(manifest['format']==FORMAT and manifest['suite']=='cf-workflows' and
            all(type(manifest[name]) is dict for name in ('stores','files','directories')), 'absence backup differs')
        prefix='mounted/'+owner['provenance']['workspace_digest']+'/'
        run='runs/'+hashlib.sha256(owner['logical_run'].encode()).hexdigest()+'.sqlite'
        require(manifest['stores'].get(prefix+run)=={'store':'run','schema_version':3,'sha256':proof['run_sha256']} and
            not any(name.startswith(prefix+marker['path']+'/') for group in ('stores','files','directories') for name in manifest[group]) and
            type(manifest['directories'].get(prefix+'issue-assessments')) is int and
            manifest['directories'][prefix+'issue-assessments']==0o700 and
            (type(manifest['directories'].get(prefix+marker['path'])) is int and
             manifest['directories'][prefix+marker['path']]==0o700 if binding['state']=='uncertain' and not unknown_absent
             else prefix+marker['path'] not in manifest['directories']),
            'absence backup physical layout differs')
        if unknown_absent:
            require(not any(prefix+marker['path'] in manifest[group] for group in ('stores','files','directories')),
                'uncertain absence backup contains its key entry')
        references=[marker_reference,marker['owner'],*binding['evidence']]
        if binding['result'] is not None:references.append(binding['result'])
        if proof['previous'] is not None:references.append(proof['previous']);previous.add(proof['previous'])
        require(all(manifest['files'].get(prefix+ref)=={'file':'artifact','sha256':ref[10:-5]} for ref in references),
            'absence backup original evidence missing')
        require(row['result'] not in by_reference, 'duplicate absence restore reference')
        by_reference[row['result']]=proof
    if not by_reference:return None
    require(previous<=set(by_reference), 'absence restore predecessor missing')
    tips=set(by_reference)-previous;require(len(tips)==1,'absence restore history forks or cycles')
    tip=next(iter(tips));visited=set();current=tip
    while current is not None:
        require(current in by_reference and current not in visited,'absence restore predecessor cycle')
        visited.add(current);current=by_reference[current]['previous']
    require(visited==set(by_reference),'disconnected absence restore history')
    return tip,by_reference[tip]
