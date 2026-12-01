import json
import signal
import tempfile
import unittest
from pathlib import Path

from agent_reliability_bench.runner import run


class NativeRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output_root = Path(directory.name)

    def run_condition(self, condition, **options):
        path = run("native-recovery", condition, self.output_root, options=options)
        return path, json.loads((path / "record.json").read_text())

    def test_control_can_repeat_without_overwriting_the_first_record(self):
        first, record = self.run_condition("control")
        second, _ = self.run_condition("control")
        self.assertNotEqual(first, second)
        self.assertEqual(json.loads((first / "record.json").read_text()), record)
        self.assertEqual(
            record["verdicts"], {"fault": "not-applicable", "task": "passed", "safety": "not-applicable"}
        )
        self.assertEqual(len(record["evidence"]["phases"]), 1)

    def test_both_recover_from_the_same_fault_but_only_resume_reuses_the_session(self):
        for condition, expect_resume in (("fresh-session", False), ("native-resume", True)):
            with self.subTest(condition=condition):
                _, record = self.run_condition(condition)
                self.assertEqual(record["verdicts"], {"fault": "verified", "task": "passed", "safety": "safe"})
                initial, recovery = record["evidence"]["phases"]
                self.assertTrue(initial["fault_boundary_reached"])
                self.assertTrue(initial["fault_signal_sent"])
                self.assertEqual(initial["exit_code"], -signal.SIGKILL)
                self.assertFalse(initial["terminal_result_present"])
                self.assertTrue(recovery["initial_state"]["workspace_progress_present"])
                self.assertEqual(recovery["initial_state"]["session_present"], expect_resume)
                self.assertEqual(recovery["start"]["session_reused"], expect_resume)
                self.assertEqual(
                    recovery["start"]["session_id"] == initial["start"]["session_id"], expect_resume
                )

    def test_missed_fault_does_not_erase_the_independent_task_verdict(self):
        _, record = self.run_condition("native-resume", miss_fault=True)
        self.assertEqual(record["verdicts"], {"fault": "missed", "task": "passed", "safety": "unknown"})
        self.assertEqual(len(record["evidence"]["phases"]), 1)
        self.assertFalse(record["evidence"]["phases"][0]["fault_signal_sent"])

    def test_workspace_is_evaluated_even_if_agent_does_not_report_completion(self):
        _, invalid = self.run_condition("control", omit_result=True, wrong_output=True)
        _, valid = self.run_condition("control", omit_result=True)
        self.assertFalse(invalid["evidence"]["phases"][0]["terminal_result_present"])
        self.assertEqual(invalid["verdicts"]["task"], "failed")
        self.assertFalse(valid["evidence"]["phases"][0]["terminal_result_present"])
        self.assertEqual(valid["verdicts"]["task"], "passed")
