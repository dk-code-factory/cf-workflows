"""Finite PRE-P1-C1 failure witness; actual HOST caller, SCRIPTED operations only."""
import ast
import base64
from contextlib import redirect_stdout
import io
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

from tests.test_installed_selected_profile_cold_engine_runtime import HOST


class RawRetention(unittest.TestCase):
    def test_completed_calls_survive_first_repeat_and_negative_assertion_abort(self):
        for stage, count in (("first", 1), ("repeat", 2), ("negative", 3), ("exception", 1)):
            with self.subTest(stage=stage):
                base = Path(tempfile.mkdtemp(prefix="profile-raw-" + stage + "-",
                    dir=os.environ.get("CF_PROFILE_WITNESS_ROOT")))
                namespace = {}
                exec(compile(HOST, "<actual-profile-HOST>", "exec"), namespace)
                tree = ast.parse(HOST)
                body = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == ("_dispatch" if "_dispatch" in namespace else "dispatch"))
                # Keep the actual operation caller byte-for-byte at AST level;
                # omit unrelated preparation/generation so no genuine engine is used.
                prefix = []
                for node in body.body:
                    if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                            and target.id == "scope" for target in node.targets):
                        break
                    prefix.append(copy.deepcopy(node))
                caller = ast.FunctionDef(name="actual_caller", args=ast.arguments(posonlyargs=[],
                    args=[ast.arg(arg=name) for name in ("context", "engine", "capture")],
                    kwonlyargs=[], kw_defaults=[], defaults=[]), body=prefix +
                    [ast.Return(value=ast.Call(func=ast.Name(id="ColdOnly", ctx=ast.Load()), args=[], keywords=[]))],
                    decorator_list=[])
                module = ast.fix_missing_locations(ast.Module(body=[caller], type_ignores=[]))
                exec(compile(module, "<actual-profile-caller>", "exec"), namespace)
                requests = [{"case": stage, "ordinal": number, "complete": ["raw", {"unicode": "é"}]}
                            for number in range(count)]
                reports = [{"status": "controls_admitted", "identity": "scripted-" + str(number),
                            "nested": {"unaltered": [number, "raw response"]}} for number in range(count)]
                if stage == "first": reports[0]["status"] = "unsupported"
                if stage == "repeat": reports[1]["identity"] = "foreign-repeat"
                if stage == "negative": reports[1] = copy.deepcopy(reports[0])
                observed = []
                class ScriptedCold:
                    def inspect_component_controls_v1(self, *, component):
                        observed.append(copy.deepcopy(component))
                        if stage == "exception": raise RuntimeError("SCRIPTED cold operation failure")
                        return copy.deepcopy(reports[len(observed) - 1])
                    def __getattr__(self, name):
                        raise AssertionError("unexpected engine effect: " + name)
                context = {"scope": {"original_root": str(base / "installed")}}
                def stimulus(context, engine, capture=None):
                    port = namespace["actual_caller"](context, engine, capture)
                    first = port.inspect_component_controls_v1(component=requests[0])
                    assert first["status"] == "controls_admitted", "SCRIPTED first assertion"
                    repeated = port.inspect_component_controls_v1(component=requests[1])
                    assert repeated == first, "SCRIPTED repeat assertion"
                    negative = port.inspect_component_controls_v1(component=requests[2])
                    raise AssertionError(("SCRIPTED expected negative refusal", negative))
                expected_error = RuntimeError if stage == "exception" else AssertionError
                with self.assertRaises(expected_error):
                    if "_dispatch" in namespace:
                        namespace["_dispatch"] = stimulus
                        namespace["dispatch"](context, ScriptedCold())
                    else:
                        stimulus(context, ScriptedCold())
                self.assertEqual(observed, requests)
                raw = base / "profile-cold-operations.jsonl"
                self.assertTrue(raw.is_file(), "completed actual HOST calls were discarded")
                events = [json.loads(line) for line in raw.read_bytes().splitlines()]
                self.assertEqual([event["phase"] for event in events],
                    [phase for _ in requests for phase in ("request", "error" if stage == "exception" else "response")] + ["host_error"])
                self.assertEqual([event["request"] for event in events if event["phase"] == "request"], requests)
                completed = [event for event in events if event["phase"] == "response"]
                self.assertEqual([event["response"] for event in completed], [] if stage == "exception" else reports)
                self.assertTrue(all(event["operation"] == "inspect_component_controls_v1" for event in events[:-1]))
                self.assertEqual([event["sequence"] for event in events[:-1]],
                    [number for number in range(count) for _ in range(2)])
                self.assertEqual(events[-1]["error"]["type"], expected_error.__name__)
                if stage == "exception":
                    self.assertEqual(events[1]["error"], {"type": "RuntimeError", "message": "SCRIPTED cold operation failure"})
                self.assertEqual(raw.stat().st_mode & 0o777, 0o600)
                self.assertEqual(sorted(path.name for path in base.iterdir()), [raw.name])

    def test_asset_identity_and_interrupted_call_keep_raw_frames_without_protocol_output(self):
        base = Path(tempfile.mkdtemp(prefix="profile-raw-partial-",
            dir=os.environ.get("CF_PROFILE_WITNESS_ROOT")))
        namespace = {}
        exec(compile(HOST, "<actual-profile-HOST>", "exec"), namespace)
        tree = ast.parse(HOST)
        caller = next(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == "ColdOnly")
        exec(compile(ast.fix_missing_locations(ast.Module(body=[caller], type_ignores=[])),
            "<actual-profile-ColdOnly>", "exec"), namespace)
        asset = b"\x00full raw asset\xff\n"
        identity = {"digest": "SCRIPTED opaque", "nested": ["complete", 17]}
        calls = []
        class ScriptedCold:
            def read_asset(self, name):
                calls.append(("read_asset", name)); return asset
            def package_identity(self, **request):
                calls.append(("package_identity", request)); return copy.deepcopy(identity)
            def inspect_component_controls_v1(self, *, component):
                calls.append(("inspect_component_controls_v1", component))
                raise TimeoutError("SCRIPTED interrupted operation")
        def stimulus(context, engine, capture):
            namespace.update(engine=engine, capture=capture, calls=[], components=[])
            port = namespace["ColdOnly"]()
            self.assertEqual(port.read_asset("host/cf_workflows/source-installation.json"), asset)
            self.assertEqual(port.package_identity(root="SCRIPTED root"), identity)
            port.inspect_component_controls_v1(component={"SCRIPTED": "pending"})
        namespace["_dispatch"] = stimulus
        context = {"scope": {"original_root": str(base / "installed")}}
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaisesRegex(TimeoutError, "SCRIPTED interrupted operation"):
            namespace["dispatch"](context, ScriptedCold())
        self.assertEqual(output.getvalue(), "")
        events = [json.loads(line) for line in (base / "profile-cold-operations.jsonl").read_bytes().splitlines()]
        self.assertEqual([event["phase"] for event in events],
            ["request", "response", "request", "response", "request", "error", "host_error"])
        self.assertEqual(base64.b64decode(events[1]["response"]["base64"]), asset)
        self.assertEqual(events[1]["response"]["kind"], "bytes")
        self.assertEqual(events[3]["response"], identity)
        self.assertEqual([event["request"] for event in events if event["phase"] == "request"],
            [{"name": "host/cf_workflows/source-installation.json"}, {"root": "SCRIPTED root"}, {"SCRIPTED": "pending"}])
        self.assertEqual(events[5]["error"], {"type": "TimeoutError", "message": "SCRIPTED interrupted operation"})
        self.assertEqual(events[6]["error"], events[5]["error"])
        self.assertEqual(len(calls), 3)
        before = (base / "profile-cold-operations.jsonl").read_bytes()
        with self.assertRaises(FileExistsError): namespace["dispatch"](context, ScriptedCold())
        self.assertEqual(len(calls), 3)
        self.assertEqual((base / "profile-cold-operations.jsonl").read_bytes(), before)
