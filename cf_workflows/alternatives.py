"""Installed workflow entry metadata, admission and input validation."""
from . import persistence
from pathlib import Path
import types

from . import admission, alignment, configuration, entries, helper_sources
from .admission import require
from .configuration import entry_options as configuration_entry_options

_MODULE = Path(__file__).resolve()
_ROOT = (_MODULE.parents[2] if _MODULE.parent.parent.name == 'host' else _MODULE.parent / 'workflows/dk-pr-fix')
_SOURCE = _ROOT / 'workflows/helpers/prfix/alternatives.py'


def _procedure():
    # Compiled in memory over the library's alignment records: no bytecode lands in the installed closure.
    module = types.ModuleType('_cf_workflows_alternatives_procedure')
    module.__file__ = str(_SOURCE)
    module._PERSISTENCE = persistence
    module._RECORDS = alignment._R
    exec(compile(helper_sources.read('alternatives', _ROOT), str(_SOURCE), 'exec'), module.__dict__)
    return module


_H = _procedure()
(cited, scores, check_assessment, check_inventory, check_comparison, check_selection, check_interactions,
 check_current, Unqualified, StageError) = (
    _H.cited, _H.scores, _H.check_assessment, _H.check_inventory, _H.check_comparison, _H.check_selection,
    _H.check_interactions, _H.check_current, _H.Unqualified, _H.StageError)
# Non-default prompt options are custom input: the shared semantic admission validates them.
PROMPT_OPTIONS = (('assessment_prompt', 'assessment'), ('scoring.profile_selection_prompt', 'assessment'),
                  ('scoring.custom_prompt', 'assessment'), ('evaluation_prompt', 'additional'),
                  ('selection.prompt', 'selection'))


def _value(options, dotted):
    for part in dotted.split('.'):
        options = options[part]
    return options


def option_prompts(name, options, adapter, saved=()):
    """Invocation prompts for non-default prompt options; defaults are bundled control text."""
    values = {key: value['value'] for key, value in entries.check_options(name, options, saved).items()}
    defaults = entries.ALTERNATIVES_OPTIONS
    prompts = []
    for dotted, slot in PROMPT_OPTIONS:
        value = _value(values, dotted)
        if value != _value(defaults, dotted) and value not in (None, ''):
            prompts.append({'id': 'option.' + dotted, 'slot': slot, 'target': adapter, 'text': value})
    require(values['scoring']['profile'] != 'custom' or values['scoring']['custom_prompt'] is not None,
            'options.scoring.custom_prompt', 'a custom scoring profile requires its prompt')
    return values, prompts


def saved_options(configuration, delegate, request):
    """The delegate's applicable saved option layers (cf_workflows.configuration.entry_options)."""
    if configuration is None:
        return []
    return configuration_entry_options(configuration, delegate, admission.resolve_request(request))
