"""Unit tests for the Shapez CE RSIGames-Play adapter."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import uuid

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "runtime"))
from environment import adapter_for, exchange  # noqa: E402


class MockShapezServer:
    def __init__(self):
        self.session = "shapez-mock-1"
        self.revision = 1
        self.nodes = []
        self.receipts = {}
        self.last_result = None
        self.act_calls = 0

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _send(self, code, data):
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/observe":
                    actions = [{"id": "tap_shape:CuCuCuCu", "description": "开采圆形"}]
                    if parent.nodes:
                        actions.append({"id": "connect_hub:N1:out", "description": "接入枢纽"})
                    actions.append({"id": "wait_delivery", "description": "等待交付"})
                    self._send(200, {
                        "ready": True,
                        "session": parent.session,
                        "revision": str(parent.revision),
                        "level": 1,
                        "target_shape": "CuCuCuCu",
                        "delivered": 0,
                        "required": 30,
                        "speed": 8,
                        "seed": 1001,
                        "unlocked": {"miner": True, "cutter": False},
                        "deposits": {"shapes": {"CuCuCuCu": {"total_tiles": 20, "free_tiles": 20}}},
                        "nodes": parent.nodes,
                        "hub_connections": 0,
                        "warnings": [],
                        "actions": actions,
                        "last_result": parent.last_result,
                    })
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                if self.path != "/act":
                    self._send(404, {"error": "not found"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                intent = json.loads(self.rfile.read(length).decode("utf-8"))
                parent.act_calls += 1
                if intent["id"] in parent.receipts:
                    self._send(200, parent.receipts[intent["id"]])
                    return
                if intent["session"] != parent.session or str(intent["revision"]) != str(parent.revision):
                    self._send(200, {
                        "id": intent["id"],
                        "session": intent["session"],
                        "action": intent["action"],
                        "status": "rejected",
                        "reason": "world_changed",
                    })
                    return
                if intent["action"] == "tap_shape:CuCuCuCu":
                    parent.nodes.append({"id": "N1", "kind": "miner"})
                    parent.revision += 1
                    receipt = {
                        "id": intent["id"],
                        "session": parent.session,
                        "action": intent["action"],
                        "status": "completed",
                        "node_id": "N1",
                        "port_id": "N1:out",
                    }
                    parent.receipts[intent["id"]] = receipt
                    parent.last_result = receipt
                    self._send(200, receipt)
                    return
                self._send(200, {
                    "id": intent["id"],
                    "session": intent["session"],
                    "action": intent["action"],
                    "status": "rejected",
                    "reason": "unknown_action",
                })

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ShapezAdapterTest(unittest.TestCase):
    def test_observe_when_bridge_unreachable_returns_not_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(json.dumps({"bridge_url": "http://127.0.0.1:1"}), encoding="utf-8")
            adapter = adapter_for("shapez")
            obs = adapter.observe(root)
            self.assertFalse(obs["ready"])
            self.assertEqual(obs["reason"], "waiting_for_shapez")

    def test_exchange_observe_act_idempotency_and_revision_check(self):
        server = MockShapezServer()
        url = server.start()
        self.addCleanup(server.stop)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(json.dumps({"bridge_url": url}), encoding="utf-8")
            adapter = adapter_for("shapez")

            view = exchange(adapter, root)
            self.assertTrue(view["ready"])
            self.assertGreaterEqual(view["valid_for"], 120)
            self.assertEqual(view["facts"]["target_shape"], "CuCuCuCu")
            self.assertIn("tap_shape:CuCuCuCu", [a["id"] for a in view["actions"]])

            intent_id = str(uuid.uuid4())
            req = {
                "id": intent_id,
                "action": "tap_shape:CuCuCuCu",
                "session": view["session"],
                "goal": view["goal"],
                "revision": view["revision"],
                "expires_at": time.time() + 10,
            }
            receipt = exchange(adapter, root, req)
            self.assertEqual(receipt["status"], "completed")
            self.assertEqual(receipt["port_id"], "N1:out")

            # Repeating the exact same intent ID returns the cached receipt from exchange()
            repeated = exchange(adapter, root, req)
            self.assertEqual(repeated["id"], intent_id)
            self.assertEqual(server.act_calls, 1)

            # Submitting with a stale revision is rejected cleanly
            stale_req = {
                "id": str(uuid.uuid4()),
                "action": "connect_hub:N1:out",
                "session": view["session"],
                "goal": view["goal"],
                "revision": view["revision"],  # stale!
                "expires_at": time.time() + 10,
            }
            rejected = exchange(adapter, root, stale_req)
            self.assertEqual(rejected["status"], "rejected")
            self.assertEqual(rejected["reason"], "observation_changed")


if __name__ == "__main__":
    unittest.main()
