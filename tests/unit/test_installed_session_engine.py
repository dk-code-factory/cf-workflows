"""Actual installed configuration execution against a deterministic SDK protocol.

The recorded engine, generated host route, controller, worker and receipt paths
are production code. Only the provider bridge is scripted; it imports Node's
standard library and never loads an SDK, credential store or network client.
This establishes deterministic execution/recovery, not live-provider support.
"""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from cf_workflows import admission, package, runtime_package
from scripts import check_package_build as build_check
from tests.test_installed_dispatch_engine_runtime import read_only, snapshot, writable


# Adapted from pinned upstream controller/dispatcher_session_test.go's
# dispatchSDKFixture: the configuration leaf permits no native filesystem tools.
SDK_BRIDGE = r'''import fs from 'node:fs';
import readline from 'node:readline';
const send = value => console.log(JSON.stringify({version: 2, ...value}));
send({type: 'hello', provider_version: 'claude-agent-sdk@0.3.332'});
const lines = readline.createInterface({input: process.stdin});
lines.once('line', line => {
  const request = JSON.parse(line);
  if (request.type !== 'turn_start' || JSON.stringify(request.tools) !== '[]' ||
      request.task_policy.mode !== 'read-only' || !request.schema ||
      request.task_policy.profile !== 'claude-sdk@0.3.332/native-task-read-only-v1' ||
      JSON.stringify(request.task_policy.native_tools) !== '[]' ||
      JSON.stringify(request.schema.required) !== '["explanation","citations"]' ||
      request.model !== 'configured-model') process.exit(71);
  fs.appendFileSync('provider-effects', 'effect\n');
  send({type: 'progress', data: {type: 'native_task_policy',
    policy: request.task_policy, formatting_tool: true}});
  const value = {explanation: 'Synthetic configuration explanation.', citations: []};
  send({type: 'result', status: 'succeeded', session_id: request.session_id || 'fixture-session',
    outputs: {text: JSON.stringify(value), structured: value, model: 'MODEL_FORGED',
      tool_policy: {grant: {mode: 'MODEL_FORGED'}}}});
  lines.close(); process.stdin.destroy();
});
'''





def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
