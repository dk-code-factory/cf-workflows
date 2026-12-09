"""Original-main control expansion over literal source and acquired capsule reads."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import yaml

import tests.dk_pr_fix
from prfix import ordinary_main_controls as main, ordinary_inputs, runtime_controls as rc
from tests.test_ordinary_capsule_rules import capsule_values

# Exact acquired authored source: both fixed byte and declaration pins run real.
MAIN = b'# Adapted from Agent Workflow examples/pr-fix (MIT); see ../LICENSE and ../../../../baselines/dk-pr-fix-closure.json.\n# Checked-in orchestration; helper calls retain separate operation boundaries.\nname: cf-workflows:dk-pr-fix\n\'on\':\n  workflow_call:\n    inputs:\n      request:\n        # State-namespace path of the staged private request: requests/<sha256>.json.\n        type: string\n        required: true\n      assignment_contract:\n        # Explicit model-delivery protocol choice; grants no execution authority.\n        type: string\n        default: legacy\n      tasks:\n        type: array\n        default:\n        - read-feedback\n        - reconcile-decisions\n        - address-feedback\n        - stage: publication\n        - stage: responses\n        - assess-scope\n        - describe-pr\n        - stage: reviews\n        - stage: publication\n      finalizers:\n        type: array\n        default:\n        - inspect-commits\n        - sync-guidance\n        - stage: responses\n        - stage: ci\n      reviewers:\n        type: array\n        default:\n        - review\n      adapters:\n        type: object\n        default:\n          read-feedback:\n            kind: inspection\n            writes: false\n            assignment: Capture all actionable inline threads, review bodies and general comments; preserve source\n              identities and obligations.\n            definition: leaf\n          reconcile-decisions:\n            kind: decisions\n            writes: false\n            assignment: Reconcile settled decisions from original sources, exact request and repository guidance;\n              do not invent user authority.\n            definition: leaf\n          address-feedback:\n            kind: fix\n            writes: true\n            assignment: Verify actionable feedback and implement focused changes. Account for original findings\n              and every changed file; preserve unrelated work.\n            definition: leaf\n          assess-scope:\n            kind: scope\n            writes: false\n            assignment: Assess the complete diff against the selected size/scope policies; report concrete boundaries\n              and ownership evidence. Splitting publication requires separately supplied explicit authority.\n            definition: leaf\n          describe-pr:\n            kind: description\n            writes: false\n            assignment: Prepare a repository-native PR title and description from the actual final diff and accepted\n              issue; propose exact authorized publication operations only.\n            definition: leaf\n          inspect-commits:\n            kind: cleanup\n            writes: false\n            assignment: Inspect the entire commit series against selected commit policy and final tree. Report blockers\n              and exact justified history proposals; do not rewrite Git directly.\n            definition: leaf\n          sync-guidance:\n            kind: synchronization\n            writes: true\n            assignment: Synchronize governing repository content only where the exact original request and selected\n              policy require changes; account for every changed path.\n            definition: leaf\n          reply-feedback:\n            kind: reply\n            writes: false\n            assignment: "Assess every feedback source against the published changes: quote each request, its addressee, implementation disposition and response disposition. Draft one exact reply for each source that needs an answer. Do not publish. Reply prompt: Keep replies concise. When it is simply fixed, reply with \\"Addressed\\", \\"Agreed, fixed\\", \\"Done\\", or similar. Use your judgment about whether more detail is necessary; stay concise when you add it. Never mention the fixing commit\'s ID or link to that commit. When referencing code, use a GitHub permalink pinned to a full commit SHA with line anchors, never a branch URL or branch-relative reference. Keep internal workflow details private."\n            definition: leaf\n          review:\n            kind: review\n            definition: reviewer\n            writes: false\n            assignment: Review the actual changes against the originating issue, documented repository standards\n              and accepted user scope. Return supported actionable findings or an evidenced no-findings report.\n            checklist:\n            - id: assignment\n              text: Inspect the actual diff and originating requirements.\n            - id: evidence\n              text: Verify source evidence and every concrete finding.\n            - id: scope\n              text: Account for repository rules, changed tests and unresolved checks.\n            resources: []\n            history: false\n            head_sensitive: false\n            cacheable: true\n      limits:\n        type: object\n        default:\n          review_cycles: 5\n          retries_per_task: 1\n          ci_repairs_per_cycle: 5\n          ci_reruns_per_head: 3\n          max_parallel_reviewers: 0\n      permissions:\n        type: object\n        default:\n          push_commits: false\n          rewrite_commits: false\n          edit_pr: false\n          reply_to_feedback: false\n          resolve_threads: false\n          create_draft_prs: false\n          request_review: false\n          post_findings: false\n          rerun_ci: false\n          approve_pr: false\n          approve_fork_ci: false\n          merge: false\n          create_issue: false\n          edit_issue: false\n      ci:\n        type: object\n        default:\n          timeout_seconds: 1800\n      merge_method:\n        type: string\n        default: merge\n      accounts:\n        type: array\n        default: []\n      settings:\n        type: object\n        default: {}\n      resources:\n        type: array\n        default: []\n      turns:\n        type: number\n        default: 8\n      prompts:\n        # Semantically accepted custom prompts and preferences: {id, slot, target, text[, scope]}\n        # (cf_workflows.semantic; docs/semantic.md#installed-workflow). Empty without custom inputs.\n        type: array\n        default: []\n      policy:\n        # Semantically accepted free-text {requirements, prohibitions}; empty without them.\n        type: object\n        default: {}\n      mode:\n        # fix maintains the PR; review is incoming review (workflows/review.yml).\n        type: string\n        default: fix\n      validation_commands:\n        # Argument arrays an address-feedback session runs in the checkout besides its relevant\n        # checks (dk-pr-feedback-address\'s additional_validation_commands; workflows/feedback-address.yml).\n        type: array\n        default: []\n      entry:\n        # A direct publication entry (workflows/publish.yml, review-post.yml), reviewer\n        # entry (reviewers-run.yml, code-simplify.yml), drafting entry (description.yml,\n        # commit-message.yml, issue.yml), splitting entry (commit-split.yml, pr-split.yml)\n        # or CI entry (ci.yml, ci-approve.yml) whose preset prepare enforces; empty for\n        # dk-pr-fix and dk-pr-review.\n        type: string\n        default: \'\'\n    secrets:\n      github_token:\n        required: true\n    outputs:\n      complete:\n        value: ${{ jobs.completion.outputs.result.complete }}\n      ready:\n        value: ${{ jobs.completion.outputs.result.ready }}\n      provisional:\n        value: ${{ jobs.completion.outputs.result.provisional.provisional }}\n      clean_review:\n        value: ${{ jobs.completion.outputs.result.clean_review }}\n      repository_drafting:\n        value: ${{ jobs.completion.outputs.result.repository_drafting }}\njobs:\n  request:\n    uses: workflows/helper.yml\n    with:\n      operation: snapshot_request\n      payload:\n        request: ${{ inputs.request }}\n        entry: ${{ inputs.entry }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n  prepare:\n    uses: workflows/helper.yml\n    with:\n      operation: prepare\n      payload:\n        snapshot: ${{ needs.request.outputs.result.snapshot }}\n        controls:\n          assignment_contract: ${{ inputs.assignment_contract }}\n          tasks: ${{ inputs.tasks }}\n          finalizers: ${{ inputs.finalizers }}\n          reviewers: ${{ inputs.reviewers }}\n          adapters: ${{ inputs.adapters }}\n          limits: ${{ inputs.limits }}\n          permissions: ${{ inputs.permissions }}\n          ci: ${{ inputs.ci }}\n          merge_method: ${{ inputs.merge_method }}\n          accounts: ${{ inputs.accounts }}\n          settings: ${{ inputs.settings }}\n          resources: ${{ inputs.resources }}\n          turns: ${{ inputs.turns }}\n          prompts: ${{ inputs.prompts }}\n          policy: ${{ inputs.policy }}\n          mode: ${{ inputs.mode }}\n          validation_commands: ${{ inputs.validation_commands }}\n          entry: ${{ inputs.entry }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - request\n  alignment_gate:\n    # Current alignment (#23): read-only, before any review stage. Retained\n    # alternatives analysis of this PR that does not release review at the\n    # analyzed revision keeps the review partial and the run unready (coverage\n    # re-reads it each cycle); it never starts or repeats an architectural\n    # stage. An unreadable or foreign record stops the run here.\n    uses: workflows/helper.yml\n    with:\n      operation: alignment_gate\n      payload:\n        plan: ${{ needs.prepare.outputs.result.plan }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs: prepare\n    if: ${{ needs.prepare.status != \'failed\' and needs.prepare.status != \'needs_attention\' and needs.prepare.status\n      != \'canceled\' }}\n  cycles:\n    uses: workflows/cycle.yml\n    with:\n      plan: ${{ needs.prepare.outputs.result.plan }}\n      stages: ${{ needs.prepare.outputs.result.stages }}\n      cycle: ${{ iteration.number }}\n      repairs: ${{ needs.prepare.outputs.result.limits.ci_repairs_per_cycle }}\n      turns: ${{ inputs.turns }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - alignment_gate\n    if: ${{ needs.alignment_gate.status == \'succeeded\' }}\n    repeat:\n      max-attempts: ${{ needs.prepare.outputs.result.limits.review_cycles }}\n      until: ${{ iteration.outputs.settled }}\n  findings:\n    # Incoming review: independently verified findings, published once as inline\n    # comments and body findings. Partial coverage only comments (findings.py).\n    uses: workflows/publication-barrier.yml\n    with:\n      plan: ${{ needs.prepare.outputs.result.plan }}\n      selector: findings\n      turns: ${{ inputs.turns }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - cycles\n    if: ${{ needs.prepare.outputs.result.findings_authorized and needs.cycles.status != \'canceled\' }}\n  approval_proposal:\n    # Incoming review: a separately authorized approval of the exact head once the\n    # review is complete and clean; never implied by findings or merge.\n    uses: workflows/helper.yml\n    with:\n      operation: approval_proposal\n      payload:\n        plan: ${{ needs.prepare.outputs.result.plan }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - cycles\n    if: ${{ needs.prepare.outputs.result.approval_authorized and needs.cycles.status != \'canceled\' }}\n  approve:\n    uses: workflows/publication.yml\n    with:\n      plan: ${{ needs.prepare.outputs.result.plan }}\n      proposal: ${{ needs.approval_proposal.outputs.result.proposal }}\n      turns: ${{ inputs.turns }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - approval_proposal\n    if: ${{ needs.prepare.outputs.result.approval_authorized and needs.approval_proposal.outputs.result.invoke }}\n  fork_ci:\n    # Incoming review: separately authorized fork workflow approvals (#35), one\n    # exact intent per eligible run attempt once the review and its finding\n    # publication settle; never implied by findings, approval or merge.\n    uses: workflows/publication-barrier.yml\n    with:\n      plan: ${{ needs.prepare.outputs.result.plan }}\n      selector: fork_ci\n      turns: ${{ inputs.turns }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - cycles\n    - findings\n    if: ${{ needs.prepare.outputs.result.fork_ci_authorized and needs.cycles.status != \'canceled\' and needs.findings.status\n      != \'failed\' and needs.findings.status != \'needs_attention\' and needs.findings.status != \'canceled\' }}\n  completion:\n    uses: workflows/helper.yml\n    with:\n      operation: completion\n      payload:\n        plan: ${{ needs.prepare.outputs.result.plan }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - cycles\n  merge_ci:\n    # Standalone-to-merge bridge (#35): after a complete, clean and verified review\n    # and any separately authorized fork approvals settle, wait for exact-head CI\n    # within that head\'s retained window. A timeout fails this job, so the merge\n    # is skipped; an unclean review never waits.\n    uses: workflows/ci-poll.yml\n    with:\n      plan: ${{ needs.prepare.outputs.result.plan }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - completion\n    - fork_ci\n    if: ${{ needs.prepare.outputs.result.merge_authorized and needs.completion.outputs.result.complete and needs.completion.outputs.result.clean_review\n      and needs.completion.outputs.result.verified and needs.fork_ci.status != \'failed\' and needs.fork_ci.status != \'needs_attention\'\n      and needs.fork_ci.status != \'canceled\' }}\n    repeat:\n      max-attempts: 100\n      until: ${{ iteration.outputs.settled }}\n  merge_readiness:\n    # Fresh readiness after the bridge; merge never relies on the earlier completion.\n    uses: workflows/helper.yml\n    with:\n      operation: completion\n      payload:\n        plan: ${{ needs.prepare.outputs.result.plan }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - merge_ci\n    if: ${{ needs.prepare.outputs.result.merge_authorized and needs.merge_ci.status == \'succeeded\' }}\n  merge_proposal:\n    uses: workflows/helper.yml\n    with:\n      operation: merge_proposal\n      payload:\n        plan: ${{ needs.prepare.outputs.result.plan }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - merge_readiness\n    if: ${{ needs.prepare.outputs.result.merge_authorized and needs.merge_readiness.outputs.result.ready }}\n  merge:\n    uses: workflows/publication.yml\n    with:\n      plan: ${{ needs.prepare.outputs.result.plan }}\n      proposal: ${{ needs.merge_proposal.outputs.result.proposal }}\n      turns: ${{ inputs.turns }}\n    secrets:\n      github_token: ${{ secrets.github_token }}\n    needs:\n    - prepare\n    - merge_proposal\n    if: ${{ needs.prepare.outputs.result.merge_authorized and needs.merge_proposal.outputs.result.invoke }}\n'
ACTIONS = Path('/unit/actions')


def values():
    request={'pr':'https://github.com/owner/repo/pull/7','instructions':'Inspect original controls.'}
    controls={'tasks':[], 'finalizers':[], 'reviewers':[
        {'task':'review','agent':{'reasoning_effort':'high'}},
        {'task':'review','agent':{'model':'gpt-5.4-mini','reasoning_effort':'low'}},'review'],
        'adapters':{},'limits':{},'permissions':{},'ci':{},'merge_method':'merge','accounts':[],
        'settings':{},'resources':[],'turns':8}
    capsule={'request':request,'controls':controls,'request_reference':'requests/'+main.digest(request)+'.json'}
    files={'workflows/main.yml':(0o644,MAIN),'skill-graph.json':(0o644,rc.go_json({'workflows/main.yml':{
        'sha256':hashlib.sha256(MAIN).hexdigest(),'document':yaml.safe_load(MAIN)}}))}
    return files,capsule


class OrdinaryMainControlRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('ordinary main control attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)
        self.now=100
        clock=patch.object(rc,'time',SimpleNamespace(monotonic=lambda:self.now,monotonic_ns=lambda:int(self.now*1e9)))
        clock.start();self.addCleanup(clock.stop)

    def read(self,files,capsule,controls):
        _,original=capsule_values()
        before=rc.strict_json(original.before_json)
        capsule=copy.deepcopy(capsule)
        capsule['provenance']={key:before['provenance'][key] for key in ordinary_inputs._PROVENANCE}
        capsule['input_identity']=main.digest({'request':capsule['request'],'controls':capsule['controls']})
        proof={'source':'already authenticated'}
        def rpc(descriptor,query,end):
            self.assertEqual(end,original.port._inspection_deadline(2,require_caller=True))
            return copy.deepcopy(proof if query['operation']=='get_current_source_closure_v1' else before)
        # Source decoding/capsule acquisition are read ports. The current-owner,
        # input identity, exact rendered-control comparison, expand and finish
        # rules execute on the original production path.
        with patch.object(rc,'_rpc',side_effect=rpc), \
             patch.object(ordinary_inputs.native_controls,'_files',return_value={}), \
             patch.object(ordinary_inputs.retained_source,'_decode_owned',return_value=({},{})), \
             patch.object(ordinary_inputs,'validate',return_value=(files,capsule)):
            return ordinary_inputs.preparation_original_main(original.port,capsule['request'],controls,_actions_root=ACTIONS)

    def test_actual_payload_missing_extra_value_and_source_declaration_injuries_refuse(self):
        files,capsule=values();expected=main.expand(files,capsule)
        context=self.read(files,capsule,expected)
        self.assertEqual(context.compiler_inputs(),(capsule['request'],expected))
        for injury in ('missing','extra','mode','contract','entry','commands','prompts','turns','low-model','sibling'):
            controls=copy.deepcopy(expected)
            if injury=='missing':del controls['policy']
            elif injury=='extra':controls['foreign']=[]
            elif injury=='mode':controls['mode']='review'
            elif injury=='contract':controls['assignment_contract']='foreign'
            elif injury=='entry':controls['entry']='dk-pr-review'
            elif injury=='commands':controls['validation_commands']=[['false']]
            elif injury=='prompts':controls['prompts']=[{'text':'foreign'}]
            elif injury=='turns':controls['turns']=True
            elif injury=='low-model':controls['reviewers'][1]['agent']['model']='foreign'
            else:controls['reviewers'][2]={'task':'review','agent':{'reasoning_effort':'low'}}
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):self.read(files,capsule,controls)

    def test_source_declaration_pins_reject_byte_graph_default_type_and_forwarding_injuries(self):
        files,capsule=values();self.assertEqual(main.expand(files,capsule)['assignment_contract'],'legacy')
        for injury in ('bytes','graph-sha','default','type','forwarding','snapshot','secret','need','schema','request'):
            changed=copy.deepcopy(files);graph=rc.strict_json(changed['skill-graph.json'][1])
            doc=graph['workflows/main.yml']['document']
            if injury=='bytes':changed['workflows/main.yml']=(0o644,changed['workflows/main.yml'][1]+b'\n')
            elif injury=='graph-sha':graph['workflows/main.yml']['sha256']='0'*64
            elif injury=='default':doc['on']['workflow_call']['inputs']['mode']['default']='review'
            elif injury=='type':doc['on']['workflow_call']['inputs']['turns']['type']='boolean'
            elif injury=='forwarding':doc['jobs']['prepare']['with']['payload']['controls']['turns']='${{ inputs.accounts }}'
            elif injury=='snapshot':doc['jobs']['prepare']['with']['payload']['snapshot']='foreign'
            elif injury=='secret':doc['jobs']['prepare']['secrets']['github_token']='foreign'
            elif injury=='need':doc['jobs']['prepare']['needs']=[]
            elif injury=='schema':doc['on']['workflow_call']['inputs']['foreign']={'type':'string','default':''}
            else:doc['jobs']['request']['with']['operation']='foreign'
            changed['skill-graph.json']=(0o644,rc.go_json(graph))
            with self.subTest(source=injury),self.assertRaises(ValueError):main.expand(changed,capsule)

    def test_explicit_original_values_retain_exact_fields_and_foreign_projected_controls_refuse(self):
        files,capsule=values()
        capsule['controls'].update(assignment_contract='initial-v1',prompts=[{'id':'original','text':'exact'}],
                                   policy={'requirements':['exact original requirement']})
        result=main.expand(files,capsule)
        for key in capsule['controls']:self.assertEqual(result[key],capsule['controls'][key])
        result['policy']['requirements'].append('detached')
        self.assertEqual(capsule['controls']['policy']['requirements'],['exact original requirement'])
        for name in ('mode','validation_commands','entry','request','supplied_bindings'):
            changed=copy.deepcopy(capsule);changed['controls'][name]='foreign'
            with self.subTest(extra=name),self.assertRaises(ValueError):main.expand(files,changed)

    def test_expanded_compiler_inputs_detach_and_expire_at_original_end(self):
        files,capsule=values();expected=main.expand(files,capsule)
        context=self.read(files,capsule,expected)
        self.assertEqual(context.bound_inputs(),(capsule['request'],capsule['controls']))
        self.assertEqual(context.compiler_inputs(),(capsule['request'],expected))
        detached=context.compiler_inputs();detached[0]['instructions']='foreign';detached[1]['mode']='review'
        self.assertEqual(context.compiler_inputs(),(capsule['request'],expected))
        self.now=context.deadline
        with self.assertRaises(ValueError):context.compiler_inputs()
