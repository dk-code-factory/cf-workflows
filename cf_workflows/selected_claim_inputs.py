"""Closed original selected semantic proof; no application or dispatch authority.

Only the canonical post-semantic projection on the exact transport below can
produce this value. Existing selected/public transports and source formats stay
unchanged. Reused-only assessments and Claude capsule publication remain separate work.
"""
import copy
from dataclasses import dataclass
import hashlib

from . import acceptance, admission, dk_pr_fix, semantic, skills
from .installed_selected_semantics import SelectedSemanticTransport, _require
from . import installed_selected_state as state
from .installed_semantics import SemanticTransport
from .validator_binding import BindingError

_VALIDATED = object()


@dataclass(frozen=True, init=False)
class SelectedClaimInputs:
    """Immutable request/proposal association, never a claim or native receipt."""
    content: bytes

    def __init__(self, value, *, _seal=None):
        _require(_seal is _VALIDATED, 'selected claim inputs require original semantic proof')
        object.__setattr__(self, 'content', admission.canonical(value))

    def document(self):
        return admission.load_json(self.content)


def _original_acceptance(transport, admitted, projection):
    """Reobserve the original committed validator slot; never start/reserve one."""
    _require(type(transport) is SelectedClaimTransport and not transport.inspect_only,
             'selected claim producer requires its exact original transport')
    return SelectedClaimInputs(_original_acceptance_data(transport, admitted, projection), _seal=_VALIDATED)


def _original_acceptance_data(transport, admitted, projection):
    transport.check_enclosing_scope()
    record = transport._selected_record
    key = record['key']
    structural = copy.deepcopy(transport._selected_structural)
    split = acceptance.plan(structural, None)
    # No acceptance-ledger argument or invented historical acceptance is exposed
    # here. A later closed producer must bind reusable acceptances to that ledger.
    _require(admitted['reuse'] == {'reused': {}, 'subjects': [unit['identity'] for unit in split['subjects']],
                                   'invalidated': {}},
             'selected claim semantic reuse requires its separate original ledger proof')
    assessment = admitted['assessment']
    _require(assessment['validator'] is not None, 'selected claim requires its original validator')
    expected_task = semantic.assignment(structural, structural['admission']['request_id'],
                                        admitted['clarifications'], split)
    matches = []
    for slot in transport._selected_slots():
        session = slot['session']
        if session.get('purpose') != 'validation' or not slot['attempted']:
            continue
        # Original readers check retained preparation bytes, revisions, answered
        # gates, exact pure controls and input/session association independently.
        receipt = transport._receipt(slot)
        if receipt['proposal_key'] != key:
            continue
        _require(state.semantic_record(transport.retained_root, key, session['correlation_key']) == receipt,
                 'selected claim validator belongs to another proposal')
        task = session['intent']['inputs']['input']['assignment']
        if task != expected_task:
            continue
        _require(type(slot['run_id']) is str and bool(slot['run_id']) and
                 slot['application_request'] == expected_task['request_id'],
                 'selected claim lacks its original committed session run')
        transport._check_original_task(task, session['intent']['inputs'])
        # The existing production reader validates the actual engine result,
        # configured policy, attempt and invocation before check_session. No
        # arbitrary subclass callback or caller-supplied result is consulted.
        result = SemanticTransport._validator_result(transport, task, session,
            receipt['pure_report'], {'run_id': slot['run_id']})
        reference, session_id, verdict = semantic.check_session(result, task,
            {answer['answer_id'] for answer in task['clarifications']})
        _require(verdict['verdict'] == 'accepted', 'selected original validator did not accept')
        validator = {'role': task['role'], 'definition_sha256': task['definition_sha256'],
            'agent': task['agent'], 'session_id': session_id, 'result_ref': reference, 'claim': task['claim']}
        expected = semantic.outcome(structural, record['proposal'], task['request_id'], verdict,
                                    task['clarifications'], validator, split=split)
        _require(expected == admitted, 'selected claim differs from its actual original semantic outcome')
        matches.append({'slot': copy.deepcopy(slot), 'receipt': copy.deepcopy(receipt),
                        'result': result, 'task': task})
    _require(len(matches) == 1, 'selected claim needs one exact original accepted validator slot')
    transport._restore_selected(key)
    _require(transport._selected_record == record and
             projection['manifest'] == transport._selected_target['manifest'] and
             projection['identity'] == transport._selected_target['identity'],
             'selected claim preparation changed while observing acceptance')
    transport.check_enclosing_scope()
    config = admission.read_file(transport.roots['repository'], 'agents.yml', 'engine_configuration')
    _require(hashlib.sha256(config).hexdigest() == record['structural']['config_sha256'] and
             transport.engine.package_identity(root=str(transport.install)) ==
             projection['manifest']['source_package_identity'],
             'selected claim source or configuration changed')
    raw = copy.deepcopy(transport.context['request'])
    original_inputs = state.raw_inputs(transport.context)
    _require(all(original_inputs[name] == record['preparation_inputs'][name] for name in ('request', 'deployment')),
             'selected claim original request values changed')
    # A revision is checked by the original retained gate/reconciliation reader;
    # the enclosing request itself is always the unchanged original document.
    if record['revision'] is None:
        _require(record['proposal'] == {name: original_inputs[name] for name in ('configuration', 'invocation')},
                 'selected claim original proposal values changed')
    item = matches[0]
    prepared = transport._selected_prepared['prepared']
    value = {'version': 1, 'kind': 'cf-selected-claim-original-inputs-v1', 'execution_authority': 'none',
        'scope': copy.deepcopy(transport.context['scope']), 'raw_request': raw,
        'raw_request_value_sha256': admission.digest(raw),
        'proposal_key': key, 'proposal': copy.deepcopy(record['proposal']), 'revision': copy.deepcopy(record['revision']),
        'prepared_digest': record['prepared_digest'], 'prepared': copy.deepcopy(record['prepared']),
        'semantic': {'admitted': copy.deepcopy(admitted), 'slot': item['slot'], 'receipt': item['receipt'],
                     'task': item['task'], 'observed_result': item['result'],
                     'answered_gates': copy.deepcopy(transport._selected_gates)},
        'projection': copy.deepcopy(projection), 'workflow_projection': dk_pr_fix.prepared_projection(prepared),
        'sessions': skills.prepared_session_plan(prepared),
        'source_proposal': copy.deepcopy(record), 'claim_authority': 'not_granted',
        'applied_evidence': 'required-before-acceptance'}
    value['key'] = admission.digest(value)
    _require(len(admission.canonical(value)) <= 1 << 20, 'selected original proof exceeds its fixed bound')
    return value


class SelectedClaimTransport(SelectedSemanticTransport):
    """Private canonical projection with a sealed original semantic association.

    No public factory selects this transport. The inherited native_session still
    refuses target execution. Original selected transport behavior stays exact.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._selected_claim_inputs = None
        self._selected_original_ledger = None
        self._selected_assessment = None
        self._selected_ledger_inputs = None
        self._selected_reuse_capture = None
        self._selected_reuse_inputs = None
        self._selected_supplement = None
        self._selected_supplement_preparation = None
        self._selected_revised_assessment = None
        self._selected_revised_inputs = None

    def _selected_original_preflight(self, **arguments):
        from . import selected_semantic_ledger
        self._selected_reuse_capture = None
        self._selected_reuse_inputs = None
        self._selected_supplement = None
        self._selected_supplement_preparation = None
        self._selected_revised_assessment = None
        self._selected_revised_inputs = None
        selected_semantic_ledger.bind(self, arguments.pop('ledger', None))
        return super()._selected_original_preflight(**arguments)

    def structural_admission(self, *, defaults=None, **arguments):
        original = state.raw_inputs(self.context)
        if type(self) is SelectedClaimTransport and any(arguments[name] != original[name]
                for name in ('configuration', 'invocation')):
            from . import selected_semantic_revision
            try:
                return selected_semantic_revision.prepare(self, arguments, defaults)
            except (BindingError, admission.AdmissionError, KeyError, TypeError, ValueError, OSError, RuntimeError):
                self._selected_supplement = self._selected_supplement_preparation = None
                self._selected_claim_inputs = self._selected_ledger_inputs = self._selected_reuse_inputs = None
                return {'preflight':'blocked','structural':'pending','semantic':None,
                    'error':{'path':'selected.answered_supplement','message':'original answered supplement preparation unavailable'}}
        return super().structural_admission(defaults=defaults, **arguments)

    def _restore_selected(self, key):
        if type(self) is SelectedClaimTransport and self._selected_supplement is not None:
            from . import selected_semantic_revision
            _, association = selected_semantic_revision._seal(self)
            expected = state.proposal_key(self.context['scope'], state.raw_inputs(self.context),
                association['proposal'], association['revision'])
            if key == expected:
                return selected_semantic_revision.restore(self, key)
        return super()._restore_selected(key)

    def _stage_selected_preparation(self, prepared):
        if type(self) is SelectedClaimTransport and self._selected_supplement is not None:
            from . import selected_semantic_revision
            return selected_semantic_revision.stage(self, prepared)
        return super()._stage_selected_preparation(prepared)

    def _bind_selected_preparation(self, report, target, config, role, record):
        if type(self) is SelectedClaimTransport and self._selected_supplement is not None:
            from . import selected_semantic_revision
            return selected_semantic_revision.binding(self, report, target, config, role, record)
        return super()._bind_selected_preparation(report, target, config, role, record)

    def validator_session(self, task):
        if type(self) is SelectedClaimTransport and self._selected_supplement is not None:
            from . import selected_semantic_revised
            _require(type(self._selected_revised_assessment) is selected_semantic_revised._CapturedRevisedAssessment,
                     'revised selected validator requires its separate Q2 input/result anchor')
        return super().validator_session(task)

    def answered_supplement_preparation(self):
        from . import selected_semantic_revision
        return selected_semantic_revision.observe(self)

    def _check_original_task(self, task, inputs):
        if type(self) is SelectedClaimTransport and 'original_revision_assessment' in inputs.get('input', {}):
            from . import selected_semantic_revised
            return selected_semantic_revised.check_inputs(self, task, inputs)
        if self._selected_original_ledger is None:
            return super()._check_original_task(task, inputs)
        from . import selected_semantic_ledger
        return selected_semantic_ledger.check_inputs(self, task, inputs)

    def _selected_before_send(self, session, report, binding, application_request):
        if type(self) is SelectedClaimTransport and session['purpose'] == 'validation' and self._selected_supplement is not None:
            from . import selected_semantic_revised
            selected_semantic_revised.before_send(self, session)
            super()._selected_before_send(session, report, binding, application_request)
            return selected_semantic_revised.before_send(self, session)
        from . import selected_semantic_ledger
        selected_semantic_ledger.before_send(self, session)
        return super()._selected_before_send(session, report, binding, application_request)

    def _original_ledger_inputs(self):
        from . import selected_semantic_ledger
        old = self._selected_ledger_inputs
        self._selected_ledger_inputs = None
        result = selected_semantic_ledger.observe(self)
        _require(old is None or old.content == result.content, 'original ledger proof changed')
        self._selected_ledger_inputs = result
        return result

    def _selected_specialization(self, admitted, *, inputs, entry):
        self._selected_claim_inputs = None
        self._selected_ledger_inputs = None
        self._selected_reuse_inputs = None
        self._selected_revised_inputs = None
        projection = super()._selected_specialization(admitted, inputs=inputs, entry=entry)
        if type(self) is SelectedClaimTransport and self._selected_supplement is not None:
            from . import selected_semantic_revised
            self._selected_revised_inputs = selected_semantic_revised.observe(self, admitted, projection)
            return projection
        if self._selected_original_ledger is not None:
            if admitted['assessment']['validator'] is None:
                from . import selected_semantic_reuse
                self._selected_reuse_inputs = selected_semantic_reuse.observe(self, admitted, projection)
                return projection
            from . import selected_semantic_ledger
            _require(admitted['assessment']['validator'] is not None and not admitted['reuse']['reused'],
                     'current reused or mixed ledger proof remains separate')
            self._selected_ledger_inputs = selected_semantic_ledger.observe(self, admitted, projection)
            return projection
        proof = _original_acceptance(self, admitted, projection)
        self._selected_claim_inputs = proof
        return projection

    def original_claim_inputs(self):
        _require(type(self) is SelectedClaimTransport and type(self._selected_claim_inputs) is SelectedClaimInputs,
                 'selected claim lacks its canonical original semantic projection')
        # Re-run the closed original observers; an old in-memory seal is never
        # currentness or permission to replace missing retained evidence.
        saved = self._selected_claim_inputs.document()
        self._selected_claim_inputs = None
        projection = super()._selected_specialization(saved['semantic']['admitted'],
            inputs=saved['workflow_projection']['inputs'], entry='workflows/main.yml')
        proof = _original_acceptance(self, saved['semantic']['admitted'], projection)
        _require(proof.content == admission.canonical(saved), 'selected original proof changed on reentry')
        self._selected_claim_inputs = proof
        return proof

    def original_reused_inputs(self):
        from . import selected_semantic_reuse
        old = self._selected_reuse_inputs
        self._selected_reuse_inputs = None
        result = selected_semantic_reuse.observe(self)
        _require(old is None or old.content == result.content, 'original reused proof changed')
        self._selected_reuse_inputs = result
        return result

    def original_revised_inputs(self):
        from . import selected_semantic_revised
        old = self._selected_revised_inputs
        result = selected_semantic_revised.observe(self)
        _require(old is None or old.content == result.content, 'original revised proof changed')
        return result
