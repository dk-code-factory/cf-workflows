"""Selected-source reconstruction on acquired bytes and narrow template read ports."""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import yaml

import tests.dk_pr_fix
from cf_workflows import admission, skill_installation
from prfix import selected_source as reader

# Exact acquired immutable recipe; its real raw/document pins are verified by
# selected_source._assets. No recipe validator, pin or reconstruction is mocked.
RECIPE = b"# Visible orchestration for supplied-skill occurrences (#16).\n# Preflight only instantiates these literal YAML fragments/paths. It does not\n# choose stages, define branches, discover graph edges or execute any workflow.\n# @@...@@ substitutes an admitted literal; $value retains its JSON type.\n# $each/$join expand bounded admitted lists; operations only set/append fields.\n# Keep forwarding complete when changing callers; tests verify the exact edges.\nschema_version: 1\nkind: supplied_skill_materialization\nrole:\n  name: supplied-@@definition@@\n  description: Perform one admitted supplied-skill task occurrence.\n  instructions: Perform this occurrence using only its admitted supplied skill. Follow the exact task assignment and report contract. Never publish, commit, launch provider processes or coordinate workflow stages. Use child agents only under the engine-admitted declaration. Preserve original finding and source IDs.\n  model:\n    $value: model\nforwarding:\n- document: workflows/alternatives-review.yml\n  calls:\n  - alternatives\n- document: workflows/asd-ste100.yml\n  calls:\n  - cleanup\n- document: workflows/batch.yml\n  calls:\n  - groups\n  - verify\n  - fix\n- document: workflows/ci-approve.yml\n  calls:\n  - approve\n- document: workflows/ci-pass.yml\n  calls:\n  - diagnose\n  - recovery\n  - repair\n  - publish\n- document: workflows/ci.yml\n  calls:\n  - observe\n- document: workflows/code-simplify.yml\n  calls:\n  - simplify\n- document: workflows/commit-message.yml\n  calls:\n  - drafting\n- document: workflows/commit-split.yml\n  calls:\n  - splitting\n- document: workflows/cycle.yml\n  calls:\n  - stages\n- document: workflows/decisions.yml\n  calls:\n  - decisions\n- document: workflows/description.yml\n  calls:\n  - drafting\n- document: workflows/feedback-address.yml\n  calls:\n  - feedback\n- document: workflows/feedback-read.yml\n  calls:\n  - feedback\n- document: workflows/feedback-reply.yml\n  calls:\n  - feedback\n- document: workflows/group.yml\n  calls:\n  - tasks\n- document: workflows/issue-alternatives.yml\n  calls:\n  - alternatives\n- document: workflows/issue.yml\n  calls:\n  - drafting\n- document: workflows/iter.yml\n  calls:\n  - fix\n  - review\n- document: workflows/main.yml\n  calls:\n  - cycles\n  - findings\n  - approve\n  - fork_ci\n  - merge\n- document: workflows/native.yml\n  calls: []\n- document: workflows/plain-english.yml\n  calls:\n  - cleanup\n- document: workflows/pr-alternatives.yml\n  calls:\n  - alternatives\n- document: workflows/pr-review-alternatives.yml\n  calls:\n  - alternatives\n- document: workflows/pr-split.yml\n  calls:\n  - splitting\n- document: workflows/publication-barrier.yml\n  calls:\n  - publish\n- document: workflows/publication.yml\n  calls:\n  - audience\n- document: workflows/publish.yml\n  calls:\n  - changes\n  - merge\n- document: workflows/reconciliation.yml\n  calls:\n  - refresh\n- document: workflows/responses.yml\n  calls:\n  - responder\n  - reply\n  - resolve\n- document: workflows/review-post.yml\n  calls:\n  - post\n- document: workflows/review.yml\n  calls:\n  - review\n- document: workflows/reviewers-run.yml\n  calls:\n  - reviewers\n- document: workflows/stage.yml\n  calls:\n  - tasks\n  - decisions\n  - publication\n  - responses\n  - ci\n  - ci_final\n- document: workflows/task.yml\n  calls:\n  - native\n  - checklist\n  - retry\noperations:\n- action: set\n  document: workflows/native.yml\n  path:\n  - jobs\n  - initial\n  - if\n  value:\n    $join:\n      separator: ''\n      items:\n      - '${{ inputs.mode == ''initial'' and '\n      - $join:\n          separator: ' and '\n          items:\n            $each:\n              source: occurrences\n              as: occurrence\n              value: inputs.task_input.task.id != '@@occurrence.id@@'\n      - ' }}'\n- for_each: occurrences\n  as: occurrence\n  operations:\n  - action: set\n    document: workflows/native.yml\n    path:\n    - jobs\n    - '@@occurrence.job@@'\n    value:\n      if: ${{ inputs.mode == 'initial' and inputs.task_input.task.id == '@@occurrence.id@@' }}\n      steps:\n      - id: task\n        uses: agent/run\n        with:\n          agent:\n            select: ${{ inputs.definition }}\n            definitions:\n              '@@occurrence.definition@@': '@@occurrence.role@@'\n          turns: ${{ inputs.turns }}\n          prompt: ${{ inputs.prompt }}\n          input: ${{ inputs.task_input }}\n          output:\n            format: json\n            repair-attempts: 0\n            schema: task-report\n          skill:\n            $value: occurrence.selection\n        continue-on-error: true\n      outputs:\n        agent: ${{ steps.task.outputs.agent }}\n        report: ${{ steps.task.outputs.structured }}\n        status: ${{ steps.task.status }}\n        error: ${{ steps.task.error }}\n        failure_class: ${{ steps.task.failure_class }}\n        unsafe_failure_class: ${{ steps.task.unsafe_failure_class }}\n        skill_binding: '@@occurrence.binding@@'\n  - action: append\n    document: workflows/native.yml\n    path:\n    - jobs\n    - accept\n    - needs\n    value: '@@occurrence.job@@'\n  - action: set\n    document: workflows/native.yml\n    path:\n    - jobs\n    - accept\n    - steps\n    - 0\n    - with\n    - payload\n    - results\n    - '@@occurrence.job@@'\n    value:\n      status: ${{ needs.@@occurrence.job@@.status }}\n      output: ${{ needs.@@occurrence.job@@.outputs }}\n- action: set\n  document: workflows/native.yml\n  path:\n  - jobs\n  - accept\n  - if\n  value:\n    $join:\n      separator: ''\n      items:\n      - ${{ needs.initial.status != 'failed' and needs.initial.status != 'needs_attention' and needs.retry.status != 'failed' and needs.retry.status != 'needs_attention' and needs.checklist.status != 'failed' and needs.checklist.status != 'needs_attention'\n      - $join:\n          separator: ''\n          items:\n            $each:\n              source: occurrences\n              as: occurrence\n              value: ' and needs.@@occurrence.job@@.status != ''failed'' and needs.@@occurrence.job@@.status != ''needs_attention'''\n      - ' }}'\n- for_each: forwarding\n  as: caller\n  operations:\n  - for_each: inputs\n    as: input\n    operations:\n    - action: set\n      document: '@@caller.document@@'\n      path:\n      - 'on'\n      - workflow_call\n      - inputs\n      - '@@input.name@@'\n      value:\n        type: skill\n        required: true\n  - action: set\n    document: '@@caller.document@@'\n    path:\n    - 'on'\n    - workflow_call\n    - inputs\n    - supplied_bindings\n    value:\n      type: object\n      required: true\n  - for_each: caller.calls\n    as: call\n    operations:\n    - for_each: inputs\n      as: input\n      operations:\n      - action: set\n        document: '@@caller.document@@'\n        path:\n        - jobs\n        - '@@call@@'\n        - with\n        - '@@input.name@@'\n        value: ${{ inputs.@@input.name@@ }}\n    - action: set\n      document: '@@caller.document@@'\n      path:\n      - jobs\n      - '@@call@@'\n      - with\n      - supplied_bindings\n      value: ${{ inputs.supplied_bindings }}\n- action: set\n  document: workflows/main.yml\n  path:\n  - jobs\n  - prepare\n  - with\n  - payload\n  - controls\n  - supplied_bindings\n  value: ${{ inputs.supplied_bindings }}\n"
INSTALL = Path('/unit/source')
SKILL_BYTES = {'SKILL.md': b'Inspect the exact source.\n', 'refs/rules.md': b'Preserve source identity.\n'}


def sha(raw): return hashlib.sha256(raw).hexdigest()


def close(files):
    files['closure.json'] = (0o644, reader._json({'files':
        {name:sha(raw) for name,(_,raw) in files.items() if name != 'closure.json'}}))


def source_values():
    """Real pure producer/consumer over a complete, minimal acquired graph."""
    recipe = yaml.safe_load(RECIPE)
    documents = {row['document']: {'on': {'workflow_call': {'inputs': {}}},
        'jobs': {call: {'with': {}} for call in row['calls']}} for row in recipe['forwarding']}
    documents['workflows/main.yml']['jobs']['prepare'] = {'with': {'payload': {'controls': {}}}}
    native = documents['workflows/native.yml']
    native['jobs'] = {'initial': {'if': "${{ inputs.mode == 'initial' }}", 'steps': [{'with': {'model': 'original'}}]},
        'retry': {'original': 'retry'}, 'checklist': {'original': 'checklist'},
        'accept': {'needs': ['initial','retry','checklist'], 'steps': [{'with': {'payload': {'results': {}}}}]}}
    native['step-definitions'] = {'retained-helper': {'step': {'protocol': 'action-v1'}}}
    documents['workflows/helper.yml'] = {'jobs': {'action': {'steps': [{'protocol': 'action-v1'}]}}}
    documents['skill-specialization.yaml'] = recipe
    source = {path: RECIPE if path == 'skill-specialization.yaml' else reader._json(doc)
              for path,doc in documents.items()}
    source['skill-graph.json'] = admission.canonical({path: {'sha256': sha(source[path]), 'document': doc}
                                                    for path,doc in documents.items()})
    source['plugin.yaml'] = b'name: unit-source\nresources:\n'
    source_files = {path:sha(raw) for path,raw in source.items()}
    source['closure.json'] = reader._json({'files': source_files})
    child = {'name': 'review', 'prompt': 'Inspect rules.', 'description': 'Inspect rules',
        'tools': ['Read'], 'resources': ['refs/rules.md'], 'model': 'inherit',
        'max_turns': 4, 'max_calls': 1, 'background': False}
    skill = {'id': 'lint-skill', 'name': 'Lint', 'entry': 'SKILL.md', 'root': 'external', 'path': 'lint',
        'files': {path:sha(raw) for path,raw in SKILL_BYTES.items()}, 'arguments': '',
        'resources': ['refs/rules.md'], 'children': [child], 'model': 'claude-sonnet-4-6'}
    skill['sha256'] = admission.digest(skill['files'])
    selection = {'input': 'skill', 'arguments': '', 'resources': ['refs/rules.md'],
        'evidence': {'invocation': 'required', 'children': ['review']},
        'children': [{**{key:child[key] for key in ('name','prompt','description','tools','resources','model')},
            'max-turns': child['max_turns'], 'max-calls': child['max_calls'], 'background': child['background']}]}
    binding = {'occurrence': 'review-1', 'adapter': 'review', 'definition': 'reviewer',
        'writes': False, 'publication': False, 'findings': 'independent_verification',
        'skills': [{key:skill[key] for key in ('id','name','entry','sha256','files','resources','arguments')}],
        'evidence': {'children': [child]}, 'selection': selection}
    binding['binding'] = admission.digest(binding)
    def read_graph(path):
        if path != INSTALL / 'skill-graph.json': raise AssertionError('unexpected graph read: ' + str(path))
        return source['skill-graph.json']
    def read_template(root, path, label):
        if root != INSTALL or path not in documents: raise AssertionError('unexpected template read: ' + path)
        return source[path]
    with patch.object(Path, 'read_bytes', new=read_graph), patch.object(admission, 'read_file', side_effect=read_template):
        assets, inputs, metadata, names, captured = skill_installation._materialization(
            [binding], {'lint-skill': skill}, {'review': {'kind': 'review'}}, INSTALL,
            source_files, {}, 'workflows/main.yml')
    assets.update({path:SKILL_BYTES[relative] for path,(_,relative,_) in captured.items()})
    assets['plugin.yaml'] = source['plugin.yaml'] + b'  - skill-inputs/\n  - specialization.json\n'
    manifest = {'schema_version':1, 'kind':'supplied_skill_specialization',
        'source_closure': admission.digest({'files':source_files}), 'entry':'workflows/main.yml',
        'bindings':metadata, 'source_files':source_files, 'assets':{path:sha(raw) for path,raw in assets.items()}}
    manifest['key'] = admission.digest({'source':manifest['source_closure'], 'admission':'a'*64,
        'entry':manifest['entry'], 'inputs':inputs, 'assets':manifest['assets']})
    for name,path in names.items(): inputs[name] = {'directory':'/unit/specialized/' + path}
    base = {path:(0o644,raw) for path,raw in {**source, **assets, 'specialization.json':admission.canonical(manifest)}.items()}
    close(base)
    contract = {'version':1, 'kind':'cf-selected-source-contract-v1', 'execution_authority':'none',
        'admission_digest':'a'*64, 'specialization':manifest,
        'source_files':{path:sha(raw) for path,raw in source.items()},
        'specialized_files':{path:{'mode':mode,'sha256':sha(raw)} for path,(mode,raw) in base.items()},
        'sessions':{'occurrences':[binding], 'with_skills':['review-1'], 'verification':{
            'occurrence':'finding_verification','definition':'verifier','skills':[],
            'controls':{'skill_tool':False,'agent_tool':False,'agent_types':[]},'sources':['review-1']}},
        'inputs':inputs, 'resolved_skills':{'lint-skill':skill}}
    contract['anchor'] = admission.digest(contract)
    files = copy.deepcopy(base)
    for path,raw in source.items():
        if base[path][1] != raw: files[reader.ORIGINALS+'source/'+path] = (0o644,raw)
    for path in ('closure.json','workflows/helper.yml'):
        files[reader.ORIGINALS+'specialized/'+path] = base[path]
    for path in ('workflows/helper.yml','workflows/native.yml'):
        document = json.loads(base[path][1])
        step = document['jobs']['action']['steps'][0] if path.endswith('helper.yml') else document['step-definitions']['retained-helper']['step']
        step['caller-deadline'] = 'original-context-v1'
        files[path] = (0o644,reader._json(document))
    files[reader.CONTRACT] = (0o644,admission.canonical(contract))
    close(files)
    return files


class SelectedSourceRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('selected source rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)

    def test_rehashed_source_graph_binding_and_deadline_injuries_refuse(self):
        files=source_values()
        original=copy.deepcopy(files)
        _,selected=reader.validate(files)
        self.assertEqual(files,original)
        self.assertEqual(len(selected),1)
        self.assertEqual(selected[0]['selection']['evidence']['children'],['review'])
        for injury in ('child','sibling','metadata','definition','source','deadline','foreign'):
            changed=copy.deepcopy(files)
            contract=json.loads(changed[reader.CONTRACT][1])
            if injury in ('child','metadata'):
                if injury=='child':
                    contract['sessions']['occurrences'][0]['evidence']['children']=[]
                    binding=contract['sessions']['occurrences'][0]
                    binding['selection']['resources']=[]
                    binding['binding']=admission.digest({k:v for k,v in binding.items() if k!='binding'})
                else:contract['inputs']['supplied_bindings']={}
                contract['anchor']=admission.digest({k:v for k,v in contract.items() if k!='anchor'})
                changed[reader.CONTRACT]=(0o644,admission.canonical(contract))
            elif injury in ('sibling','deadline'):
                native=json.loads(changed['workflows/native.yml'][1])
                if injury=='sibling':native['jobs']['initial']['steps'][0]['with']['model']='foreign'
                else:del native['step-definitions']['retained-helper']['step']['caller-deadline']
                changed['workflows/native.yml']=(0o644,reader._json(native))
            elif injury=='definition':
                path=next(path for path in changed if path.startswith('workflows/agents/supplied_'))
                changed[path]=(changed[path][0],changed[path][1]+b'\n')
            elif injury=='source':
                path=next(path for path in changed if path.startswith(reader.ORIGINALS+'source/'))
                changed[path]=(0o644,changed[path][1]+b'\n')
            else:changed['foreign.json']=(0o644,b'{}')
            close(changed)
            with self.subTest(injury=injury),self.assertRaises((ValueError,KeyError)):
                reader.validate(changed)
