"""Installed semantic assessment through scoped engine sessions and durable questions.

This extends the existing explanation transport with the fixed validator and
question leaves. The engine owns execution and question answers. This consumer
retains immutable subordinate intents and never retries an uncertain start.
"""
import copy
import hashlib
import sqlite3
from pathlib import Path

from . import acceptance, admission, configuration_binding, derived_package, dk_pr_fix, scoped_admission, semantic, validator_binding
from .installed_sessions import EngineTransport
from .validator_binding import BindingError

VALIDATION = validator_binding.VALIDATION
CLARIFICATION = validator_binding.CLARIFICATION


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
            admission.require(not record['custom']['skills'], 'custom.skills',
                              'installed supplied-skill dispatch remains pending its separate admission')
            if (self.context['skill'] != 'dk-config' or len(record['tasks']) != 1 or
                    record['tasks'][0]['adapter'] != 'configure'):
                return {'preflight': 'blocked', 'structural': 'pending', 'semantic': None,
                        'error': {'path': 'target.procedure',
                                  'message': 'the selected entry lacks an installed bound execution/completion procedure'},
                        'prepared_digest': prepared['prepared_digest'],
                        'target_preparation': self.target_preparation(record)}
            admission.require(not any(value['effective'] for value in record['effective_permissions'].values()),
                              'permissions', 'the installed explanation procedure performs no publication')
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
            return admission._finish(record, capability_record)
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

    def _index(self):
        parent = derived_package.safe_directory(self.retained_root / 'semantic')
        return parent, parent / 'sessions.sqlite3'

    @staticmethod
    def _database_path(path):
        for candidate in (path, *(Path(str(path) + suffix) for suffix in ('-journal', '-wal', '-shm'))):
            if candidate.is_symlink() or (candidate.exists() and not candidate.is_file()):
                raise BindingError('database and companions cannot be linked or special files')

    def _load_index(self, path):
        self._database_path(path)
        with sqlite3.connect(path) as database:
            database.execute('PRAGMA synchronous=FULL')
            version = database.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                if database.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                    raise BindingError('unversioned semantic database')
                database.execute('CREATE TABLE request_scope (singleton INTEGER PRIMARY KEY CHECK(singleton=1), content TEXT NOT NULL)')
                database.execute('CREATE TABLE session_slots (sequence INTEGER PRIMARY KEY, correlation TEXT UNIQUE NOT NULL, content TEXT NOT NULL)')
                database.execute('INSERT INTO request_scope VALUES (1, ?)',
                                 (admission.canonical(self.context['scope']).decode(),))
                database.execute('PRAGMA user_version=1')
            elif version != 1:
                raise BindingError('unsupported semantic database version')
            tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables != {'request_scope', 'session_slots'}:
                raise BindingError('semantic database schema differs')
            expected_columns = {'request_scope': ('singleton', 'content'),
                                'session_slots': ('sequence', 'correlation', 'content')}
            for table, columns in expected_columns.items():
                if tuple(row[1] for row in database.execute('PRAGMA table_info(' + table + ')')) != columns:
                    raise BindingError('semantic database columns differ')
            if database.execute('SELECT count(*) FROM request_scope').fetchone()[0] != 1:
                raise BindingError('semantic database has multiple scopes')
            stored = database.execute('SELECT content FROM request_scope WHERE singleton=1').fetchone()
            if stored is None or admission.load_json(stored[0]) != self.context['scope']:
                raise BindingError('original semantic request scope differs')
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
        with sqlite3.connect(path) as database:
            database.execute('PRAGMA synchronous=FULL')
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
        inputs = validator_binding.validate_inputs(task, self.roots)
        lifecycle = []
        for answer in task['clarifications']:
            key = (answer['gate_id'], answer['answer_id'])
            authorized = self._answered_gates.get(key)
            if authorized is None or any(answer[name] != authorized[name] for name in
                    ('gate_id', 'evidence_id', 'answer_id', 'value')):
                raise BindingError('validator clarification lacks the original answered gate')
            lifecycle.append(authorized)
        correlation = 'cfg-validation-' + admission.digest({'claim': task['claim'], 'answers': lifecycle})[:40]
        session, scope = self._semantic_session(inputs, correlation, 'validation')
        report, binding = self._inspect_semantic(session, scope)
        if binding != self._validator_binding:
            raise BindingError('exact validator controls differ from structural admission')
        session, run = self._send(session, report, task['request_id'])
        result = self.engine.session_result(session=session, run_id=run['run_id'])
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
        semantic.check_tool_policy(policy, result.get('agent'), task)
        if result.get('task_attempt_id') != policy['task_attempt_id'] or result.get('invocation_id') != policy['invocation_id']:
            raise BindingError('validator result and policy attempt identities differ')
        return {'result_ref': 'agent-run:' + admission.digest({'session': session, 'result': result}),
                'output': result.get('structured'), 'observation': {
                    'session_id': result['agent'], 'agent': task['agent'], 'role': admission.VALIDATOR_ROLE,
                    'definition_sha256': admission.BOOTSTRAP_SHA256, 'skills_loaded': [],
                    'operations': None, 'tool_policy': policy}}

    def _read_slot(self, slot):
        session = slot['session']
        found = self.engine.lookup_session(session=copy.deepcopy(session))
        if not found.get('found'):
            raise semantic.SessionPending('waiting', {'phase': 'reconciliation', 'uncertain': True})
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
            raise semantic.SessionPending('waiting', {'phase': 'question', 'run_id': run['run_id']})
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
                    mapped, _ = self._read_slot(slot)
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
        session, scope = self._semantic_session(inputs, correlation, 'clarification')
        report, binding = self._inspect_semantic(session, scope)
        if binding != self._question_binding:
            raise BindingError('exact question declaration differs from structural admission')
        session, run = self._send(session, report, request['request_id'])
        mapped, _ = self._read_slot({'session': session, 'run_id': run['run_id'],
                                    'application_request': request['request_id']})
        waiting = [item for item in mapped if item['status'] == 'waiting']
        if len(waiting) != 1:
            raise BindingError('question did not open exactly one pending gate')
        return {'gate_id': waiting[0]['gate_id']}
