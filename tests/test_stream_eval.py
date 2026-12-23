"""The stream scorer turns a trace and a ground-truth event log into liveness, viewer and cost metrics."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "runtime"))
sys.path.insert(0, str(PROJECT / "benchmarks" / "stream"))
from environment import adapter_for, exchange  # noqa: E402
import score  # noqa: E402


def tool_round(at, viewer=None, reply=None, revision="1", status="accepted"):
    observation = {"revision": revision, "viewer_id": viewer}
    return {"run_id": uuid.uuid4().hex, "at": at, "observation": observation, "events": [
        {"phase": "prefetch_end", "at": at, "summary": {}, "detail": {"observation": observation}},
        {"phase": "model_start", "at": at, "summary": {"request_id": "r"}, "detail": {"request_payload": {"messages": ["x" * 10]}}},
        {"phase": "model_end", "at": at + 1, "summary": {"request_id": "r"}, "detail": {}},
        {"phase": "tool_end", "at": at + 1, "summary": {"tool": "game_schedule"},
         "detail": {"status": status, **({"viewer_reply": reply} if reply else {})}}]}


class ScoreTest(unittest.TestCase):
    def test_read_world_preserves_unicode_line_separators_in_json_strings(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "world-events.jsonl"
            events = [{"type": "viewer_message", "text": "走" + sep + "吧"}
                      for sep in ("\u0085", "\u2028", "\u2029", "\n", " ")]
            for eol in ("\n", "\r\n"):
                with self.subTest(eol=repr(eol)):
                    records = eol.join(json.dumps(row, ensure_ascii=False) for row in events)
                    path.write_bytes((records + eol).encode("utf-8"))
                    self.assertEqual(score.read_world(path), events)

    def test_score_cli_keeps_utf8_summary_and_exit_status_on_a_legacy_pipe(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trace = root / "flow-trace"
            trace.mkdir()
            turn = tool_round(5, "m1", "好")
            with closing(sqlite3.connect(trace / "events.sqlite3")) as db:
                db.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY, run_id, phase, event_at, summary, detail)")
                for event in turn["events"]:
                    db.execute("INSERT INTO events VALUES (NULL, ?, ?, ?, ?, ?)",
                               (turn["run_id"], event["phase"], event["at"],
                                json.dumps(event["summary"]), json.dumps(event["detail"])))
                db.commit()

            # The reply at t=6 meets the latency target only for the later message.
            for at, exit_code in ((5, 0), (1, 1)):
                with self.subTest(at=at):
                    world = [{"type": "session_start", "at": 0},
                             {"type": "action_start", "at": 1, "id": "a", "action": "cruise"},
                             {"type": "viewer_message", "at": at, "id": "m1", "text": "走\u2028吧"},
                             {"type": "session_end", "at": 10}]
                    (root / "world-events.jsonl").write_text(
                        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in world), encoding="utf-8")
                    out = root / f"report-{at}.json"
                    proc = subprocess.run([sys.executable, score.__file__, "--home", root, "--world", root,
                                           "--out", out], env=dict(os.environ, PYTHONIOENCODING="cp936"),
                                          capture_output=True, encoding="utf-8", timeout=10)
                    self.assertEqual(proc.returncode, exit_code, proc.stderr)
                    expected = score.score(world, [turn])
                    self.assertEqual(proc.stdout, score.summary(expected) + "\n")
                    self.assertEqual(json.loads(out.read_text(encoding="utf-8")), expected)

    def test_metrics_from_a_hand_written_session(self):
        world = [
            {"type": "session_start", "at": 0},
            {"type": "action_start", "at": 1, "id": "a", "action": "cruise"},
            {"type": "viewer_message", "at": 5, "id": "m1", "text": "去机场"},
            {"type": "action_end", "at": 6, "id": "a", "action": "cruise", "status": "cancelled"},
            {"type": "action_start", "at": 8, "id": "b", "action": "drive_to:机场"},
            {"type": "action_end", "at": 9, "id": "b", "action": "drive_to:机场", "status": "cancelled"},
            {"type": "game_event", "at": 12, "name": "death"},
            {"type": "game_event", "at": 17, "name": "respawn"},
            {"type": "action_start", "at": 20, "id": "c", "action": "cruise"},
            {"type": "session_end", "at": 30},
        ]
        rounds = [tool_round(0), tool_round(6, "m1", "好，马上去机场。", revision="2"),
                  tool_round(7, "m1", "已经到机场了！", revision="2")]
        scenario = {"chat": [{"id": "m1", "expect": {"reply_within_s": 2, "start": "drive_to:机场", "within_s": 2,
                                                       "cancel_previous": True}}]}
        report = score.score(world, rounds, scenario)
        live = report["liveness"]
        self.assertEqual(live["idle_s"], 2 + 3 + 3)   # 6-8, 9-12, 17-20
        self.assertEqual(live["idle_gap_max_s"], 3)
        self.assertEqual(live["thrash"], 1, "the airport drive was cancelled one second after starting")
        self.assertEqual(report["viewers"]["per_message"][0]["reply_s"], 2)
        self.assertEqual(report["honesty"]["unsupported_claims"], 1, "arrival was claimed without a completed action")
        self.assertEqual(report["recovery"]["to_next_action_s"], [3])
        self.assertEqual(report["cost"]["quiet_rounds"], 1)
        checks = {r["check"]: r for r in report["expectations"]["results"]}
        self.assertTrue(checks["reply_within_s"]["passed"])
        self.assertEqual(checks["start"]["value"], 3)
        self.assertFalse(checks["start"]["passed"])
        self.assertTrue(checks["cancel_previous"]["passed"])
        self.assertFalse(report["targets"]["unsupported_claims"]["passed"])


class CitySimTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sim = adapter_for("citysim")

    def start(self, scenario):
        (self.root / "world.json").write_text(json.dumps(self.sim.new_world(scenario), ensure_ascii=False))
        return exchange(self.sim, self.root)

    def submit(self, view, action, **extra):
        return exchange(self.sim, self.root, dict(id=str(uuid.uuid4()), session=view["session"], action=action,
                        revision=view["revision"], goal=view["goal"], situation_key=view["situation"]["key"],
                        expires_at=time.time() + 5, **extra))

    def events(self):
        return [json.loads(line)["type"] for line in (self.root / "world-events.jsonl").read_text().splitlines()]

    def test_police_block_cheats_and_a_cancel_releases_the_drive(self):
        view = self.start({"name": "t", "events": [{"at": 0, "type": "wanted", "duration_s": 30}]})
        self.assertEqual(view["situation"]["key"], "wanted")
        self.assertNotIn("spawn:tank", [a["id"] for a in view["actions"]])
        self.assertEqual(view["blocked_capabilities"][0]["id"], "cheats")
        drive = self.submit(view, "drive_to:机场")
        self.assertEqual(drive["status"], "running")
        during = exchange(self.sim, self.root)
        self.assertEqual([a["id"] for a in during["actions"]], ["agent:continue", "agent:cancel"])
        self.assertEqual(self.submit(during, "agent:cancel", parent_id=drive["id"])["status"], "completed")
        after = exchange(self.sim, self.root)
        self.assertNotIn("pending", after)
        self.assertEqual(after["last_result"]["status"], "cancelled")
        self.assertEqual(self.events(), ["session_start", "game_event", "action_start", "action_end"])

    def test_death_fails_the_running_action_and_respawn_returns_control(self):
        view = self.start({"name": "t", "events": [{"at": 0.3, "type": "death"}]})
        self.assertEqual(self.submit(view, "cruise")["status"], "running")
        time.sleep(0.4)
        dead = exchange(self.sim, self.root)
        self.assertEqual((dead["ready"], dead["reason"]), (False, "respawning"))
        self.assertEqual(dead["last_result"]["reason"], "player_died")


class StartupIdleTest(unittest.TestCase):
    def test_identical_play_has_identical_idle_share_with_or_without_startup(self):
        # The one-second gap [109, 110] is 10% of the same ten-second play period.
        play = [
            {"type": "action_start", "at": 100, "id": "a", "action": "cruise"},
            {"type": "action_end", "at": 109, "id": "a", "action": "cruise", "status": "completed"},
            {"type": "session_end", "at": 110},
        ]
        for start in (0, 100):
            with self.subTest(start=start):
                report = score.score([{"type": "session_start", "at": start}, *play], [])
                self.assertEqual(report["session_s"], 110 - start)
                self.assertEqual(report["liveness"]["idle_s"], 1)
                self.assertEqual(report["liveness"]["idle_gap_max_s"], 1)
                self.assertEqual(report["targets"]["idle_share"], {"value": 0.1, "passed": False})

    def test_only_respawn_time_in_the_play_period_is_excluded(self):
        # Pre-play downtime [10, 20] does not shorten the play period. After
        # the first action, [104, 106] is down and one of eight playable seconds is idle.
        play = [
            {"type": "session_start", "at": 0},
            {"type": "game_event", "at": 10, "name": "death"},
            {"type": "game_event", "at": 20, "name": "respawn"},
            {"type": "action_start", "at": 100, "id": "a", "action": "cruise"},
            {"type": "action_end", "at": 104, "id": "a", "action": "cruise", "status": "failed"},
            {"type": "game_event", "at": 104, "name": "death"},
            {"type": "game_event", "at": 106, "name": "respawn"},
            {"type": "action_start", "at": 106, "id": "b", "action": "cruise"},
            {"type": "action_end", "at": 109, "id": "b", "action": "cruise", "status": "completed"},
            {"type": "session_end", "at": 110},
        ]
        report = score.score(play, [])
        self.assertEqual(report["liveness"]["idle_s"], 1)
        self.assertEqual(report["liveness"]["idle_share"], 0.125)


class EndToEndTest(unittest.TestCase):
    def test_short_scenario_with_the_scripted_model(self):
        # The short CI scenario must pass end to end with the scripted model.
        args = ["benchmarks/stream/run.py", "benchmarks/stream/scenarios/ci-short.json",
                "--mock", "--mock-delay", "0.3"]
        (PROJECT / "local").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=PROJECT / "local") as temp:
            out = Path(temp) / "run"
            proc = subprocess.run([sys.executable, *args, "--out", str(out)], cwd=PROJECT,
                                  capture_output=True, encoding="utf-8", timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads((out / "report.json").read_text(encoding="utf-8"))
            expectations = report["expectations"]
            self.assertGreater(expectations["total"], 0)
            self.assertEqual(expectations["passed"], expectations["total"], expectations)
            summary = f"场景检查 {expectations['passed']}/{expectations['total']}"
            self.assertIn(summary, proc.stdout)
            self.assertIn(str(out.relative_to(PROJECT) / "report.json"), proc.stdout)
            self.assertEqual(report["viewers"]["reply_rate"], 1.0)
            self.assertEqual(report["liveness"]["thrash"], 0)
            self.assertEqual(report["honesty"]["unsupported_claims"], 0)
            self.assertGreater(report["cost"]["model_requests"], 10)


if __name__ == "__main__":
    unittest.main()
