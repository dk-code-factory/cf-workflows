"""Versioned complete model input for ordinary read-only initial claims.

This is an additional comparison after the existing global coverage guard;
it attests no engine controls and grants no cross-execution reuse authority.
"""
import copy

CONTRACT = "cf-initial-assignment-v1"
FIELDS = {"format", "claim", "task", "snapshot", "instructions", "settings", "findings",
          "verified_existing_fixes", "payload", "invocation", "authorization", "report_contract"}
OPTIONAL = {"location_contract", "preferences"}


def version(value="legacy"):
    if not isinstance(value, str) or value not in {"legacy", CONTRACT}:
        raise ValueError("unsupported assignment contract")
    return value


def eligible(plan, task):
    """The initial strict slice excludes every special or stateful procedure."""
    from . import alternatives, ci_retry, decisions, drafting, prose, responses, splitting
    return (task.get("writes") is False and task.get("cacheable", True) is True
            and task.get("kind") in {"review", "inspection", "scope", "description", "cleanup", "synchronization", "task"}
            and not set(task) & {"supplied_skill", "alternatives_handoff", "splitting"}
            and not any((alternatives.role(task), ci_retry.role(task), decisions.role(task),
                         drafting.role(task), prose.entry(task), responses.role(task), splitting.role(task)))
            and not (task["kind"] in decisions.DEPENDENT and decisions.occurrence(plan) is not None))


def validate_plan(plan):
    contract = version(plan.get("assignment_contract", "legacy"))
    if any(version(task.get("assignment_contract", "legacy")) != contract for task in plan["tasks"]):
        raise ValueError("assignment contract differs from its plan")
    if contract == CONTRACT and (plan["mode"] != "fix" or not plan["tasks"]
            or any(stage["kind"] != "tasks" for stage in plan["stages"])
            or any(not eligible(plan, task) for task in plan["tasks"])):
        raise ValueError("strict assignment contract requires only ordinary cacheable read-only initial tasks")
    return contract


def supports(plan, task, inputs):
    """Admit only the explicit strict baseline and its known routing context."""
    return (version(plan.get("assignment_contract", "legacy")) == CONTRACT and eligible(plan, task)
            # task.yml's retained plan and action._execute's journal operation
            # are known routing context; the assignment renderer keeps neither.
            and not set(inputs) - {"task", "payload", "cycle", "publication", "plan", "_operation", "turns"}
            and not inputs.get("publication"))


def original_prompt(task):
    return task["assignment"] + "\nReturn the exact structured report contract and checklist."


def render(assignment, *, turns):
    """Render the actual miss delivery, or decline unsupported assignment context.

    Preserve every semantic value, including unrecognized task/settings/payload
    fields. Explicit routing fields and validated internal runtime metadata stay
    outside model input; retained assignments keep them for journal guards.
    """
    if not isinstance(assignment, dict) or not FIELDS <= set(assignment) or set(assignment) - FIELDS - OPTIONAL - {"runtime_component"}:
        return None
    from . import initial_runtime
    if initial_runtime.FIELD in assignment:
        if not initial_runtime.metadata(assignment[initial_runtime.FIELD]):
            return None
    value = copy.deepcopy(assignment)
    value.pop(initial_runtime.FIELD, None)
    del value["claim"], value["invocation"]
    value["task"].pop("runtime_fingerprint", None)
    # New internal protocol metadata is represented by payload_contract below.
    value["task"].pop("assignment_contract", None)
    value["payload_contract"] = CONTRACT
    return {"definition": assignment["task"]["definition"], "turns": turns,
            "prompt": original_prompt(assignment["task"]),
            "task_input": value}
