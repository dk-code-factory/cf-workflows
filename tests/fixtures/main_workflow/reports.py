"""Deterministic native reports, validated against real helper acceptance."""
import hashlib
import json


def report(assignment, workspace):
    source = workspace / 'AGENTS.md'
    deliverables = {}
    if assignment['task']['kind'] == 'decisions':
        deliverables['decisions'] = {'summary': 'No conflicting decisions in fixture sources.',
            'decisions': [], 'contradictions': [], 'questions': [],
            'language_review': {'passes': 1, 'changed': [False], 'ambiguities': []}}
    if assignment['task']['kind'] == 'reply':
        deliverables['feedback'] = {'assessments': [], 'replies': []}
    if 'drafting' in assignment:
        context = assignment['drafting']
        assert context['entry'] == 'dk-pr-description'
        deliverables['draft'] = {'title': 'Set fixture value to 2',
            'body': '## Issue\n\nThe fixture value was stale.\n\n## Fix\n\nSet the fixture value to 2.\n',
            'template': None, 'omitted': [], 'claims': [{'text': 'The fixture value changes to 2.',
                'sources': ['diff']}], 'questions': [], 'summary': 'Drafted from the fixture diff.'}
    return {'complete': True, 'checklist': [{'id': item['id'], 'status': 'completed',
            'evidence': ['source']} for item in assignment['task']['checklist']],
        'findings': [], 'evidence': [{'id': 'source', 'path': 'AGENTS.md',
            'sha256': hashlib.sha256(source.read_bytes()).hexdigest()}], 'blockers': [],
        'dispositions': [], 'changes': [], 'commit_message': None, 'operations': [],
        'audience': None, 'deliverables': json.dumps(deliverables)}

