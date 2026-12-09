"""Runtime pieces that must behave the same on POSIX and Windows."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "runtime"))
from environment import child_environment, read_json, write_json
from file_lock import exclusive_lock
from world_feed import WorldFeed

TRY_LOCK = """
import sys
sys.path.insert(0, sys.argv[1])
from file_lock import exclusive_lock
try:
    with exclusive_lock(sys.argv[2], blocking=False):
        pass
except BlockingIOError:
    sys.exit(3)
"""


class PortabilityTest(unittest.TestCase):
    def try_lock_elsewhere(self, path):
        return subprocess.run([sys.executable, "-c", TRY_LOCK, str(PROJECT / "runtime"), str(path)],
                              timeout=30).returncode

    def test_exclusive_lock_excludes_other_processes_until_released(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "worker.lock"
            with exclusive_lock(path, blocking=False):
                self.assertEqual(self.try_lock_elsewhere(path), 3)
            self.assertEqual(self.try_lock_elsewhere(path), 0)
            # The released lock can be taken again in this process.
            with exclusive_lock(path):
                pass

    def test_write_json_replaces_an_existing_file_with_utf8(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "state.json"
            write_json(path, {"goal": "旧目标"})
            write_json(path, {"goal": "把方块送到中心"}, durable=False)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"goal": "把方块送到中心"})
            self.assertEqual([p.name for p in Path(name).iterdir()], ["state.json"])

    def test_write_json_waits_for_a_reader_that_holds_the_file_open(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "status.json"
            write_json(path, {"status": "observing"})
            reader = path.open("rb")  # On Windows this handle blocks os.replace until it closes.
            closer = threading.Timer(.15, reader.close)
            closer.start()
            try:
                write_json(path, {"status": "reviewed"})
            finally:
                closer.join()
                reader.close()
            self.assertEqual(read_json(path), {"status": "reviewed"})

    def test_child_environment_keeps_system_variables(self):
        env = {"PATH": "bin", "SYSTEMROOT": "C:\\Windows", "TEMP": "tmp", "GAMEAGENT_ROOT": "state",
               "GAMEAGENT_API_KEY": "secret"}
        self.assertEqual(child_environment(env, ("GAMEAGENT_ROOT",)),
                         {"GAMEAGENT_ROOT": "state", "PATH": "bin", "SYSTEMROOT": "C:\\Windows", "TEMP": "tmp"})

    def test_world_feed_reads_a_live_adapter_and_restarts_on_content_change(self):
        local = PROJECT / "local"
        local.mkdir(exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix="portability-", dir=local))
        try:
            write_json(root / "fixture.json", {"session": "portable", "revision": 1, "position": 0, "destination": 3})
            # The feed watches this copy; the observer process imports the real sandbox adapter by name.
            source = root / "watched_adapter.py"
            shutil.copy(PROJECT / "adapters/sandbox.py", source)
            env = dict(child_environment(os.environ, ()), GAMEAGENT_ROOT=str(root), GAMEAGENT_ADAPTER="sandbox",
                       GAMEAGENT_PYTHON=sys.executable)
            stop = threading.Event()
            feed = WorldFeed(root, env, stop, source, period=.05)
            feed.thread.start()
            try:
                first = feed.after(0)
                self.assertTrue(first.observation["ready"], first.observation)
                self.assertEqual(first.observation["facts"]["position"], 0)
                reader = feed.reader
                # Same size and timestamp, different bytes: only the checksum can notice this edit.
                stat = source.stat()
                content = source.read_bytes()
                source.write_bytes(content.replace(b"Tiny", b"Tidy", 1))
                os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                later = feed.after(feed.after(first.sequence).sequence)
                self.assertTrue(later.observation["ready"], later.observation)
                self.assertIsNot(feed.reader, reader)
                self.assertIsNotNone(reader.poll())
            finally:
                stop.set()
                feed.close()
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
