#!/usr/bin/env python3
"""Deterministic verification solver driving Shapez CE strictly via RSIGames-Play's exchange()."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
sys.path.insert(0, str(PROJECT / "runtime"))

from environment import adapter_for, exchange  # noqa: E402

_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_post(url, payload, timeout=12.0):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with _DIRECT_OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_get(url, timeout=3.0):
    with _DIRECT_OPENER.open(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def wait_for_bridge(bridge_url, timeout_s=25.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            data = http_get(f"{bridge_url}/health", timeout=2.0)
            if data.get("ready"):
                return data
        except Exception:
            pass
        time.sleep(0.4)
    raise RuntimeError(f"Shapez CE bridge at {bridge_url} did not become ready within {timeout_s}s")


def step(adapter, root, action_id, subgoal=""):
    view = exchange(adapter, root)
    if not view.get("ready"):
        raise RuntimeError(f"Observation not ready: {view}")
    available = {a["id"] for a in view["actions"]}
    if action_id not in available:
        raise RuntimeError(f"Action {action_id!r} not in available actions: {sorted(available)[:12]} ...")
    req = {
        "id": str(uuid.uuid4()),
        "action": action_id,
        "session": view["session"],
        "goal": view["goal"],
        "revision": view["revision"],
        "expires_at": view["observed_at"] + view["valid_for"],
        "subgoal": subgoal or action_id,
    }
    receipt = exchange(adapter, root, req)
    if receipt.get("status") != "completed":
        raise RuntimeError(f"Action {action_id} failed: {receipt}")
    return receipt


def build_pipeline_for_shape(adapter, root, target_shape):
    """Build one complete production line for target_shape and connect it to the Hub."""
    if target_shape in ("CuCuCuCu", "RuRuRuRu", "SuSuSuSu"):
        r = step(adapter, root, f"tap_shape:{target_shape}")
        step(adapter, root, f"connect_hub:{r['port_id']}")
        return r["port_id"]

    if target_shape == "----CuCu":
        m = step(adapter, root, "tap_shape:CuCuCuCu")
        c = step(adapter, root, f"attach:{m['port_id']}:cutter")
        left_p, right_p = f"{c['node_id']}:left", f"{c['node_id']}:right"
        step(adapter, root, f"attach:{right_p}:trash")
        step(adapter, root, f"connect_hub:{left_p}")
        return left_p

    if target_shape == "RuRu----":
        m = step(adapter, root, "tap_shape:RuRuRuRu")
        c = step(adapter, root, f"attach:{m['port_id']}:cutter")
        left_p, right_p = f"{c['node_id']}:left", f"{c['node_id']}:right"
        step(adapter, root, f"attach:{left_p}:trash")
        step(adapter, root, f"connect_hub:{right_p}")
        return right_p

    if target_shape == "Cu----Cu":
        m = step(adapter, root, "tap_shape:CuCuCuCu")
        c = step(adapter, root, f"attach:{m['port_id']}:cutter")
        left_p, right_p = f"{c['node_id']}:left", f"{c['node_id']}:right"
        step(adapter, root, f"attach:{right_p}:trash")
        rot = step(adapter, root, f"attach:{left_p}:rotator_cw")
        out_p = f"{rot['node_id']}:out"
        step(adapter, root, f"connect_hub:{out_p}")
        return out_p

    if target_shape == "Cu------":
        m = step(adapter, root, "tap_shape:CuCuCuCu")
        c1 = step(adapter, root, f"attach:{m['port_id']}:cutter")
        l1, r1 = f"{c1['node_id']}:left", f"{c1['node_id']}:right"
        step(adapter, root, f"attach:{r1}:trash")
        rot = step(adapter, root, f"attach:{l1}:rotator_cw")
        c2 = step(adapter, root, f"attach:{rot['node_id']}:out:cutter")
        l2, r2 = f"{c2['node_id']}:left", f"{c2['node_id']}:right"
        step(adapter, root, f"attach:{l2}:trash")
        step(adapter, root, f"connect_hub:{r2}")
        return r2

    if target_shape == "CrCrCrCr":
        m = step(adapter, root, "tap_shape:CuCuCuCu")
        col = step(adapter, root, "tap_color:red")
        p = step(adapter, root, f"combine:{m['port_id']}+{col['port_id']}:painter")
        out_p = f"{p['node_id']}:out"
        step(adapter, root, f"connect_hub:{out_p}")
        return out_p

    if target_shape == "RbRb----":
        m = step(adapter, root, "tap_shape:RuRuRuRu")
        c = step(adapter, root, f"attach:{m['port_id']}:cutter")
        l1, _r1 = f"{c['node_id']}:left", f"{c['node_id']}:right"
        step(adapter, root, f"attach:{l1}:trash")
        col = step(adapter, root, "tap_color:blue")
        p = step(adapter, root, f"combine:{c['node_id']}:right+{col['port_id']}:painter")
        out_p = f"{p['node_id']}:out"
        step(adapter, root, f"connect_hub:{out_p}")
        return out_p

    if target_shape == "CpCpCpCp":
        m = step(adapter, root, "tap_shape:CuCuCuCu")
        c_red = step(adapter, root, "tap_color:red")
        c_blue = step(adapter, root, "tap_color:blue")
        mix = step(adapter, root, f"combine:{c_red['port_id']}+{c_blue['port_id']}:mixer")
        p = step(adapter, root, f"combine:{m['port_id']}+{mix['node_id']}:out:painter")
        out_p = f"{p['node_id']}:out"
        step(adapter, root, f"connect_hub:{out_p}")
        return out_p

    if target_shape == "ScScScSc":
        m = step(adapter, root, "tap_shape:SuSuSuSu")
        c_green = step(adapter, root, "tap_color:green")
        c_blue = step(adapter, root, "tap_color:blue")
        mix = step(adapter, root, f"combine:{c_green['port_id']}+{c_blue['port_id']}:mixer")
        p = step(adapter, root, f"combine:{m['port_id']}+{mix['node_id']}:out:painter")
        out_p = f"{p['node_id']}:out"
        step(adapter, root, f"connect_hub:{out_p}")
        return out_p

    if target_shape == "CgScScCg":
        m_c = step(adapter, root, "tap_shape:CuCuCuCu")
        c_green = step(adapter, root, "tap_color:green")
        p_cg = step(adapter, root, f"combine:{m_c['port_id']}+{c_green['port_id']}:painter")
        cut_c = step(adapter, root, f"attach:{p_cg['node_id']}:out:cutter")
        step(adapter, root, f"attach:{cut_c['node_id']}:right:trash")
        rot_c = step(adapter, root, f"attach:{cut_c['node_id']}:left:rotator_cw")

        m_s = step(adapter, root, "tap_shape:SuSuSuSu")
        cg2 = step(adapter, root, "tap_color:green")
        cb2 = step(adapter, root, "tap_color:blue")
        mix_cyan = step(adapter, root, f"combine:{cg2['port_id']}+{cb2['port_id']}:mixer")
        p_sc = step(adapter, root, f"combine:{m_s['port_id']}+{mix_cyan['node_id']}:out:painter")
        cut_s = step(adapter, root, f"attach:{p_sc['node_id']}:out:cutter")
        step(adapter, root, f"attach:{cut_s['node_id']}:left:trash")
        rot_s = step(adapter, root, f"attach:{cut_s['node_id']}:right:rotator_cw")

        stk = step(adapter, root, f"combine:{rot_c['node_id']}:out+{rot_s['node_id']}:out:stacker")
        out_p = f"{stk['node_id']}:out"
        step(adapter, root, f"connect_hub:{out_p}")
        return out_p

    raise ValueError(f"Unsupported shape target: {target_shape}")


def wait_for_level_advance(adapter, root, current_level, timeout_s=150.0):
    deadline = time.monotonic() + timeout_s
    last_report = 0.0
    while time.monotonic() < deadline:
        view = exchange(adapter, root)
        facts = view["facts"]
        if facts["level"] > current_level:
            return view
        now = time.monotonic()
        if now - last_report >= 4.0:
            print(
                f"  [Level {facts['level']} | {facts['target_shape']}] "
                f"delivered {facts['delivered']}/{facts['required']}",
                flush=True,
            )
            last_report = now
        time.sleep(0.35)
    raise TimeoutError(f"Timed out waiting to pass Level {current_level}")


def wait_for_shape_deliveries(adapter, root, target_shape, min_count=3, timeout_s=60.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        view = exchange(adapter, root)
        counts = view["facts"].get("delivered_recent_counts") or {}
        if counts.get(target_shape, 0) >= min_count:
            return view
        time.sleep(0.35)
    raise TimeoutError(f"Timed out waiting for {min_count} deliveries of {target_shape}")


def launch_electron(game_dir: Path):
    electron_dir = game_dir / "electron"
    if os.name == "nt":
        exe = electron_dir / "node_modules" / "electron" / "dist" / "electron.exe"
    else:
        exe = electron_dir / "node_modules" / ".bin" / "electron"
    if not exe.is_file():
        raise FileNotFoundError(f"Electron binary not found at {exe}; run prepare.py and build steps first.")
    return subprocess.Popen(
        [str(exe), "."],
        cwd=electron_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge-url", default="http://127.0.0.1:18765")
    parser.add_argument("--game-dir", type=Path, help="Path to prepared shapez-community-edition checkout (for --launch)")
    parser.add_argument("--launch", action="store_true", help="Launch Electron Shapez CE automatically")
    parser.add_argument("--seed", type=int, default=1001)
    parser.add_argument("--speed", type=int, default=32)
    parser.add_argument("--max-level", type=int, default=11, choices=range(1, 12))
    args = parser.parse_args()

    proc = None
    if args.launch:
        if not args.game_dir:
            parser.error("--launch requires --game-dir")
        proc = launch_electron(args.game_dir.resolve())

    try:
        wait_for_bridge(args.bridge_url)
        adapter = adapter_for("shapez")

        local_dir = PROJECT / "local"
        local_dir.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=local_dir) as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(json.dumps({"bridge_url": args.bridge_url}), encoding="utf-8")

            reset_info = http_post(
                f"{args.bridge_url}/reset",
                {"seed": args.seed, "level": 1, "speed": args.speed},
            )
            print(f"Reset game: {reset_info}", flush=True)

            parallel_lines = {1: 2, 2: 2, 3: 2, 4: 2, 5: 3, 6: 3, 7: 3, 8: 3, 9: 3, 10: 3}
            clear_cap = min(args.max_level, 10)
            for lvl in range(1, clear_cap + 1):
                view = exchange(adapter, root)
                facts = view["facts"]
                assert facts["level"] == lvl, f"Expected level {lvl}, got {facts['level']}"
                target = facts["target_shape"]
                print(f"=== Level {lvl}: target={target} ===", flush=True)
                if facts["nodes"]:
                    step(adapter, root, "clear_factory")
                for _ in range(parallel_lines[lvl]):
                    build_pipeline_for_shape(adapter, root, target)
                after = wait_for_level_advance(adapter, root, lvl)
                print(f"Level {lvl} PASSED! Advanced to Level {after['facts']['level']}.", flush=True)

            if args.max_level >= 11:
                view11 = exchange(adapter, root)
                assert view11["facts"]["level"] == 11
                assert view11["facts"]["unlocked"]["stacker"] is True
                print("=== Level 11 Stacker verification: target=CgScScCg ===", flush=True)
                step(adapter, root, "clear_factory")
                build_pipeline_for_shape(adapter, root, "CgScScCg")
                delivered_view = wait_for_shape_deliveries(adapter, root, "CgScScCg", min_count=3)
                print(
                    "Level 11 Stacker VERIFIED! Hub received CgScScCg x "
                    f"{delivered_view['facts']['delivered_recent_counts']['CgScScCg']}",
                    flush=True,
                )

            reset5 = http_post(
                f"{args.bridge_url}/reset",
                {"seed": 2026, "level": 5, "speed": 8},
            )
            view5 = exchange(adapter, root)
            f5 = view5["facts"]
            assert f5["seed"] == 2026 and f5["level"] == 5 and f5["target_shape"] == "Cu----Cu"
            assert f5["unlocked"]["rotator_cw"] is True and f5["unlocked"]["painter"] is False
            print(f"Reset to Level 5 (seed=2026) VERIFIED: {reset5}", flush=True)
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
