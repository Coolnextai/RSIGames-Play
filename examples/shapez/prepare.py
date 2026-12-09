#!/usr/bin/env python3
"""Prepare a clean checkout of shapez-community-edition with the RSIGames-Play AI bridge."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

PINNED_COMMIT = "fb1717a"
HERE = Path(__file__).resolve().parent
BRIDGE_DIR = HERE / "bridge"
PATCH_PATH = HERE / "patches" / "shapez-ce-fb1717a.patch"


def git_output(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--game",
        required=True,
        type=Path,
        help="Path to a local clone/worktree of tobspr-games/shapez-community-edition",
    )
    parser.add_argument(
        "--allow-other-commit",
        action="store_true",
        help=f"Apply even if HEAD is not pinned commit {PINNED_COMMIT}",
    )
    args = parser.parse_args()

    game_dir = args.game.resolve()
    if not (game_dir / "electron" / "package.json").is_file():
        raise SystemExit(f"Not a valid shapez-community-edition repo: {game_dir}")

    head_short = git_output(game_dir, "rev-parse", "--short=7", "HEAD")
    if not head_short.startswith(PINNED_COMMIT) and not args.allow_other_commit:
        raise SystemExit(
            f"Expected shapez-community-edition HEAD {PINNED_COMMIT}, found {head_short}. "
            f"Checkout {PINNED_COMMIT} or pass --allow-other-commit."
        )

    # 1. Copy standalone bridge modules
    electron_dst = game_dir / "electron" / "src" / "ai_bridge_server.ts"
    js_dst_dir = game_dir / "src" / "js" / "game" / "ai_bridge"
    js_dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(BRIDGE_DIR / "ai_bridge_server.ts", electron_dst)
    for name in ("bridge.js", "planner.js", "router.js"):
        shutil.copy2(BRIDGE_DIR / name, js_dst_dir / name)

    # 2. Apply minimal hooks if not already applied
    check = subprocess.run(
        ["git", "-C", str(game_dir), "apply", "--check", str(PATCH_PATH)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if check.returncode == 0:
        subprocess.run(
            ["git", "-C", str(game_dir), "apply", str(PATCH_PATH)],
            check=True,
        )
        patch_status = "applied"
    else:
        reverse_check = subprocess.run(
            ["git", "-C", str(game_dir), "apply", "--reverse", "--check", str(PATCH_PATH)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if reverse_check.returncode == 0:
            patch_status = "already_applied"
        else:
            raise SystemExit(f"Patch {PATCH_PATH} failed cleanly check:\n{check.stderr}")

    print(f"Prepared shapez-community-edition at {game_dir} (HEAD={head_short}, patch={patch_status})")
    if os.name == "nt":
        print("Next build steps (PowerShell / cmd):")
        print(f"  cd {game_dir}")
        print("  npm install && npx gulp --cwd gulp build.standalone.all && npx gulp --cwd gulp js.standalone.prod.build")
        print("  cd electron && npm install && npx tsc")
    else:
        print("Next build steps:")
        print(f"  (cd {game_dir} && npm install && npx gulp --cwd gulp build.standalone.all && npx gulp --cwd gulp js.standalone.prod.build)")
        print(f"  (cd {game_dir / 'electron'} && npm install && npx tsc)")


if __name__ == "__main__":
    main()
