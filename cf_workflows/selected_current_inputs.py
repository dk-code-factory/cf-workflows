"""Canonical fixed-current initial selected proof; no claim or target authority."""
import copy
from dataclasses import dataclass

from . import admission, derived_package, installed_selected_state as state
from .installed_selected_semantics import SelectedSemanticTransport, current_selected_binding, _require
from .selected_claim_inputs import _original_acceptance_data

_SEAL = object()


@dataclass(frozen=True, init=False)
class CurrentInitialSelectedInputs:
    content: bytes

    def __init__(self, value, *, _seal=None):
        _require(_seal is _SEAL, 'current initial inputs require their canonical original producer')
        object.__setattr__(self, 'content', admission.canonical(value))

    def document(self):
        return admission.load_json(self.content)


def _original(transport, admitted, projection):
    _require(type(transport) is CurrentInitialSelectedTransport and not transport.inspect_only,
             'current initial proof requires its exact original transport')
    record = transport._selected_record
    _require(record is not None and record['revision'] is None and admitted['clarifications'] == [],
             'current initial proof cannot reuse an answered or revised proposal')
    derived_package._current_selected_plan(transport._selected_prepared['prepared'])
    value = _original_acceptance_data(transport, admitted, projection)
    _require(value['revision'] is None and value['semantic']['answered_gates'] == [],
             'current initial proof has noninitial original gate evidence')
    value['kind'] = 'cf-selected-current-original-inputs-v1'
    value['key'] = admission.digest({key: item for key, item in value.items() if key != 'key'})
    _require(len(admission.canonical(value)) <= 1 << 20, 'current initial proof exceeds original bound')
    return CurrentInitialSelectedInputs(value, _seal=_SEAL)


class CurrentInitialSelectedTransport(SelectedSemanticTransport):
    """Actual current compiler/facts/journal path, with no public factory or target start."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._current_initial_inputs = None

    def _exact(self):
        _require(type(self) is CurrentInitialSelectedTransport and not self.inspect_only,
                 'current initial producer requires its exact original transport')

    def structural_admission(self, *, defaults=None, **arguments):
        self._current_initial_inputs = None
        self._exact()
        original = state.raw_inputs(self.context)
        _require(defaults is None and all(arguments[name] == original[name] for name in
                 ('request', 'configuration', 'invocation', 'deployment')),
                 'current initial producer requires its original unrevised inputs')
        return super().structural_admission(defaults=defaults, **arguments)

    def _prepare_selected_initial(self, arguments, defaults):
        self._exact()
        captured = admission._prepare_current_selected_with_facts(
            **arguments, defaults=defaults, read_asset=self.read_asset)
        derived_package._current_selected_plan(captured['prepared'])
        return captured

    def _stage_selected_preparation(self, prepared):
        self._exact()
        return derived_package.stage_current_selected(self, prepared, self.roots)

    def _bind_selected_preparation(self, report, target, config, role, record):
        self._exact()
        return current_selected_binding(report, target=target, config=config, selected_role=role, _prepared=record)

    def _restore_selected(self, key):
        self._exact()
        value, record, target, bundle, refs = state.load(
            self.retained_root, key, self.context['scope'], state.raw_inputs(self.context))
        _require(value['revision'] is None, 'current initial restoration cannot admit revisions')
        proof, bindings, result = state.current_structure(self.retained_root, value, record, target, bundle)
        return self._install_selected_preparation(value, record, target, refs, proof, bindings, result)

    def _selected_specialization(self, admitted, *, inputs, entry):
        self._current_initial_inputs = None
        self._exact()
        projection = super()._selected_specialization(admitted, inputs=inputs, entry=entry)
        proof = _original(self, admitted, projection)
        self._current_initial_inputs = proof
        return projection

    def current_initial_inputs(self):
        self._exact()
        _require(type(self._current_initial_inputs) is CurrentInitialSelectedInputs,
                 'current initial producer lacks its canonical semantic projection')
        saved = self._current_initial_inputs.document()
        self._current_initial_inputs = None
        projection = super()._selected_specialization(saved['semantic']['admitted'],
            inputs=saved['workflow_projection']['inputs'], entry='workflows/main.yml')
        proof = _original(self, saved['semantic']['admitted'], projection)
        _require(proof.content == admission.canonical(saved), 'current original proof changed on reentry')
        self._current_initial_inputs = proof
        return proof
