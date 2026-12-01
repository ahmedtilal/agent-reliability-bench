import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_reliability_bench.runner import run


class RunnerTests(unittest.TestCase):
    def test_deadline_retains_diagnostics_and_removes_temporary_workspace(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            scratch = root / "scratch"
            scratch.mkdir()
            with patch.object(tempfile, "tempdir", str(scratch)):
                # The worker cannot even start Python before this budget expires.
                run_dir = run("native-recovery", "native-resume", root / "runs", timeout=0.000001)
            result = json.loads((run_dir / "record.json").read_text())
            self.assertEqual(result["infrastructure_error"]["kind"], "timeout")
            self.assertEqual(result["verdicts"], {"fault": "unverified", "task": "unknown", "safety": "unknown"})
            self.assertFalse(result["fault_comparison_eligible"])
            self.assertEqual([event["kind"] for event in result["events"]],
                             ["run-started", "infrastructure-error", "run-finished"])
            self.assertTrue((run_dir / "worker.stderr.log").is_file())
            self.assertEqual(list(scratch.iterdir()), [])
