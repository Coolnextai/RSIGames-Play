"""Exercise both benchmark arms through the same API and normal gameplay worker."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, patch

from test_smoke import Model

PROJECT = Path(__file__).resolve().parents[1]
if find_spec("minigrid"):
    from benchmarks import paired_play


@unittest.skipUnless(find_spec("minigrid"), "MiniGrid example dependencies are optional")
class PairedPlay(unittest.TestCase):
    def test_seed_split_and_outcomes(self):
        adapter = paired_play.adapter_for("doorworld")
        with self.assertRaisesRegex(ValueError, "duplicates"):
            paired_play.check_maps(adapter, [1002])  # Recreates the training layout.
        for reward, expected in [(0, "death"), (1, "win")]:
            step = dict(terminated=True, truncated=False, reward=reward)
            self.assertEqual(paired_play.outcome(dict(steps=[step], limit=1)), expected)

    def test_polling_reads_utf8_and_retries_windows_sharing_conflicts(self):
        read_text = Path.read_text
        read_bytes = Path.read_bytes
        args = SimpleNamespace(steps=1, seconds=10)
        from environment import read_json, write_json

        for sharing_conflict in (False, True):
            with self.subTest(sharing_conflict=sharing_conflict), tempfile.TemporaryDirectory() as temp:
                directory = Path(temp)
                journal = directory / "state" / "episode.json"
                failures = []

                def receive_action(*command_args, **kwargs):
                    episode = json.loads(read_bytes(journal))
                    episode["steps"] = [dict(terminated=True, truncated=False, reward=1,
                                             saved_subgoal="穿过熔岩区")]
                    write_json(journal, episode)
                    return Mock()

                def legacy_text(path, *args, **kwargs):
                    if path == journal:
                        if sharing_conflict:
                            raise PermissionError("fixture sharing conflict")
                        return read_text(path, encoding="ascii")
                    return read_text(path, *args, **kwargs)

                def shared_bytes(path):
                    if path == journal and sharing_conflict and not failures:
                        failures.append(path)
                        raise PermissionError("fixture sharing conflict")
                    return read_bytes(path)

                adapter = Mock()
                game = Mock()
                adapter.restore.side_effect = lambda state: (read_json(state / journal.name), game, None)
                windows_os = Mock(wraps=os)
                windows_os.name = "nt"
                with (patch.object(paired_play.subprocess, "Popen", side_effect=receive_action),
                      patch.object(paired_play, "stop_process_group") as stop,
                      patch.object(Path, "read_text", legacy_text),
                      patch.object(Path, "read_bytes", shared_bytes),
                      patch("environment.os", windows_os)):
                    result = paired_play.play(adapter, directory, 1000, "baseline", args)

                self.assertEqual(result, dict(seed=1000, arm="baseline", outcome="win", steps=1))
                self.assertEqual(len(failures), int(sharing_conflict))
                stop.assert_called_once()
                game.close.assert_called_once_with()

    def test_live_pair_with_local_model(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        server.tool, server.action, server.payloads = "game_schedule", "forward", []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = dict(GAMEAGENT_API_KEY="local-test-token", GAMEAGENT_MODEL="test-model",
                   GAMEAGENT_MODEL_URL=f"http://127.0.0.1:{server.server_port}/v1")
        try:
            with tempfile.TemporaryDirectory(dir=PROJECT) as temp:
                with patch.dict(os.environ, env), patch.object(paired_play.tempfile, "mkdtemp", return_value=temp):
                    argv = ["paired_play.py", "--seeds", "1000", "--steps", "1", "--seconds", "45"]
                    with patch.object(sys, "argv", argv):
                        paired_play.main()
                report = json.loads((Path(temp) / "report.json").read_text())
                self.assertEqual(len(report["episodes"]), 2)
                # This seed spawns facing lava. Inspect each fresh session's first request.
                first_turns = [p for p in server.payloads
                               if not any(m["role"] == "tool" for m in p["messages"])]
                self.assertEqual(len(first_turns), 2)
                self.assertNotIn("prior_experience", json.dumps(first_turns[0]["messages"]))
                self.assertIn("prior_experience", json.dumps(first_turns[1]["messages"]))
                for run in report["episodes"]:
                    journal = Path(temp) / run["directory"] / "state" / "episode.json"
                    episode = json.loads(journal.read_text())
                    self.assertEqual(episode.get("experience") == "lavagap-v1", run["arm"] == "with_hint")
                    self.assertEqual(episode["steps"][0]["action"], "forward")
                    self.assertEqual(report["summary"][run["arm"]]["mean_native_steps"], 1)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
