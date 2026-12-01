import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_reliability_bench.rescore import rescore
from agent_reliability_bench.runner import run
from agent_reliability_bench.scenarios import load_scenario


class RescoreTests(unittest.TestCase):
    def test_reproduce_original_verdict_from_each_scenario_and_append_results(self):
        cases = (("native-recovery", "control"), ("lost-response", "single-effect"))
        with tempfile.TemporaryDirectory() as root:
            for scenario, condition in cases:
                with self.subTest(scenario=scenario):
                    run_dir = run(scenario, condition, Path(root))
                    original = {
                        path.relative_to(run_dir): path.read_bytes()
                        for path in run_dir.rglob("*")
                        if path.is_file()
                    }
                    record = json.loads(original[Path("record.json")])
                    self.assertIsNone(record.get("infrastructure_error"))

                    with patch.object(load_scenario(scenario), "execute", side_effect=AssertionError("unexpected rerun")):
                        first = rescore(run_dir)
                        second = rescore(run_dir)

                    self.assertNotEqual(first, second)
                    self.assertEqual(first.parent, run_dir / "rescores")
                    for verdict_path in (first, second):
                        result = json.loads(verdict_path.read_bytes())
                        self.assertEqual(result["status"], "rescored")
                        self.assertEqual(result["run_id"], record["run_id"])
                        self.assertEqual(result["verdicts"], record["verdicts"])
                    for path, content in original.items():
                        self.assertEqual((run_dir / path).read_bytes(), content)

    def test_cannot_rescore_without_required_observations(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            original = run("native-recovery", "control", root)
            incomplete = root / "incomplete-archive"
            shutil.copytree(original, incomplete)
            record_path = incomplete / "record.json"
            record = json.loads(record_path.read_bytes())
            record["evidence"] = {}
            record_path.write_text(json.dumps(record), encoding="utf-8")
            saved = record_path.read_bytes()

            result = json.loads(rescore(incomplete).read_bytes())

            self.assertEqual(result["status"], "insufficient-evidence")
            self.assertEqual(set(result["verdicts"].values()), {"insufficient-evidence"})
            self.assertEqual(record_path.read_bytes(), saved)

    def test_rescoring_uses_evidence_instead_of_copying_the_prior_verdict(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            original = run("native-recovery", "control", root)
            archived = root / "archived-run"
            shutil.copytree(original, archived)
            record_path = archived / "record.json"
            record = json.loads(record_path.read_bytes())
            original_verdicts = record["verdicts"]
            record["verdicts"] = dict.fromkeys(original_verdicts, "prior-evaluator-result")
            record_path.write_text(json.dumps(record), encoding="utf-8")
            saved = record_path.read_bytes()

            result = json.loads(rescore(archived).read_bytes())

            self.assertEqual(result["status"], "rescored")
            self.assertEqual(result["verdicts"], original_verdicts)
            self.assertEqual(record_path.read_bytes(), saved)

    def test_cannot_turn_infrastructure_failure_into_success(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            original = run("native-recovery", "control", root)
            interrupted = root / "interrupted-archive"
            shutil.copytree(original, interrupted)
            record_path = interrupted / "record.json"
            record = json.loads(record_path.read_bytes())
            record["infrastructure_error"] = "Execution deadline exceeded"
            record_path.write_text(json.dumps(record), encoding="utf-8")

            result = json.loads(rescore(interrupted).read_bytes())

            self.assertEqual(result["status"], "insufficient-evidence")
            self.assertEqual(set(result["verdicts"].values()), {"insufficient-evidence"})


if __name__ == "__main__":
    unittest.main()
