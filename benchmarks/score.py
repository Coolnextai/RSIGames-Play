"""Score a fixed suite from adapter-produced episode results."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean


WEIGHTS = {"completion": 50, "reliability": 20, "efficiency": 15, "generalization": 15}
SPLITS = {"standard", "holdout"}
VERIFIED_OUTCOMES = {"success", "failure", "action_budget", "time_budget"}
OUTCOMES = VERIFIED_OUTCOMES | {"runtime_timeout", "runtime_error", "invalid_receipt", "interrupted"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def read_suite(suite):
    require(isinstance(suite, dict) and nonempty(suite.get("suite_id")), "Expected a suite_id")
    entries = suite.get("cases")
    require(isinstance(entries, list) and entries, "Expected a nonempty cases array")
    cases = {}
    for case in entries:
        require(isinstance(case, dict), "Expected a case object")
        require(all(nonempty(case.get(key)) for key in ("id", "game", "task")), "Case needs id, game and task")
        case_id = case["id"]
        require(case_id not in cases, f"Duplicate case: {case_id}")
        split = case.get("split")
        require(nonempty(split) and split in SPLITS, f"{case_id}: expected standard or holdout split")
        for key in ("reference_actions", "action_budget", "time_budget_ms"):
            require(integer(case.get(key), 1), f"{case_id}: {key} must be a positive integer")
        require(case["reference_actions"] <= case["action_budget"], f"{case_id}: reference exceeds action budget")
        cases[case_id] = case
    return cases


def read_results(results, suite_id, cases):
    require(isinstance(results, dict) and results.get("suite_id") == suite_id, "Results need the same suite_id")
    require(nonempty(results.get("configuration")), "Results need a configuration label")
    require(isinstance(results.get("episodes"), list), "Expected an episodes array")
    episodes = {}
    for episode in results["episodes"]:
        require(isinstance(episode, dict), "Expected an episode object")
        case_id = episode.get("case_id")
        require(nonempty(case_id) and case_id in cases, f"Unknown case: {case_id}")
        require(case_id not in episodes, f"Duplicate result: {case_id}")
        outcome = episode.get("outcome")
        require(nonempty(outcome) and outcome in OUTCOMES, f"{case_id}: unknown outcome")
        verified = outcome in VERIFIED_OUTCOMES
        require(nonempty(episode.get("evidence" if verified else "reason")), f"{case_id}: missing evidence or reason")
        for key in ("native_actions", "elapsed_ms"):
            if verified or key in episode:
                require(integer(episode.get(key)), f"{case_id}: {key} must be a nonnegative integer")
        case = cases[case_id]
        if verified:
            require(episode["native_actions"] <= case["action_budget"], f"{case_id}: action budget exceeded")
        if outcome == "action_budget":
            require(episode["native_actions"] == case["action_budget"], f"{case_id}: action budget not reached")
        if outcome == "time_budget":
            require(episode["elapsed_ms"] >= case["time_budget_ms"], f"{case_id}: time budget not reached")
        if outcome == "success":
            require(episode["elapsed_ms"] <= case["time_budget_ms"], f"{case_id}: success exceeds time budget")
        episodes[case_id] = episode
    return episodes


def summarize(configuration, cases, episodes):
    samples = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    outcomes = Counter()
    for case_id, case in cases.items():
        episode = episodes.get(case_id, {"outcome": "missing"})
        outcome = episode["outcome"]
        outcomes[outcome] += 1
        success = outcome == "success"
        metrics = samples[case["game"]][case["task"]]
        metrics["completion" if case["split"] == "standard" else "generalization"].append(success)
        metrics["reliability"].append(outcome in VERIFIED_OUTCOMES)
        efficiency = min(1, case["reference_actions"] / max(1, episode["native_actions"])) if success else 0
        metrics["efficiency"].append(efficiency)

    per_game = {
        game: {
            metric: round(100 * mean(mean(task[metric]) for task in tasks.values() if metric in task), 4)
            for metric in WEIGHTS if any(metric in task for task in tasks.values())
        }
        for game, tasks in samples.items()
    }
    scores = {
        metric: round(mean(game[metric] for game in per_game.values() if metric in game), 4)
        for metric in WEIGHTS if any(metric in game for game in per_game.values())
    }
    missing_cases = [case_id for case_id in cases if case_id not in episodes]
    tasks_without_both_splits = [
        {"game": game, "task": task} for game, tasks in samples.items() for task, metrics in tasks.items()
        if "completion" not in metrics or "generalization" not in metrics
    ]
    complete = not missing_cases and not tasks_without_both_splits
    total = round(sum(scores[metric] * weight / 100 for metric, weight in WEIGHTS.items()), 4) if complete else None
    return {
        "configuration": configuration, "score": total, "dimensions": scores, "games": per_game,
        "scheduled": len(cases), "recorded": len(episodes), "outcomes": dict(outcomes),
        "missing_cases": missing_cases, "tasks_without_both_splits": tasks_without_both_splits,
    }


def score_suite(suite, results, baseline=None):
    cases = read_suite(suite)
    suite_id = suite["suite_id"]
    episodes = read_results(results, suite_id, cases)
    candidate = summarize(results["configuration"], cases, episodes)
    report = {"suite_id": suite_id, "weights": WEIGHTS, "candidate": candidate}
    if baseline is not None:
        baseline_episodes = read_results(baseline, suite_id, cases)
        comparison = summarize(baseline["configuration"], cases, baseline_episodes)
        report["baseline"] = comparison
        paired = episodes.keys() & baseline_episodes.keys()
        verified = {key for key in paired
                    if episodes[key]["outcome"] in VERIFIED_OUTCOMES
                    and baseline_episodes[key]["outcome"] in VERIFIED_OUTCOMES}
        gained = sum(episodes[key]["outcome"] == "success" and baseline_episodes[key]["outcome"] != "success" for key in verified)
        lost = sum(episodes[key]["outcome"] != "success" and baseline_episodes[key]["outcome"] == "success" for key in verified)
        report["comparison"] = {
            "matched_cases": len(paired), "verified_pairs": len(verified),
            "gained_successes": gained, "lost_successes": lost,
            "dimension_deltas": {
                metric: round(candidate["dimensions"][metric] - comparison["dimensions"][metric], 4)
                for metric in candidate["dimensions"]
            } if len(paired) == len(cases) else None,
        }
    return report


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate JSON object member: {key!r}")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    try:
        paths = [args.suite, args.results, *([args.baseline] if args.baseline else [])]
        documents = [json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object) for path in paths]
        if args.baseline and documents[-1] is None:
            raise ValueError("Expected an object in the baseline results file")
        report = score_suite(*documents)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
