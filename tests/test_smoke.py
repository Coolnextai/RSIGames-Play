import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "runtime"))
from environment import read_json  # noqa: E402
from worker_process import WORKER_GROUP, stop_worker  # noqa: E402


def link_directory(link, target):
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi
        # Symbolic links need a privilege on Windows; a directory junction does not.
        _winapi.CreateJunction(str(target), str(link))

class Model(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.payloads.append(payload)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        tool = self.server.tool
        first_call = getattr(self.server, "first_call", None) if len(self.server.payloads) == 1 else None
        if first_call:
            tool = first_call[0]
        use_tool = tool and not any(m["role"] == "tool" for m in payload["messages"])
        delta = {"role": "assistant", "content": "Observation reviewed."}
        if use_tool:
            args = {"action": self.server.action} if tool == "game_schedule" else {}
            if first_call:
                args = first_call[1]
            delta = {"role": "assistant", "tool_calls": [{"index": 0, "type": "function",
                     "id": "mock-call", "function": {"name": tool, "arguments": json.dumps(args)}}]}
        for content, reason in ((delta, None), ({}, "tool_calls" if use_tool else "stop")):
            chunk = {"id": "mock", "model": "test-model", "object": "chat.completion.chunk",
                     "created": int(time.time()), "choices": [{"index": 0, "delta": content, "finish_reason": reason}]}
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class Smoke(unittest.TestCase):
    def run_worker(self, tool=None, alternative=False, continuous=False, fresh=False, model_limits=None,
                   first_observe=None, rejection=None, invalid_call=None):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            for script in ("run.py", "monitor.py"):
                shutil.copy2(PROJECT / script, project / script)
            for directory in ("adapters", "runtime"):
                shutil.copytree(PROJECT / directory, project / directory,
                                ignore=shutil.ignore_patterns("node_modules", "__pycache__"))
            (project / "state").mkdir()
            link_directory(project / "runtime/node_modules", PROJECT / "runtime/node_modules")
            state = project / "state"
            fixture = {"session": "smoke", "revision": 1, "position": 0, "destination": 2}
            (state / "fixture.json").write_text(json.dumps(fixture))
            args = [sys.executable, "run.py"]
            if fresh:
                args.append("--fresh")
            if not continuous:
                args.append("--once")
            if alternative:
                # The second adapter has no fixture, marker, or shared action with the bundled one.
                (state / "fixture.json").unlink()
                (project / "adapters/signalbox.py").write_text(
                    'import json, time\n'
                    'def observe(root):\n'
                    '    return dict(ready=True, observed_at=time.time(), valid_for=60, session="panel",\n'
                    '                revision="dark", goal="Turn on the lamp", facts={"lamp": False},\n'
                    '                actions=[{"id":"light"}])\n'
                    'def act(root, intent):\n'
                    '    receipt = dict(id=intent["id"], session="panel", status="completed", lamp=True)\n'
                    '    (root/"result.json").write_text(json.dumps(receipt))\n'
                    '    return receipt\n')
                args += ["--adapter", "signalbox"]
            server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
            server.payloads = []
            server.tool = tool
            server.first_call = ("game_observe", first_observe) if first_observe else invalid_call
            server.action = "light" if alternative else "advance"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            env = dict(os.environ, GAMEAGENT_API_KEY="local-test-token", GAMEAGENT_MODEL="test-model",
                       GAMEAGENT_MODEL_URL=f"http://127.0.0.1:{server.server_port}/v1",
                       GAMEAGENT_HOME=str(project / "data"), GAMEAGENT_ROOT=str(state),
                       GAMEAGENT_ADAPTER="sandbox", GAMEAGENT_INTERVAL="30" if continuous else "1",
                       PYTHONDONTWRITEBYTECODE="1")
            env.pop("GAMEAGENT_MODEL_CONTEXT_WINDOW", None)
            env.pop("GAMEAGENT_MODEL_TIMEOUT_MS", None)
            env.pop("GAMEAGENT_MODEL_MAX_TOKENS", None)
            if server.first_call:
                env.pop("GAMEAGENT_INTERVAL", None)
            if model_limits is not None:
                context_window, timeout_ms, max_tokens = model_limits
                env.update(GAMEAGENT_MODEL_CONTEXT_WINDOW=str(context_window),
                           GAMEAGENT_MODEL_TIMEOUT_MS=str(timeout_ms), GAMEAGENT_MODEL_MAX_TOKENS=str(max_tokens))
            try:
                if continuous:
                    worker = subprocess.Popen(args, cwd=project, env=env, **WORKER_GROUP)
                    try:
                        deadline = time.monotonic() + 20
                        while time.monotonic() < deadline and worker.poll() is None:
                            path = project / "data/status.json"
                            if path.exists() and read_json(path).get("reason") == "goal_completed":
                                break
                            time.sleep(.1)
                        else:
                            self.fail("worker did not reach its observed goal")
                        self.assertEqual(read_json(state / "fixture.json")["position"], 2)
                        expected = 3 if server.first_call else 2
                        if invalid_call:
                            # Pi reports validation to the model before its text-only reply settles this round.
                            expected += 1
                            self.assertTrue(any(m["role"] == "tool" for m in server.payloads[1]["messages"]))
                        self.assertEqual(len(server.payloads), expected)
                        if server.first_call:
                            self.assertIn(rejection, json.dumps(server.payloads[-2]["messages"]))
                        snapshots = [json.loads(part["text"]) for msg in server.payloads[-1]["messages"]
                                     if isinstance(msg.get("content"), list) for part in msg["content"]
                                     if part.get("text","").startswith('{"游戏快照"')]
                        self.assertEqual(snapshots[-1]["最近已执行动作"], [{"action":"advance"}])
                    finally:
                        stop_worker(worker)
                    self.assertEqual(read_json(path)["status"], "stopped")
                    return
                proc = subprocess.run(args, cwd=project, env=env, capture_output=True, text=True, encoding="utf-8", timeout=35)
            finally:
                server.shutdown()
                server.server_close()
            if fresh:
                self.assertEqual(read_json(state / "fixture.json"), fixture)
                state, = (project / "local").glob("sandbox-*")
                self.assertEqual(read_json(state / "fixture.json")["session"], state.name)
            status_path = project / "data/status.json"
            self.assertEqual(proc.returncode, 0, (proc.stderr, status_path.read_text() if status_path.exists() else ""))
            status = read_json(status_path)
            self.assertEqual(status["status"], "reviewed")
            config = project / "data/config"
            model = read_json(config / "models.json")["providers"]["gameagent"]["models"][0]
            settings = read_json(config / "settings.json")
            expected_context, expected_timeout, expected_tokens = model_limits or (131_072, 12_000, 1024)
            self.assertEqual(model["contextWindow"], expected_context)
            self.assertEqual(model["maxTokens"], expected_tokens)
            self.assertEqual(settings["httpIdleTimeoutMs"], expected_timeout)
            self.assertEqual(settings["retry"]["provider"]["timeoutMs"], expected_timeout)
            payload = server.payloads[0]
            self.assertIn("游戏快照", json.dumps(payload["messages"], ensure_ascii=False))
            self.assertEqual({t["function"]["name"] for t in payload["tools"]}, {"game_schedule", "game_observe"})
            if alternative:
                self.assertIn("Turn on the lamp", json.dumps(payload))
                self.assertNotIn("Move the marker", json.dumps(payload))
                self.assertTrue(read_json(state / "result.json")["lamp"])
            elif tool == "game_schedule":
                self.assertEqual(read_json(state / "fixture.json")["position"], 1)
            if tool == "game_observe":
                self.assertGreaterEqual(len(server.payloads), 2)
            elif tool == "game_schedule":
                self.assertEqual(len(server.payloads), 1)
            self.check_monitor(project, env, status["run_id"], tool)

    def check_monitor(self, project, env, run_id, tool):
        monitor = subprocess.Popen([sys.executable, "monitor.py"], cwd=project, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            address = monitor.stdout.readline().strip().rstrip("/")
            def get(endpoint):
                with urllib.request.urlopen(address + endpoint, timeout=3) as response:
                    return json.load(response)
            self.assertTrue(get("/api/events")["events"])
            self.assertIn(run_id, [r["run_id"] for r in get("/api/history")["rounds"]])
            events = get("/api/round?run_id=" + run_id)["events"]
            phases = [e["phase"] for e in events]
            for phase in ("prefetch_start", "prefetch_end", "model_start", "model_end", "round_end"):
                self.assertIn(phase, phases)
            if tool:
                event = next(e for e in events if e["phase"] == "tool_end")
                self.assertEqual(event["summary"]["tool"], tool)
                self.assertEqual(event["summary"]["status"], "completed" if tool == "game_schedule" else "success")
        finally:
            monitor.terminate()
            monitor.communicate(timeout=5)

    def test_observe_only(self):
        self.run_worker()

    def test_explicit_observation(self):
        self.run_worker("game_observe")

    def test_fresh_action(self):
        self.run_worker("game_schedule", fresh=True)

    def test_action(self):
        self.run_worker("game_schedule")

    def test_model_limits_override_defaults(self):
        self.run_worker("game_schedule", model_limits=(8192, 120_000, 4096))

    def test_invalid_model_limits(self):
        arguments = (("GAMEAGENT_MODEL_CONTEXT_WINDOW", "0"), ("GAMEAGENT_MODEL_TIMEOUT_MS", "12s"),
                     ("GAMEAGENT_MODEL_MAX_TOKENS", "-1"))
        for name, value in arguments:
            with self.subTest(name=name, value=value):
                env = dict(os.environ, GAMEAGENT_MODEL_CONTEXT_WINDOW="8192", GAMEAGENT_MODEL_TIMEOUT_MS="12000",
                           GAMEAGENT_MODEL_MAX_TOKENS="1024")
                env[name] = value
                proc = subprocess.run([sys.executable, "run.py", "--once"], cwd=PROJECT, env=env,
                                      capture_output=True, text=True, encoding="utf-8", timeout=5)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(f"{name} 必须是正整数", proc.stderr)

    def test_replace_adapter_without_core_changes(self):
        self.run_worker("game_schedule", alternative=True)

    def test_persistent_session_reaches_goal(self):
        self.run_worker("game_schedule", continuous=True)

    def test_unavailable_wait_condition_does_not_park_the_worker(self):
        self.run_worker("game_schedule", continuous=True,
                        first_observe={"assessment": "Waiting for input.", "wait_for": "input"},
                        rejection="wait_condition_changed")

    def test_timer_without_an_assessment_does_not_park_the_worker(self):
        self.run_worker("game_schedule", continuous=True, first_observe={"recheck_after_s": 1},
                        rejection="assessment_required")

    def test_schedule_rejected_by_pi_before_execution_does_not_park_the_worker(self):
        self.run_worker("game_schedule", continuous=True, invalid_call=("game_schedule", {"choice": 0}),
                        rejection="schedule_not_executed")

    def test_timer_rejected_by_pi_before_execution_does_not_park_the_worker(self):
        self.run_worker("game_schedule", continuous=True, invalid_call=("game_observe", {"assessment": "Wait.", "recheck_after_s": 0}),
                        rejection="observation_not_executed")

    def test_external_directory(self):
        env = dict(os.environ, GAMEAGENT_ROOT="/tmp")
        proc = subprocess.run([sys.executable, "run.py"], cwd=PROJECT, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("独立项目内", proc.stderr)
