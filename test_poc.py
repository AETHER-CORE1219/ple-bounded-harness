# SPDX-License-Identifier: Apache-2.0
import json
import unittest
from decimal import Decimal

try:
    import poc
except ModuleNotFoundError:
    poc = None


class PLESmokeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(poc, "The quantity module must be importable")
        self.case = poc.CASES[0]

    def test_requires_conversion_between_mm_and_m(self):
        self.assertEqual(poc.rule_only(self.case).answer, Decimal("3.12"))

    def test_counterexample_detects_valid_number_from_wrong_source_row(self):
        bad = json.dumps(["2550", "mm", "1.30", "m"])
        code, arg = poc.validate_plan(self.case, bad)
        self.assertIsNone(arg)
        self.assertEqual(code, "wrong_source:width")

    def test_validates_named_json_pairs_when_provider_requires_an_object(self):
        good = '{"a":["2400","mm"],"b":["1.30","m"]}'
        code, pairs = poc.validate_plan(self.case, good)
        self.assertIsNone(code)
        self.assertEqual(poc.compute("area", pairs), Decimal("3.12"))

    def test_division_requires_strictly_positive_flow(self):
        with self.assertRaises(ValueError):
            poc.compute("fill_time", (("2.5", "m3"), ("0", "m3/min")))

    def test_only_a_failing_candidate_gets_one_targeted_retry(self):
        queue = iter([["2550", "mm", "1.30", "m"], ["2400", "mm", "1.30", "m"]])
        def model(_prompt, _limit):
            return poc.Reply(json.dumps(next(queue)), 35, 12)
        result = poc.run_case(self.case, "hybrid", model)
        self.assertEqual((result.answer, result.calls, result.tokens), (Decimal("3.12"), 2, 94))
        self.assertEqual(result.counterexamples, ("wrong_source:width",))

    def test_retry_is_not_called_after_the_remaining_token_budget_is_spent(self):
        def model(_prompt, _limit):
            return poc.Reply('["2550","mm","1.30","m"]', 70, 25)
        result = poc.run_case(self.case, "hybrid", model, total_budget=100)
        self.assertEqual((result.calls, result.answer, result.status), (1, None, "budget_stop"))

    def test_direct_answer_is_unit_checked_without_looking_at_ground_truth(self):
        result = poc.run_case(self.case, "direct", lambda *_: poc.Reply('{"value":3.12,"unit":"m"}', 25, 12))
        self.assertIsNone(result.answer)
        self.assertEqual(result.status, "invalid_answer")

    def test_protocol_abstains_on_non_supported_task_instead_of_running_arbitrary_tools(self):
        payload = {"type": "task", "protocol": 1, "instruction": "Unstructured work package."}
        out = poc.protocol_result(payload)
        self.assertEqual(out["type"], "done")
        self.assertIn("unsupported_input", out["final_message"])

    def test_protocol_resolves_deterministic_case_with_zero_model_calls(self):
        payload = {"type": "task", "protocol": 1, "instruction": f"operation: {self.case.operation}\n{self.case.text}"}
        out = poc.protocol_result(payload)
        self.assertEqual(out["type"], "done")
        self.assertEqual(out["final_message"], "3.12 m2")


if __name__ == "__main__":
    unittest.main()
