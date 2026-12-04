"""Versioned complete model input for ordinary read-only initial claims.

This is an additional comparison after the existing global coverage guard;
it attests no engine controls and grants no cross-execution reuse authority.
"""
import copy

CONTRACT = "cf-initial-assignment-v1"
FIELDS = {"format", "claim", "task", "snapshot", "instructions", "settings", "findings",
          "verified_existing_fixes", "payload", "invocation", "authorization", "report_contract"}
OPTIONAL = {"location_contract", "preferences"}


def supports(plan, task, inputs):
    """Keep stateful/special procedures and unknown operation context on their old path."""
    from . import alternatives, ci_retry, decisions, drafting, prose, responses, splitting
    return (task.get("writes") is False and task.get("cacheable", True) is True
            and task.get("kind") in {"review", "inspection", "scope", "description", "cleanup", "synchronization", "task"}
            and not set(task) & {"supplied_skill", "alternatives_handoff", "splitting"}
            # task.yml's retained plan and action._execute's journal operation
            # are known routing context; the assignment renderer keeps neither.
            and not set(inputs) - {"task", "payload", "cycle", "publication", "plan", "_operation"}
            and not inputs.get("publication")
            and not any((alternatives.role(task), ci_retry.role(task), decisions.role(task),
                         drafting.role(task), prose.entry(task), responses.role(task), splitting.role(task)))
            and not (task["kind"] in decisions.DEPENDENT and decisions.occurrence(plan) is not None))


def render(assignment, *, turns):
    """Render the actual miss delivery, or decline unsupported assignment context.

    Preserve every semantic value, including unrecognized task/settings/payload
    fields. Only the three explicitly versioned routing fields move outside the
    model input; the original retained assignment keeps them for journal guards.
    """
    if not isinstance(assignment, dict) or not FIELDS <= set(assignment) or set(assignment) - FIELDS - OPTIONAL:
        return None
    value = copy.deepcopy(assignment)
    del value["claim"], value["invocation"]
    value["task"].pop("runtime_fingerprint", None)
    value["payload_contract"] = CONTRACT
    return {"definition": assignment["task"]["definition"], "turns": turns,
            "prompt": assignment["task"]["assignment"] + "\nReturn the exact structured report contract and checklist.",
            "task_input": value}
