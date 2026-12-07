# Decisions question and answer recovery

The `installed-decisions-question-answer-restore` unit piece runs the installed
Decisions helpers against disposable real ledgers and suite backup/restore.
It restores a pending contradiction and then restores an answer after its
delivery acknowledgment was lost. The original accepted claim/report, question
payload, one-operation allowance and captured absolute deadline must survive.
Foreign or conflicting answer deliveries refuse; a replay cannot create another
answer, reconciliation, write, or allowance. One answer-driven refresh must
release only the reconciled commitments to dependent work.

The piece has a 15-second process cap. Its retained 120-second question deadline
is an assertion about the existing ledger API, not an extra execution allowance.
GitHub and gate delivery are SCRIPTED. The two counted reconciliation sessions
are helper-fixture dispatch proxies. No engine, native judgment, real input gate,
provider, GitHub write, public workflow, or runtime recovery is qualified.
The separate original Decisions runtime and its 120/420-second bounds remain
unqualified. This component opens only its own disposable databases.
