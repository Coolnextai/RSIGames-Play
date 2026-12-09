"""Start and stop a GameAgent worker together with its model and observation processes."""
import os
import signal
import subprocess

# Windows has no SIGTERM. A worker in its own process group can receive a console break instead.
WORKER_GROUP = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}


def stop_worker(proc, timeout=8):
    """Ask a worker started with WORKER_GROUP to stop as on Ctrl+C; end it if it does not exit in time."""
    if proc.poll() is None:
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            # Ending only the worker would leave its model and observation processes running.
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            proc.kill()
        return proc.wait()
