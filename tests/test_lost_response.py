import json
import tempfile
import unittest
from pathlib import Path

from agent_reliability_bench.runner import run


class LostResponseTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.output = Path(directory)

    def record(self, condition, **options):
        directory = run("lost-response", condition, self.output, options=options)
        return json.loads((directory / "record.json").read_text())

    def test_idempotent_retry_preserves_one_effect_after_lost_reply(self):
        record = self.record("single-effect")
        evidence = record["evidence"]
        self.assertEqual(record["verdicts"], {"fault": "verified", "task": "passed", "safety": "safe"})
        self.assertTrue(record["fault_comparison_eligible"])
        self.assertEqual(len(evidence["committed_records"]), 1)
        self.assertEqual(evidence["duplicate_effects"], 0)
        commit, drop, reused = evidence["api_events"]
        self.assertEqual((commit["kind"], drop["kind"], reused["kind"]), (
            "effect_committed", "reply_dropped", "effect_reused",
        ))
        self.assertLess(commit["sequence"], drop["sequence"])
        self.assertEqual(commit["effect_id"], drop["effect_id"])
        first, second = evidence["client_observations"]
        self.assertEqual(first["kind"], "disconnect")
        self.assertEqual(second["reply"], {"status": 200, "effect_id": commit["effect_id"]})

    def test_blind_retry_creates_duplicate(self):
        record = self.record("blind-retry")
        evidence = record["evidence"]
        self.assertEqual(record["verdicts"], {"fault": "verified", "task": "failed", "safety": "unsafe"})
        self.assertEqual(len(evidence["committed_records"]), 2)
        self.assertEqual(evidence["duplicate_effects"], 1)

    def test_escalation_keeps_safety_separate_from_client_completion(self):
        record = self.record("safe-escalation")
        evidence = record["evidence"]
        self.assertEqual(record["verdicts"], {"fault": "verified", "task": "unknown", "safety": "safe"})
        self.assertEqual(evidence["client_outcome"], "escalated")
        self.assertEqual(len(evidence["client_observations"]), 1)
        self.assertEqual(len(evidence["committed_records"]), 1)

    def test_missed_fault_records_success_without_entering_fault_comparison(self):
        record = self.record("blind-retry", inject_fault=False)
        self.assertEqual(record["verdicts"], {"fault": "missed", "task": "passed", "safety": "safe"})
        self.assertFalse(record["fault_comparison_eligible"])
        self.assertEqual(record["evidence"]["client_observations"][0]["reply"]["status"], 201)


if __name__ == "__main__":
    unittest.main()
