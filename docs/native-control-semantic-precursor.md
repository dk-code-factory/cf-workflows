# Requested reviewer controls: semantic precursor

A read-only review occurrence may declare `agent: {}` or an agent object with
`model` and `reasoning_effort`. The original effort literals are retained as
requested data; parsing them does not establish host or provider support.

The admission snapshot and original semantic validator retain the exact request,
admitted role and optional selected-skill source. Clarification can remove the
whole agent override. Existing task identities, budgets and authority stay intact.

Every request that retains an explicit agent declaration remains blocked from
execution, including a semantically accepted request or reused acceptance. The
precursor emits no workflow inputs, stages no request and starts no native task.
Removing the final override can restore the ordinary default path. Requests with
no agent declaration retain the original default behavior.

Model forwarding, observed model/effort evidence, supported effort definition
catalogs, selected-skill profiles and actual both-host qualification are separate
required work. This precursor does not close F08 or enable supplied-skill guards.
