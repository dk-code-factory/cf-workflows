"""CI classification/configuration rules with literal provider observations."""
import copy
import unittest
from unittest.mock import patch

from .test_ci import PR, HEAD, Provider, observation, candidate
from prfix import ci


class CIRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('CI rule crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_shared_classification_resolves_legacy_controls_and_rechecks_proofs(self):
        for options in ({"ci": {"classifications": [candidate()]}},
                        {"ci_classifications": [candidate()]}):
            with self.subTest(options=options):
                provider = Provider()
                plan = {"pr": PR, "options": options}
                self.assertEqual(ci.classify_current(provider, plan, observation())["status"], "success")
                provider.issue["state"] = "closed"
                # Unaffirmed evidence leaves the check failed and is reported; it never raises past it.
                result = ci.classify_current(provider, plan, observation())
                self.assertEqual(result["status"], "failed")
                self.assertRegex(result["rejected"][0]["reason"], "issue does not affirm")
                self.assertEqual(provider.observations, 0)

    def test_explicit_empty_classifications_override_legacy_candidates(self):
        plan = {"pr": PR, "options": {"ci": {"classifications": []},
                                      "ci_classifications": [candidate()]}}
        self.assertEqual(ci.classify_current(Provider(), plan, observation())["status"], "failed")

    def test_configuration_validates_declared_rule_fields_without_live_evidence(self):
        flake = candidate()
        rule = {"id": "saved", "kind": "pipeline", "workflow": flake["workflow"],
                "job": flake["job"], "reason": "Explicit policy"}
        exemption = {key: value for key, value in dict(flake, kind="exception", rule="saved").items()
                     if key not in {"issue", "test", "signature"}}
        selected = {"classifications": [flake, exemption], "exceptions": {"entries": [rule]}}
        self.assertEqual(ci.configuration({"ci": selected})["classifications"], [flake, exemption])
        self.assertEqual(ci.configuration({"ci_exceptions": [dict(rule, kind="test", test="TestFlaky")]})["exceptions"][0]["test"], "TestFlaky")
        invalid = [{"classifications": [dict(flake, attempt=True)]},
                   {"classifications": [dict(flake, run_id=None)]},
                   {"classifications": [dict(flake, test="")]},
                   {"classifications": [dict(flake, unsupported=True)]},
                   {"classifications": [dict(flake, kind="unknown")]},
                   {"exceptions": [dict(rule, kind="test")]},
                   {"exceptions": [dict(rule, reason="")]},
                   {"exceptions": [rule, rule]},
                   {"exceptions": {"entries": [], "unsupported": True}}]
        for controls in invalid:
            for options in ({"ci": controls}, {"ci_" + key: value for key, value in controls.items()}):
                with self.subTest(options=options), self.assertRaisesRegex(ValueError, "CI"):
                    ci.configuration(options)

    def test_empty_pending_failed_and_success_are_distinct(self):
        self.assertEqual(ci.classify({"head": HEAD, "checks": []})["status"], "pending")
        self.assertEqual(ci.classify(observation())["status"], "failed")
        self.assertEqual(ci.classify(observation("success"))["status"], "success")
        pending = observation("success")
        pending["checks"][0]["status"] = "in_progress"
        self.assertEqual(ci.classify(pending)["status"], "pending")

    def test_open_issue_and_exact_logs_can_exempt_only_the_bound_attempt(self):
        provider = Provider()
        proofs = ci.verify_exceptions(provider, PR, observation(), [candidate()])
        self.assertEqual(ci.classify(observation(), proofs)["status"], "success")
        for key, value in (("head", "b" * 40), ("attempt", 5), ("job_id", "4")):
            changed = copy.deepcopy(proofs)
            changed[0][key] = value
            self.assertEqual(ci.classify(observation(), changed)["status"], "failed")
        provider.issue["state"] = "closed"
        with self.assertRaisesRegex(ValueError, "does not affirm"):
            ci.verify_exceptions(provider, PR, observation(), [candidate()])

    def test_unknown_diagnostic_or_another_failed_step_blocks_test_exemption(self):
        for extra in ("Test\tTests\tcompiler failure outside named test", "Test\tOther\tunknown"):
            provider = Provider()
            provider.logs += "\n" + extra
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                ci.verify_exceptions(provider, PR, observation(), [candidate()])
        provider = Provider()
        provider.job["steps"].append({"name": "Cleanup", "number": 3, "status": "completed", "conclusion": "failure"})
        with self.assertRaisesRegex(ValueError, "incomplete"):
            ci.verify_exceptions(provider, PR, observation(), [candidate()])

    def test_changed_run_or_job_cannot_establish_exception(self):
        for object_name, key, value in (("run", "head_sha", "b" * 40), ("run", "run_attempt", 5),
                                        ("job", "check_run_url", "https://api.github.com/check-runs/other"),
                                        ("job", "head_sha", "b" * 40), ("job", "id", 4)):
            provider = Provider()
            getattr(provider, object_name)[key] = value
            with self.subTest(object=object_name, key=key), self.assertRaisesRegex(ValueError, "exact failed"):
                ci.verify_exceptions(provider, PR, observation(), [candidate()])

    def test_pipeline_exception_requires_original_exact_scoped_rule(self):
        provider = Provider()
        selected = dict(candidate(), kind="exception", rule="ci-saved")
        rule = {"id": "ci-saved", "kind": "pipeline", "workflow": selected["workflow"],
                "job": "Test", "reason": "Explicit operator decision"}
        provider.logs = "Test\tTests\tunsupported pipeline failure"
        proofs = ci.verify_exceptions(provider, PR, observation(), [selected], [rule])
        self.assertEqual(ci.classify(observation(), proofs)["status"], "success")
        for rules in ([], [dict(rule, job="Other")], [dict(rule, workflow=".github/workflows/other.yml")]):
            with self.subTest(rules=rules), self.assertRaisesRegex(ValueError, "scoped settings"):
                ci.verify_exceptions(provider, PR, observation(), [selected], rules)

    def test_ambiguous_or_negated_flake_prose_does_not_exempt(self):
        provider = Provider()
        declaration = candidate()
        linked = " ".join("`" + declaration[k] + "`" for k in ("workflow", "job", "test", "signature"))
        provider.issue["body"] = "Maybe this test is flaky? " + linked
        with self.assertRaises(ValueError):
            ci.verify_exceptions(provider, PR, observation(), [declaration])
        provider.issue["body"] = "Confirmed flaky test. " + linked
        self.assertTrue(ci.verify_exceptions(provider, PR, observation(), [declaration]))

    def test_non_object_flaky_block_is_skipped_not_raised(self):
        # code-scan #26: issue text is external; a JSON list block is not a declaration.
        provider = Provider()
        provider.issue["body"] = "```dk-flaky\n[]\n```\n" + provider.issue["body"]
        self.assertTrue(ci.verify_exceptions(provider, PR, observation(), [candidate()]))
        provider.issue["body"] = "```dk-flaky\nnull\n```"
        result = ci.classify_current(provider, {"pr": PR, "options": {"ci": {"classifications": [candidate()]}}},
                                     observation())
        self.assertEqual(result["status"], "failed")
