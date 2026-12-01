"""Regression checks; no network or model required."""
import sys
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evals.run_eval import Backend, run_python_arm, run_veritok_arm, same, main
from evals.tasks import TASKS
from veritok import (PyBridge, VeriTokInterpreter, ResourceLimitError,
                     TypeContractError)


class RegressionTests(unittest.TestCase):
    def test_strict_nested_equality(self):
        self.assertFalse(same([1.0], [1]))
        self.assertFalse(same({"x": [True]}, {"x": [1]}))
        self.assertFalse(same({True: 1}, {1: 1}))
        self.assertFalse(same(1, 1.0))
        self.assertTrue(same({"x": [1.0]}, {"x": [1.0 + 1e-10]}))

    def test_all_container_elements_checked(self):
        interp = VeriTokInterpreter()
        for signature, value in (("[I]", [0] * 256 + ["bad"]),
                                 ("{S:I}", {**{str(i): i for i in range(256)}, "bad": "bad"})):
            with self.assertRaises(TypeContractError):
                interp.run(f"f0 (x:{signature}) -> {signature} !p\n00: x : {signature} !p\nr 00", args=[value])

    def test_expected_values_hidden_in_both_repair_loops(self):
        task = TASKS[0]
        for arm, reply in ((run_veritok_arm, "f0 (nums:[I]) -> I !p\n00: + 0 0 : I !p\nr 00"),
                           (run_python_arm, "def f0(nums: list[int]) -> int:\n    return 0")):
            backend = Backend("fake")
            with patch.object(backend, "_ollama", return_value=(reply, 10)):
                arm(task, backend, 2)
            self.assertEqual(len(backend.history), 2)
            feedback = backend.history[1]["messages"][-1]["content"]
            self.assertNotIn(", want", feedback)
            self.assertNotIn("expected", feedback)
            self.assertEqual(backend.history[0]["response"], reply)
            self.assertEqual(len(backend.history[0]["messages"]), 1)

    def test_report_contains_generations(self):
        reply = "def f0(nums: list[int]) -> int:\n    return sum(x for x in nums if x > 0)"
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.json"
            with patch.object(Backend, "_ollama", return_value=(reply, 12)):
                self.assertEqual(main(["--model", "fake", "--tasks", "sum_positive",
                                       "--arms", "python", "--out", str(report)]), 0)
            result = json.loads(report.read_text())
            self.assertTrue(result["outcomes"][0]["passed"])
            generations = result["outcomes"][0]["generations"]
            self.assertEqual(len(generations), 1)
            self.assertEqual(generations[0]["response"], reply)
            self.assertEqual(generations[0]["generated_tokens"], 12)

    def test_time_limit_checked_after_host_call(self):
        def slow() -> int:
            time.sleep(0.02)
            return 1
        bridge = PyBridge()
        bridge.register(slow, effects="!e")
        source = f"f0 () -> Res[I] !e\n00: {bridge.ref('slow')} : Res[I] !e\nr 00"
        with self.assertRaises(ResourceLimitError):
            VeriTokInterpreter(bridge.manifest, max_seconds=0.005).run(source)


if __name__ == "__main__":
    unittest.main()
