"""Compare LavaGap gameplay with and without frozen experience on matched seeds."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import gymnasium as gym
from minigrid.wrappers import FullyObsWrapper

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from learning.lavagap import GAME, PROJECT, TRAIN_SEED, VERSION
from environment import adapter_for, write_json

# The worker and its model and observation processes share a group so they can be stopped together.
NEW_PROCESS_GROUP = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                     else {"start_new_session": True})


def stop_process_group(proc):
    if os.name == "nt":
        # A console break lets the worker record its stop; taskkill ends the tree if it does not exit.
        proc.send_signal(signal.CTRL_BREAK_EVENT)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
            proc.wait()
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def outcome(episode):
    steps = episode["steps"]
    if steps and steps[-1]["terminated"]:
        return "win" if steps[-1]["reward"] > 0 else "death"
    if steps and steps[-1]["truncated"]:
        return "truncated"
    if len(steps) >= episode["limit"]:
        return "step_cap"
    return None


def check_maps(adapter, seeds):
    env = FullyObsWrapper(gym.make(GAME))
    try:
        seen = {}
        for seed in [TRAIN_SEED, *seeds]:
            obs, _ = env.reset(seed=seed)
            layout = tuple(adapter.view(obs, env)["map_rows"])
            if layout in seen:
                raise ValueError(f"Seed {seed} duplicates the layout of seed {seen[layout]}")
            seen[layout] = seed
    finally:
        env.close()


def play(adapter, directory, seed, arm, args):
    state = directory / "state"
    state.mkdir(parents=True)
    episode_path = state / "episode.json"
    episode = dict(game=GAME, seed=seed, name=f"lava-{seed}", steps=[], routes=True, limit=args.steps)
    if arm == "with_hint":
        episode["experience"] = VERSION
    write_json(episode_path, episode)
    env = dict(os.environ, GAMEAGENT_ROOT=str(state), GAMEAGENT_HOME=str(directory / "runtime"))
    with (directory / "worker.log").open("w") as log:
        proc = subprocess.Popen([sys.executable, str(PROJECT / "run.py"), "--adapter", "doorworld"],
                                env=env, stdout=log, stderr=subprocess.STDOUT, **NEW_PROCESS_GROUP)
        try:
            deadline = time.monotonic() + args.seconds
            while not outcome(json.loads(episode_path.read_text())):
                if proc.poll() is not None:
                    raise RuntimeError(f"Worker exited before game end; see {log.name}")
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Time limit before game end; see {log.name}")
                time.sleep(.2)
        finally:
            # Stop the worker and its model/observation processes even on Ctrl+C.
            stop_process_group(proc)
    episode, game, _ = adapter.restore(state)
    game.close()
    return dict(seed=seed, arm=arm, outcome=outcome(episode), steps=len(episode["steps"]))


def summarize(results):
    totals = {}
    for arm in ("baseline", "with_hint"):
        runs = [item for item in results if item["arm"] == arm]
        wins = sum(r["outcome"] == "win" for r in runs)
        totals[arm] = dict(episodes=len(runs), wins=wins, win_rate=wins / len(runs),
                           deaths=sum(r["outcome"] == "death" for r in runs),
                           mean_native_steps=sum(r["steps"] for r in runs) / len(runs))
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, nargs="+", default=[1000, 1001, 1003, 1004])
    parser.add_argument("--repeats", type=int, default=1, help="Pairs per seed")
    parser.add_argument("--steps", type=int, default=35, help="Native action budget per episode")
    parser.add_argument("--seconds", type=int, default=180, help="Wall-clock limit per episode")
    args = parser.parse_args()
    if min(args.steps, args.seconds, args.repeats) < 1 or min(args.seeds) < 0:
        parser.error("Budgets and repeat count must be positive; seeds must be nonnegative")
    if not (os.getenv("GAMEAGENT_API_KEY") or os.getenv("DEEPSEEK_API_KEY")):
        parser.error("Set GAMEAGENT_API_KEY or DEEPSEEK_API_KEY for live model play")
    adapter = adapter_for("doorworld")
    check_maps(adapter, args.seeds)
    local = PROJECT / "local"
    local.mkdir(exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="paired-lava-", dir=local))
    print(f"Saving paired episodes to {output}", flush=True)
    results = []
    report = dict(model=os.getenv("GAMEAGENT_MODEL", "deepseek-flash"), game=GAME,
                  experience=VERSION, **vars(args), episodes=results)
    report_path = output / "report.json"
    write_json(report_path, report)
    for repeat in range(args.repeats):
        for index, seed in enumerate(args.seeds):
            arms = ("baseline", "with_hint")
            if (index + repeat) % 2:
                arms = arms[::-1]
            for arm in arms:
                directory = output / f"r{repeat + 1}-{seed}-{arm}"
                try:
                    result = play(adapter, directory, seed, arm, args)
                except (RuntimeError, OSError, ValueError, AssertionError) as error:
                    report["incomplete"] = dict(repeat=repeat + 1, seed=seed, arm=arm,
                                                directory=directory.name, reason=str(error))
                    write_json(report_path, report)
                    raise
                results.append(dict(repeat=repeat + 1, directory=directory.name, **result))
                write_json(report_path, report)
                print(f"  {seed} {arm}: {result['outcome']} in {result['steps']} steps", flush=True)
    report["summary"] = summarize(results)
    write_json(report_path, report)
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(str(exc))
