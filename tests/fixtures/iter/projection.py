"""Finite candidate projection; never imported by the installed dispatcher.

The production source retains its public HOLD. Only a separately frozen
component package may consume these bytes after the engine tuple is qualified.
"""
import hashlib

HOLD = """    return {**observed, 'status': 'blocked', 'target_execution': 'not_requested',
        'error': {'path': 'iter_deadline_clip', 'message': 'original capture deadline must also clip semantic HTTP before routing'}}
"""
ROUTED = """    return installed_iter_workflow.routed(context, engine,
        capture_result=observed['capture_result'], retained_root=retained_root)
"""


def candidate(original, expected_sha256):
    if hashlib.sha256(original).hexdigest() != expected_sha256:
        raise ValueError('Iter candidate source differs from its frozen original')
    text = original.decode()
    if text.count(HOLD) != 1:
        raise ValueError('Iter public HOLD is not the original closed projection')
    # The authenticated ready-result read already installed the private engine
    # clip. Keep the original local end/boot validation immediately before route.
    if '    clip_context(context, observed[\'capture_result\'])\n' + HOLD not in text:
        raise ValueError('Iter candidate cannot omit the original local clip')
    return text.replace(HOLD, ROUTED).encode()


def helper_opt_in(original):
    """Archive and opt in an original helper/native asset before package build."""
    marker = b'      protocol: action-v1\n'
    if original.count(marker) != 1 or b'caller-deadline:' in original:
        raise ValueError('Iter helper deadline projection requires the exact historical asset')
    return original.replace(marker, marker + b'      caller-deadline: original-context-v1\n')
