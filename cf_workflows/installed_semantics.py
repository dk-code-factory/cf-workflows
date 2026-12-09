"""Installed semantic assessment through scoped engine sessions and durable questions.

This extends the existing explanation transport with the fixed validator and
question leaves. The engine owns execution and question answers. This consumer
retains immutable subordinate intents and never retries an uncertain start.
"""
from . import persistence
import copy
from contextlib import closing
import hashlib
import re
import sqlite3
from pathlib import Path

from . import acceptance, admission, configuration_binding, derived_package, dk_pr_fix, scoped_admission, semantic, validator_binding
from .installed_sessions import EngineTransport
from .validator_binding import BindingError

VALIDATION = validator_binding.VALIDATION
CLARIFICATION = validator_binding.CLARIFICATION
INDEX_SCHEMA = {
    'request_scope': 'CREATE TABLE request_scope (singleton INTEGER PRIMARY KEY CHECK(singleton=1), content TEXT NOT NULL)',
    'session_slots': 'CREATE TABLE session_slots (sequence INTEGER PRIMARY KEY, correlation TEXT UNIQUE NOT NULL, content TEXT NOT NULL)',
}
INDEX_COLUMNS = {
    'request_scope': [(0, 'singleton', 'INTEGER', 0, None, 1), (1, 'content', 'TEXT', 1, None, 0)],
    'session_slots': [(0, 'sequence', 'INTEGER', 0, None, 1), (1, 'correlation', 'TEXT', 1, None, 0),
                      (2, 'content', 'TEXT', 1, None, 0)],
}


class DeferredLedger:
    """Open acceptance history only after complete structural admission needs it."""
    def __init__(self, opener):
        self.opener, self.ledger = opener, None

    def __getattr__(self, name):
        if name not in ('acceptance', 'together', 'why', 'question', 'ask', 'asked', 'accept'):
            raise AttributeError(name)
        if self.ledger is None:
            self.ledger = self.opener()
        return getattr(self.ledger, name)

    def close(self):
        if self.ledger is not None:
            self.ledger.close()


class SemanticTransport(EngineTransport):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._packages = {}
        self._validator_binding = None
        self._question_binding = None
        self._providers = {}
        self._answered_gates = {}
        if self.read_asset is None:
            self.read_asset = self._read_declared_asset

    def deferred_ledger(self):
        return DeferredLedger(self.open_ledger)

    def open_ledger(self):
        """Use the existing suite acceptance/write ledger, never a parallel store."""
        path = acceptance.locations()['ledger']
        parent = path.parent
        for protected in (self.install, self.roots.get('repository')):
            if protected is not None:
                protected = Path(protected).resolve()
                if parent == protected or protected in parent.parents or parent in protected.parents:
                    raise BindingError('configuration ledger must be separate from target and installation')
        derived_package.safe_directory(parent)
        self._database_path(path)
        ledger = acceptance.Ledger(path)
        path.chmod(0o600)
        return ledger

    def _read_declared_asset(self, name):
        if name == 'bootstrap/configuration-validator.toml':
            return self.engine.read_asset('host/cf_workflows/' + name)
        if name in (validator_binding.DEFINITION, configuration_binding.DEFINITION,
                    configuration_binding.ADMITTED_DEFINITION):
            return admission.read_file(self.install, name, 'declared_definition')
        raise BindingError('asset is not an admitted definition')

    def _semantic_session(self, inputs, correlation, purpose):
        target = VALIDATION if purpose == 'validation' else CLARIFICATION
        if target not in self._packages:
            self._packages[target] = derived_package.stage(self.context, self.engine, self.retained_root, target=target)
        root, identity = self._packages[target]
        scope = self.context['scope']
        report_scope = {'original_package_digest': scope['original_digest'],
                        'derived_package_digest': identity['digest'], 'host_digest': scope['host_digest'],
                        'request_digest': scope['request_digest'],
                        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        session = {'intent': {'scope': copy.deepcopy(scope), 'derived_root': root,
                             'derived_digest': identity['digest'], 'inputs': copy.deepcopy(inputs)},
                   'correlation_key': correlation, 'purpose': purpose,
                   'result_workflow': target, 'result_job': 'validate' if purpose == 'validation' else 'clarify',
                   'result_step': 'validator' if purpose == 'validation' else 'question'}
        return session, report_scope

    def _inspect_semantic(self, session, scope):
        report = self.engine.inspect_plan_pure_v1(session=copy.deepcopy(session))
        if session['purpose'] == 'validation':
            validator_binding.check_definition(self.install, read_asset=self.read_asset)
            definition = admission.definition_bytes(self.install, validator_binding.DEFINITION,
                                                     'validator_definition', read_asset=self.read_asset)
            binding = scoped_admission.binding(report, scope=scope,
                definition_sha256=hashlib.sha256(definition).hexdigest(), providers=self._providers,
                purpose='validation')
        else:
            binding = scoped_admission.question_binding(report, scope=scope, providers=self._providers)
        return report, binding

    @staticmethod
    def capability(binding):
        """Actual supported controls, apart from exact request/capture provenance."""
        return {key: copy.deepcopy(binding[key]) for key in
                ('kind', 'version', 'policy_revision', 'selected_role', 'selected_runtime', 'occurrence')
                if key in binding}

    def structural_admission(self, *, defaults=None, **arguments):
        """Pure target/bootstrap admission, repeated for every revised proposal."""
        try:
            prepared = admission.prepare(**arguments, defaults=defaults, read_asset=self.read_asset)
            if prepared['preflight'] != 'prepared':
                return prepared
            record = prepared['prepared']
            self.check_enclosing_scope()
            admission.require(not record['custom']['skills'], 'custom.skills',
                              'installed supplied-skill dispatch remains pending its separate admission')
            onboard = self.context['skill'] == 'dk-repo-onboard'
            adapter = 'onboard-repository' if onboard else 'configure'
            if (self.context['skill'] not in ('dk-config', 'dk-repo-onboard') or len(record['tasks']) != 1 or
                    record['tasks'][0]['adapter'] != adapter):
                return {'preflight': 'blocked', 'structural': 'pending', 'semantic': None,
                        'error': {'path': 'target.procedure',
                                  'message': 'the selected entry lacks an installed bound execution/completion procedure'},
                        'prepared_digest': prepared['prepared_digest'],
                        'target_preparation': self.target_preparation(record)}
            admission.require(not any(value['effective'] for value in record['effective_permissions'].values()),
                              'permissions', 'the installed explanation procedure performs no publication')
            if onboard:
                self.admission_mode = 'onboard'
                admission.require(not record['semantic_required'] and not record['profiles'] and
                                  len(record['stages']) == 1 and record['stages'][0]['kind'] == 'tasks' and
                                  not record['tasks'][0]['writes'], 'onboard.plan',
                                  'onboarding accepts only its bundled read-only task')
            self._providers = record['runtime']['providers']
            # The exact target contract is checked first. An unsupported target
            # cannot cause a validator or question to be started.
            report = self.prepare_admission(record)
            definition = admission.definition_bytes(self.install, configuration_binding.DEFINITION,
                                                      'configuration_definition', read_asset=self.read_asset)
            target = scoped_admission.binding(report, scope=self.admission_scope,
                definition_sha256=hashlib.sha256(definition).hexdigest(), model=self.controls.get('model'),
                providers=self._providers)
            scoped = {'target': self.capability(target)}
            if record['semantic_required']:
                probe = {'prompt': validator_binding.PROMPT,
                         'input': {'assignment': record, 'files': {}}}
                session, scope = self._semantic_session(probe, 'semantic-structural-validator', 'validation')
                _, self._validator_binding = self._inspect_semantic(session, scope)
                question = {'prompt': 'Resolve the exact proposal.', 'evidence_id': 'structural',
                            'payload': {'request_id': 'structural', 'assessment': {}}}
                session, scope = self._semantic_session(question, 'semantic-structural-question', 'clarification')
                _, self._question_binding = self._inspect_semantic(session, scope)
                scoped['validator'] = self.capability(self._validator_binding)
                scoped['question'] = {key: copy.deepcopy(self._question_binding[key])
                                      for key in ('selected_role', 'selected_runtime', 'policy_revision', 'boundary')}
            selected = target['selected_role']
            capability_record = {'engine': self.admission_engine, 'engine_required': [], 'required': [],
                                 'bindings': {selected: {'provider': admission.CLAUDE_PROVIDER,
                                                         'scoped_evidence': scoped}}}
            result = admission._finish(record, capability_record)
            self.check_enclosing_scope(reserve=not self.inspect_only)
            return result
        except admission.AdmissionError as error:
            return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
                    'error': {'path': error.path, 'message': error.message}}
        except (BindingError, KeyError, TypeError, ValueError, OSError) as error:
            return {'preflight': 'blocked', 'structural': 'pending', 'semantic': None,
                    'error': {'path': 'scoped_evidence', 'message': str(error)}}

    def target_preparation(self, record):
        """Local preset evidence; it is neither an engine plan nor execution authority."""
        result = {'entry': self.context['skill'], 'tasks': copy.deepcopy(record['tasks']),
                  'controls_digest': admission.digest({key: record[key] for key in
                      ('options', 'effective_permissions', 'catalog', 'resources', 'guidance',
                       'prompts', 'preferences', 'adapters', 'limits', 'skills')})}
        if self.context['skill'] in ('dk-pr-fix', 'dk-pr-review'):
            result['declared_input_projection'] = dk_pr_fix.prepared_projection(record)
        return result

    def check_enclosing_scope(self, *, reserve=False):
        """Guard all shortcuts with the immutable raw enclosing request, not a claim.

        Inspect only reads prior records. Compatibility checks cover reservations
        made before the common outer guard existed, without changing them.
        """
        root = self.enclosing_root
        path = root / 'outer-request.json'
        def check():
            if path.exists() or path.is_symlink():
                record = derived_package.read(path)
                admission.fields(record, 'outer_request', ('schema_version', 'kind', 'scope'))
                if (type(record['schema_version']) is not int or record['schema_version'] != 1 or
                        record['kind'] != 'installed_outer_request' or record['scope'] != self.context['scope']):
                    raise BindingError('enclosing request was reused with different original scope')
            if (root / 'sessions').is_symlink():
                raise BindingError('original target reservations cannot traverse linked directories')
            target = root / 'sessions' / (self.request_key + '.json')
            if target.exists() or target.is_symlink():
                record = derived_package.read(target)
                admission.fields(record, 'session_reservation', ('schema_version', 'kind', 'session', 'attempted'))
                if (type(record['schema_version']) is not int or record['schema_version'] != 1 or
                        record['kind'] != 'installed_session_request' or type(record['attempted']) is not bool or
                        record['session']['intent']['scope'] != self.context['scope']):
                    raise BindingError('original target reservation has another enclosing scope')
            index = root / 'semantic' / 'sessions.sqlite3'
            self._database_path(index)
            if index.exists():
                # SQLite mode=ro may still create WAL/SHM files. Our v1 index
                # uses rollback journals; hold foreign WAL state for explicit
                # recovery rather than writing auxiliaries during inspection.
                with index.open('rb') as stream:
                    header = stream.read(20)
                if header[:16] != b'SQLite format 3\x00' or header[18:20] != b'\x01\x01':
                    raise BindingError('original semantic index needs supported rollback-journal recovery')
                try:
                    with closing(persistence.connect(index.as_uri() + '?mode=ro', uri=True)) as database:
                        self._validate_index_schema(database)
                        self._check_index_scope(database)
                except sqlite3.Error:
                    raise BindingError('original semantic reservation is unreadable') from None
        if reserve:
            if self.inspect_only:
                raise BindingError('pure inspection cannot reserve an enclosing request')
            check()  # Reject foreign state before creating any new lock or guard.
            derived_package.safe_directory(root)
            with derived_package.lock(root / 'outer-request.lock'):
                check()
                if not path.exists():
                    derived_package.write(path, {'schema_version': 1, 'kind': 'installed_outer_request',
                                                 'scope': self.context['scope']})
        else:
            check()

    def native_session(self, task):
        if (self.context['skill'], self.admission_mode) == ('dk-repo-onboard', 'onboard'):
            # The generic subject reader reports ordinary read failures as gaps.
            # Recheck installed path admission after discovery before dispatch.
            from .installed_configuration import state_paths
            state_paths(self)
        self.check_enclosing_scope(reserve=not self.inspect_only)
        return super().native_session(task)

    def _index(self):
        parent = derived_package.safe_directory(self.retained_root / 'semantic')
        return parent, parent / 'sessions.sqlite3'

    @staticmethod
    def _database_path(path):
        if any(parent.is_symlink() for parent in path.parents):
            raise BindingError('database cannot traverse linked directories')
        for candidate in (path, *(Path(str(path) + suffix) for suffix in ('-journal', '-wal', '-shm'))):
            if candidate.is_symlink() or (candidate.exists() and not candidate.is_file()):
                raise BindingError('database and companions cannot be linked or special files')

    @staticmethod
    def _validate_index_schema(database):
        if database.execute('PRAGMA user_version').fetchone()[0] != 1:
            raise BindingError('unsupported semantic database version')
        objects = database.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
        tables = {name: sql for kind, name, sql in objects if kind == 'table'}
        if set(tables) != set(INDEX_SCHEMA) or any(kind not in ('table', 'index') for kind, _, _ in objects):
            raise BindingError('semantic database schema differs')
        normalize = lambda sql: re.sub(r'\s+', '', sql).lower()
        for name, statement in INDEX_SCHEMA.items():
            if (normalize(tables[name]) != normalize(statement) or
                    database.execute('PRAGMA table_info(' + name + ')').fetchall() != INDEX_COLUMNS[name]):
                raise BindingError('semantic database types or constraints differ')
        if database.execute('PRAGMA index_list(request_scope)').fetchall():
            raise BindingError('semantic database has foreign scope indexes')
        indexes = database.execute('PRAGMA index_list(session_slots)').fetchall()
        if (len(indexes) != 1 or indexes[0][2:] != (1, 'u', 0) or
                database.execute('PRAGMA index_info(' + indexes[0][1] + ')').fetchall() != [(0, 1, 'correlation')]):
            raise BindingError('semantic database correlation must be uniquely constrained')

    def _check_index_scope(self, database):
        if database.execute('SELECT count(*) FROM request_scope').fetchone()[0] != 1:
            raise BindingError('semantic database has multiple scopes')
        stored = database.execute('SELECT content FROM request_scope WHERE singleton=1').fetchone()
        if stored is None or admission.load_json(stored[0]) != self.context['scope']:
            raise BindingError('original semantic request scope differs')

    def _load_index(self, path):
        self._database_path(path)
        with closing(persistence.connect(path)) as database, database:
            database.execute('PRAGMA synchronous=FULL')
            version = database.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                if database.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                    raise BindingError('unversioned semantic database')
                for statement in INDEX_SCHEMA.values():
                    database.execute(statement)
                database.execute('INSERT INTO request_scope VALUES (1, ?)',
                                 (admission.canonical(self.context['scope']).decode(),))
                database.execute('PRAGMA user_version=1')
            elif version != 1:
                raise BindingError('unsupported semantic database version')
            self._validate_index_schema(database)
            self._check_index_scope(database)
            rows = database.execute('SELECT sequence, correlation, content FROM session_slots ORDER BY sequence').fetchall()
            slots = [admission.load_json(row[2]) for row in rows]
            if any(row[0] != number or row[1] != slot.get('session', {}).get('correlation_key')
                   for number, (row, slot) in enumerate(zip(rows, slots))):
                raise BindingError('semantic database slot coordinates differ')
        path.chmod(0o600)
        record = {'schema_version': 1, 'kind': 'installed_semantic_sessions',
                  'scope': copy.deepcopy(self.context['scope']), 'slots': slots}
        correlations = []
        for item in record['slots']:
            admission.fields(item, 'semantic_slot', ('application_request', 'session', 'attempted', 'run_id'))
            admission.require(type(item['attempted']) is bool and isinstance(item['application_request'], str) and
                              (item['run_id'] is None or isinstance(item['run_id'], str)),
                              'semantic_slot', 'invalid subordinate reservation')
            correlations.append(item['session']['correlation_key'])
        admission.require(len(correlations) == len(set(correlations)), 'semantic_index', 'duplicate subordinate claims')
        return record

    def _write_index(self, path, index):
        # Callers hold the request lock. SQLite retains separate immutable slots;
        # it is an application journal, never a scheduling or provider loop.
        self._database_path(path)
        with closing(persistence.connect(path)) as database, database:
            database.execute('PRAGMA synchronous=FULL')
            self._validate_index_schema(database)
            self._check_index_scope(database)
            for sequence, slot in enumerate(index['slots']):
                correlation = slot['session']['correlation_key']
                current = database.execute('SELECT correlation FROM session_slots WHERE sequence=?',
                                           (sequence,)).fetchone()
                if current is not None and current[0] != correlation:
                    raise BindingError('subordinate session ordering changed')
                database.execute('INSERT INTO session_slots VALUES (?, ?, ?) '
                                 'ON CONFLICT(sequence) DO UPDATE SET content=excluded.content',
                                 (sequence, correlation, admission.canonical(slot).decode()))

    def _send(self, session, report, application_request):
        """Reserve one immutable subordinate intent before entering controller lifecycle."""
        session = copy.deepcopy(session)
        session['expected_pure_identity'] = report['identity']
        self.check_enclosing_scope(reserve=not self.inspect_only)
        if self.inspect_only:
            raise semantic.SessionPending('inspected', {'phase': 'pure', 'plan': report})
        parent, path = self._index()
        with derived_package.lock(parent / 'index.lock'):
            index = self._load_index(path)
            matched = [item for item in index['slots']
                       if item['session']['correlation_key'] == session['correlation_key']]
            if matched:
                slot = matched[0]
                comparable = {key: value for key, value in slot['session'].items() if key != 'expected_identity'}
                if comparable != session or slot['application_request'] != application_request:
                    raise BindingError('original subordinate claim has different content')
                session = slot['session']
            else:
                slot = {'application_request': application_request, 'session': session,
                        'attempted': False, 'run_id': None}
                index['slots'].append(slot)
                self._write_index(path, index)
            if slot['attempted']:
                lookup = self.engine.lookup_session(session=copy.deepcopy(session))
                if not lookup.get('found'):
                    raise semantic.SessionPending('waiting', {'phase': 'reconciliation', 'uncertain': True})
                run = lookup['retained']
            else:
                configured = self.engine.inspect_plan(session=copy.deepcopy(session))
                if (not configured.get('bound') or
                        configured.get('selection_binding') != 'actual-configured-runner' or
                        configured.get('selected_role') != report['selected_role'] or
                        configured.get('selected_runtime') != report['selected_runtime'] or
                        configured.get('admitted') != report['admitted'] or
                        configured.get('pending') != report['pending']):
                    raise BindingError('configured semantic session differs from pure admission')
                session['expected_identity'] = configured['identity']
                slot.update(session=session, attempted=True)
                self._write_index(path, index)
                try:
                    run = self.engine.start_session(session=copy.deepcopy(session))
                except Exception:
                    raise semantic.SessionPending('waiting', {'phase': 'reconciliation', 'uncertain': True}) from None
            if not isinstance(run, dict) or not isinstance(run.get('run_id'), str):
                raise BindingError('semantic session returned no original run')
            if slot['run_id'] is not None and slot['run_id'] != run['run_id']:
                raise BindingError('original semantic run changed')
            slot['run_id'] = run['run_id']
            self._write_index(path, index)
            return session, run

    def validator_session(self, task):
        if task.get('provider') != admission.CLAUDE_PROVIDER or self._validator_binding is None:
            raise BindingError('validator has no tool-free scoped admission')
        lifecycle = []
        for answer in task['clarifications']:
            key = (answer['gate_id'], answer['answer_id'])
            authorized = self._answered_gates.get(key)
            if authorized is None or any(answer[name] != authorized[name] for name in
                    ('gate_id', 'evidence_id', 'answer_id', 'value')):
                raise BindingError('validator clarification lacks the original answered gate')
            lifecycle.append(authorized)
        correlation = 'cfg-validation-' + admission.digest({'claim': task['claim'], 'answers': lifecycle})[:40]
        hook = getattr(type(self), '_selected_semantic_request', None)
        original = hook(self, 'validation', correlation, task['request_id'], task) if hook else None
        if original is None:
            reader = getattr(type(self), '_selected_readable', None)
            inputs = validator_binding.validate_inputs(task, self.roots,
                _reader=(lambda key, expected: reader(self, key, expected)) if reader else None)
            from .selected_claim_inputs import SelectedClaimTransport
            if type(self) is SelectedClaimTransport:
                if self._selected_supplement is not None:
                    from .selected_semantic_revised import assessment_inputs
                    inputs = assessment_inputs(self, task, inputs)
                else:
                    from .selected_semantic_ledger import assessment_inputs
                    inputs = assessment_inputs(self, task, inputs)
            session, scope = self._semantic_session(inputs, correlation, 'validation')
            report, binding = self._inspect_semantic(session, scope)
            if binding != self._validator_binding:
                raise BindingError('exact validator controls differ from structural admission')
            before = getattr(type(self), '_selected_before_send', None)
            if before: before(self, session, report, binding, task['request_id'])
        else:
            session, report, binding = original
        session, run = self._send(session, report, task['request_id'])
        return self._validator_result(task, session, report, run)

    def _validator_result(self, task, session, report, run):
        result = self._session_result(session, run['run_id'])
        policy = _validator_result_header(session, report, run, result)
        semantic.check_tool_policy(policy, result.get('agent'), task)
        _validator_result_attempt(result, policy)
        return _validator_result_observation(task, result, self._result_reference(session, result), policy)

    def _read_slot(self, slot):
        session = slot['session']
        found = self.engine.lookup_session(session=copy.deepcopy(session))
        if not found.get('found'):
            raise semantic.SessionPending('waiting', {'phase': 'reconciliation', 'uncertain': True,
                                                      'question': copy.deepcopy(session['intent']['inputs'])})
        run = found['retained']
        if slot['run_id'] is not None and run['run_id'] != slot['run_id']:
            raise BindingError('question belongs to another retained run')
        result = self.engine.read_gates(session=copy.deepcopy(session), run_id=run['run_id'])
        if (not isinstance(result, dict) or result.get('version') != 1 or
                result.get('plan_identity') != session['expected_identity'] or
                result.get('session', {}).get('run_id') != run['run_id'] or not isinstance(result.get('gates'), list)):
            raise BindingError('question records belong to another original session')
        mapped = []
        inputs = session['intent']['inputs']
        for gate in result['gates']:
            if (gate.get('origin_run_id') != run['run_id'] or gate.get('job_id') != 'clarify' or
                    gate.get('step_id') != 'question' or gate.get('evidence_id') != inputs['evidence_id'] or
                    gate.get('prompt') != inputs['prompt'] or gate.get('payload') != inputs['payload']):
                raise BindingError('retained question differs from its immutable request')
            value = validator_binding.gate(gate, slot['application_request'])
            if value is not None:
                mapped.append(value)
        if not result['gates']:
            status = result['session'].get('status')
            if status not in ('queued', 'running', 'waiting'):
                raise BindingError('question session has no gate: ' + str(status))
            raise semantic.SessionPending('waiting', {'phase': 'question', 'run_id': run['run_id'],
                                                      'question': copy.deepcopy(inputs)})
        return mapped, result['gates']

    def input_gates(self, request_id):
        if self.inspect_only:
            return []
        parent, path = self._index()
        with derived_package.lock(parent / 'index.lock'):
            index = self._load_index(path)
            records = []
            for slot in index['slots']:
                if slot['application_request'] == request_id and slot['session']['purpose'] == 'clarification':
                    if not slot['attempted']:
                        continue
                    try:
                        mapped, _ = self._read_slot(slot)
                    except semantic.SessionPending as failure:
                        raise semantic.SessionPending(failure.status, {**failure.evidence,
                            'gates': copy.deepcopy(records),
                            'question': copy.deepcopy(slot['session']['intent']['inputs'])}) from None
                    records.extend(mapped)
            self._answered_gates = {(item['gate_id'], item['answer']['answer_id']): {
                'gate_id': item['gate_id'], 'evidence_id': item['evidence_id'],
                'answer_id': item['answer']['answer_id'], 'value': copy.deepcopy(item['answer']['value'])}
                for item in records if item['status'] == 'answered'}
            return records

    def open_input_gate(self, request):
        if self._question_binding is None:
            raise BindingError('question has no scoped declaration')
        inputs = {'prompt': request['prompt'], 'evidence_id': request['evidence_id'],
                  'payload': {'request_id': request['request_id'], 'assessment': request['payload']}}
        parent, path = self._index()
        with derived_package.lock(parent / 'index.lock'):
            index = self._load_index(path)
            previous = [item for item in index['slots'] if item['application_request'] == request['request_id'] and
                        item['session']['purpose'] == 'clarification']
            # Reuse an identical unresolved original. A verified terminal question
            # permits a distinct generation, never retrying the original send.
            generation = len(previous)
            if previous and previous[-1]['session']['intent']['inputs'] == inputs:
                slot = previous[-1]
                if slot['attempted']:
                    mapped, raw = self._read_slot(slot)
                    if mapped and mapped[-1]['status'] == 'waiting':
                        return {'gate_id': mapped[-1]['gate_id']}
                    if not raw:
                        raise semantic.SessionPending('waiting', {'phase': 'question'})
                else:
                    generation -= 1
        correlation = 'cfg-question-' + admission.digest({'request': request['request_id'], 'generation': generation})[:40]
        hook = getattr(type(self), '_selected_semantic_request', None)
        original = hook(self, 'clarification', correlation, request['request_id'], request) if hook else None
        if original is None:
            session, scope = self._semantic_session(inputs, correlation, 'clarification')
            report, binding = self._inspect_semantic(session, scope)
            if binding != self._question_binding:
                raise BindingError('exact question declaration differs from structural admission')
            before = getattr(type(self), '_selected_before_send', None)
            if before: before(self, session, report, binding, request['request_id'])
        else:
            session, report, binding = original
        session, run = self._send(session, report, request['request_id'])
        mapped, _ = self._read_slot({'session': session, 'run_id': run['run_id'],
                                    'application_request': request['request_id']})
        waiting = [item for item in mapped if item['status'] == 'waiting']
        if len(waiting) != 1:
            raise BindingError('question did not open exactly one pending gate')
        return {'gate_id': waiting[0]['gate_id']}


def _validator_result_header(session, report, run, result):
    if (not isinstance(result, dict) or result.get('version') != 1 or
            result.get('plan_identity') != session['expected_identity'] or
            result.get('session', {}).get('run_id') != run['run_id']):
        raise BindingError('validator result belongs to another original session')
    if result.get('ready') is not True:
        status = result['session'].get('status')
        if status not in ('queued', 'running', 'waiting'):
            raise BindingError('original validator is ' + str(status))
        raise semantic.SessionPending('waiting', {'phase': 'validator', 'run_id': run['run_id']})
    occurrence = report['occurrences'][0]
    if result.get('definition_sha256') != occurrence['definition_sha256'] or result.get('model') != occurrence['effective_controls']['model']:
        raise BindingError('validator definition or model differs from the admitted occurrence')
    policy = result.get('policy')
    return policy


def _validator_result_attempt(result, policy):
    if result.get('task_attempt_id') != policy['task_attempt_id'] or result.get('invocation_id') != policy['invocation_id']:
        raise BindingError('validator result and policy attempt identities differ')


def _validator_result_observation(task, result, reference, policy):
    return {'result_ref': reference,
            'output': result.get('structured'), 'observation': {
                'session_id': result['agent'], 'agent': task['agent'], 'role': admission.VALIDATOR_ROLE,
                'definition_sha256': admission.BOOTSTRAP_SHA256, 'skills_loaded': [],
                'operations': None, 'tool_policy': policy}}
