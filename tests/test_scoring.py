import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from benchmarks.score import score_suite


def case(case_id, split, *, game="example", task="dispatch"):
    return dict(id=case_id, game=game, task=task, split=split,
                reference_actions=4, action_budget=12, time_budget_ms=6000)


def episode(case_id, outcome="success", actions=4):
    if outcome in {"runtime_timeout", "runtime_error"}:
        return dict(case_id=case_id, outcome=outcome, reason="No response from runtime")
    return dict(case_id=case_id, outcome=outcome, evidence=f"receipts/{case_id}.json",
                native_actions=actions, elapsed_ms=2000)


def results(*episodes, label="candidate"):
    return dict(suite_id="test-suite", configuration=label, episodes=list(episodes))


class ScoringTest(unittest.TestCase):
    suite = dict(suite_id="test-suite", cases=[case("s1", "standard"), case("s2", "standard"), case("h", "holdout")])

    def test_dimensions_and_paired_comparison(self):
        candidate = results(episode("s1", actions=8), episode("s2", "failure", 1), episode("h"))
        baseline = results(episode("s1", "failure"), episode("s2"), episode("h", "runtime_timeout"), label="baseline")
        report = score_suite(self.suite, candidate, baseline)
        self.assertEqual(report["candidate"]["score"], 67.5)
        self.assertEqual(report["candidate"]["dimensions"],
                         dict(completion=50, reliability=100, efficiency=50, generalization=100))
        self.assertEqual(report["baseline"]["outcomes"]["runtime_timeout"], 1)
        paired = report["comparison"]
        self.assertEqual((paired["matched_cases"], paired["verified_pairs"],
                          paired["gained_successes"], paired["lost_successes"]), (3, 2, 1, 1))
        self.assertEqual(paired["dimension_deltas"]["generalization"], 100)

    def test_infrastructure_outcomes_are_not_paired_wins_or_losses(self):
        candidate = results(episode("s1"), episode("s2", "runtime_timeout"), episode("h", "failure"))
        baseline = results(episode("s1", "runtime_error"), episode("s2"), episode("h"), label="baseline")
        report = score_suite(self.suite, candidate, baseline)
        comparison = report["comparison"]
        self.assertEqual((comparison["matched_cases"], comparison["verified_pairs"],
                          comparison["gained_successes"], comparison["lost_successes"]), (3, 1, 0, 1))
        for side in ("candidate", "baseline"):
            self.assertAlmostEqual(report[side]["dimensions"]["reliability"], 66.6667)

    def test_verified_budgets_still_count_as_paired_changes(self):
        candidate = results(episode("s1"), episode("s2", "action_budget", 12), episode("h"))
        baseline = results(episode("s1", "action_budget", 12), episode("s2"), episode("h"), label="baseline")
        comparison = score_suite(self.suite, candidate, baseline)["comparison"]
        self.assertEqual((comparison["matched_cases"], comparison["verified_pairs"],
                          comparison["gained_successes"], comparison["lost_successes"]), (3, 3, 1, 1))

    def test_equal_weighting_by_task_and_game(self):
        cases = [case(f"s{i}", "standard") for i in range(6)] + [case("h", "holdout")]
        cases += [case(f"other-{split}", split, task="other") for split in ("standard", "holdout")]
        cases += [case(f"second-{split}", split, game="second") for split in ("standard", "holdout")]
        all_results = [episode(row["id"], "failure" if row["id"].startswith("other-") else "success") for row in cases]
        report = score_suite(dict(suite_id="test-suite", cases=cases), results(*all_results))
        self.assertEqual(report["candidate"]["dimensions"]["completion"], 75)
        self.assertEqual(report["candidate"]["dimensions"]["generalization"], 75)

    def test_missing_results_and_missing_splits_withhold_total(self):
        candidate = results(episode("s1"), episode("s2"))
        baseline = results(episode("s1"), episode("s2"), episode("h"), label="baseline")
        report = score_suite(self.suite, candidate, baseline)
        self.assertIsNone(report["candidate"]["score"])
        self.assertEqual(report["candidate"]["missing_cases"], ["h"])
        self.assertIsNone(report["comparison"]["dimension_deltas"])
        standard_only = dict(suite_id="test-suite", cases=self.suite["cases"][:2])
        self.assertIsNone(score_suite(standard_only, candidate)["candidate"]["score"])

    def test_rejects_duplicate_results_and_success_outside_budget(self):
        with self.assertRaisesRegex(ValueError, "Duplicate result"):
            score_suite(self.suite, results(episode("s1"), episode("s1")))
        with self.assertRaisesRegex(ValueError, "action budget exceeded"):
            score_suite(self.suite, results(episode("s1", actions=13)))
        late_success = dict(episode("s1"), elapsed_ms=6001)
        with self.assertRaisesRegex(ValueError, "success exceeds time budget"):
            score_suite(self.suite, results(late_success))

    def test_cli_rejects_duplicate_json_members_before_scoring(self):
        candidate = results(episode("s1"), episode("s2"), episode("h"))
        suite_json = json.dumps(self.suite)
        result_json = json.dumps(candidate)
        script = Path(__file__).resolve().parents[1] / "benchmarks" / "score.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            suite_path, result_path, base_path = (root / f"{name}.json" for name in ("suite", "result", "base"))

            def run(suite_text, result_text, baseline_text):
                for path, text in ((suite_path, suite_text), (result_path, result_text), (base_path, baseline_text)):
                    path.write_text(text, encoding="utf-8")
                return subprocess.run(
                    [sys.executable, str(script), str(suite_path), str(result_path), "--baseline", str(base_path)],
                    capture_output=True, text=True, check=False, timeout=10,
                )

            valid = run(suite_json, result_json, result_json)
            self.assertEqual(valid.returncode, 0, valid.stderr)
            self.assertEqual(json.loads(valid.stdout)["candidate"]["score"], 100)
            for label, texts, key in (
                ("suite", (suite_json.replace('"split": "standard"', '"split": "holdout", "split": "standard"', 1), result_json, result_json), "split"),
                ("failure then success", (suite_json, result_json.replace('"outcome": "success"', '"outcome": "failure", "outcome": "success"', 1), result_json), "outcome"),
                ("success then failure", (suite_json, result_json.replace('"outcome": "success"', '"outcome": "success", "outcome": "failure"', 1), result_json), "outcome"),
                ("baseline", (suite_json, result_json, result_json.replace('"configuration": "candidate"', '"configuration": "baseline", "configuration": "candidate"', 1)), "configuration"),
                ("identical duplicate", (suite_json, result_json.replace('"outcome": "success"', '"outcome": "success", "outcome": "success"', 1), result_json), "outcome"),
            ):
                with self.subTest(label=label):
                    invalid = run(*texts)
                    self.assertEqual(invalid.returncode, 2)
                    self.assertEqual(invalid.stdout, "")
                    self.assertIn(f"Duplicate JSON object member: {key!r}", invalid.stderr)

    def test_game_deadline_is_a_verified_failure(self):
        deadline = dict(episode("s1", "time_budget"), elapsed_ms=6000)
        candidate = results(deadline, episode("s2", "action_budget", 12), episode("h", "runtime_timeout"))
        report = score_suite(self.suite, candidate)["candidate"]
        self.assertEqual(report["dimensions"]["completion"], 0)
        self.assertEqual(report["dimensions"]["efficiency"], 0)
        self.assertEqual(report["dimensions"]["reliability"], 66.6667)


if __name__ == "__main__":
    unittest.main()
