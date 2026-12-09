"""The original checklist producer, shared without a prompt/contract rewrite."""
from . import app
from .core import read_artifact


def prepare(root,provider,ledger,plan,inputs):
    claim = app._claim(ledger, inputs["claim"])
    if claim["agent"] != inputs["agent"] or claim["state"] != "incomplete":
        raise ValueError("checklist continuation must retain the original incomplete session")
    round_number = inputs["round"]
    if type(round_number) is not int or not 1 <= round_number <= 3:
        raise ValueError("checklist continuation allowance exceeded")
    previous = ledger.db.execute("SELECT round FROM submissions WHERE claim_id=? UNION ALL "
                                 "SELECT round FROM report_rejections WHERE claim_id=? ORDER BY round DESC LIMIT 1",
                                 (claim["id"], claim["id"])).fetchone()
    if not previous or previous[0] != round_number - 1:
        raise ValueError("checklist continuation cannot skip an original round")
    assignment = read_artifact(root, claim["assignment"])
    if not app.continuation_current(root, provider, ledger, plan, claim, assignment):
        raise ValueError("governing inputs changed before checklist dispatch")
    # Both bodies already belong to this original session. References keep
    # their complete immutable bytes available without combining two valid
    # large documents into an invalid helper/native input envelope.
    prior = read_artifact(root, claim["report"])
    return _format(claim,prior,round_number)


def _format(claim,prior,round_number):
    return {"prompt": "Correct only the rejected report contract or complete its remaining checklist in this original native session. Return exactly the assigned checklist IDs, with no additional IDs; put test results and supplemental checks in deliverables. Disposition sources name only evidence IDs from this report; preserve original report/artifact references in deliverables. Preserve existing source edits, original analysis and every finding/source ID. The exact assignment and your prior report are earlier in this session; task_input names their immutable state references, which are held outside the workspace. Return the full report contract.",
            "task_input": {"claim": claim["id"], "assignment_reference": claim["assignment"],
                           "prior_report_reference": claim["report"], "round": round_number,
                           "contract_error": prior.get("contract_error", "")}}
