"""Synthetic app-server stage responses; real engine sessions validate them."""
import json
CHANGES = "Route the value through the shared helper."
RUBRIC = {'id': 'fix', 'scope': 'Value handling', 'work_type': 'small_fix', 'rationale': 'A focused fix.',
          'evidence': ['git:AGENTS.md'], 'weights': {'correctness': 70, 'low_loc': 30},
          'anchors': {name: {'0': 'Fails.', '50': 'Partial.', '100': 'Complete.'} for name in ('correctness', 'low_loc')}}


def assessment(task):
    return {'purpose': 'Bound the value.', 'scope': 'code.py', 'work_type': 'small_fix', 'rationale': 'Small.',
            'mandatory_constraints': ['Keep the module API.'], 'evidence': ['git:AGENTS.md:1'], 'rubrics': [RUBRIC]}


def inventory(task):
    if task['scope'] == 'whole-problem':
        return {'coverage': 'The whole problem of issue 27.', 'evidence': ['issue:27'],
                'decisions': [{'id': 'whole', 'origin': 'whole_problem', 'scope': 'code.py', 'rubric': 'fix',
                               'decision': 'How to bound the value.', 'questionable': True, 'reason': 'Open.',
                               'evidence': ['issue:27']}]}
    return {'coverage': {'introduced': 'Every changed file.', 'inherited': 'The repository rules.'},
            'evidence': ['git:code.py'],
            'decisions': [{'id': 'value', 'origin': 'introduced', 'scope': 'code.py', 'rubric': 'fix',
                           'decision': 'An inline constant.', 'questionable': True, 'reason': 'No bound.',
                           'evidence': ['git:code.py:1']},
                          {'id': 'rules', 'origin': 'inherited', 'scope': 'AGENTS.md', 'rubric': 'fix',
                           'decision': 'Imperative commit subjects.', 'questionable': False, 'reason': 'Fine.',
                           'evidence': ['git:AGENTS.md']}]}


def comparison(task, ratings=None):
    ratings = ratings or {'pr': 50, 'smallest': 90, 'alternative': 60}
    kinds = ('pr', 'smallest', 'alternative')
    solutions = [{'id': kind, 'kind': kind, 'approach': f'The {kind} approach.', 'pros': ['Clear.'], 'cons': [],
                  'handled_edges': ['zero'], 'unhandled_edges': [], 'evidence': ['git:code.py'],
                  'complexity': 20, 'intrusiveness': 10, 'feasible': True, 'feasibility_reason': 'Fits.',
                  'material_doubts': [], 'recommended': kind == 'smallest', 'recommendation_reason': 'Lead.',
                  'production_loc': {'min': 1, 'expected': 2, 'max': 4, 'reason': 'Estimate.'},
                  'ratings': {'correctness': ratings[kind], 'low_loc': ratings[kind]},
                  'rating_evidence': {'correctness': 'Read.', 'low_loc': 'Counted.'}} for kind in kinds]
    return {'rubric': 'fix', 'target_revision': task['context']['pins']['target'],
            'alternative_coverage': 'Materially distinct approaches.', 'evidence': ['git:code.py'],
            'solutions': solutions}


def auto(task, choice='smallest'):
    ids = [item['id'] for item in task['context']['comparison']['solutions']]
    return {'mode': 'auto', 'choice': choice, 'confident': True, 'sensitivity': 'Low.', 'evidence': ['git:code.py'],
            'reason': 'Clear lead.', 'rejection_reasons': {i: 'Lower total.' for i in ids if i != choice}}


def manual(task):
    answer = task['context']['user_choice']
    ids = [item['id'] for item in task['context']['comparison']['solutions']]
    return {'mode': 'manual', 'choice': answer['value'], 'user_source': answer['answer_id'],
            'reason': 'The user chose it.', 'evidence': [answer['answer_id']],
            'rejection_reasons': {i: 'Not chosen.' for i in ids if i != answer['value']}}


def interactions(task):
    return {'compatible': True, 'reason': 'The selections combine.', 'evidence': ['git:code.py']}


def current(value):
    def build(task):
        result = {'alignment': value, 'reason': 'Judged against the pinned head.', 'evidence': ['git:code.py']}
        if value == 'mismatch':
            result['required_changes'] = CHANGES
        return result
    return build


def verified(task):
    return {'disposition': 'confirmed', 'reason': 'Independently checked.', 'evidence': ['git:code.py'],
            'required_changes': CHANGES}


SCRIPT = {'assessment': assessment, 'inventory': inventory, 'comparison': comparison, 'selection': auto,
          'interactions': interactions, 'alignment': current('aligned'), 'verification': verified}


def report(task, workspace):
    assert task['scope'] == 'whole-problem'
    assert task['mode'] in SCRIPT
    value = SCRIPT[task['mode']](task)
    if task['mode'] == 'comparison':
        value['solutions'] = [s for s in value['solutions'] if s['kind'] != 'pr']
    return {'stage': task['mode'], 'result': json.dumps(value)}
