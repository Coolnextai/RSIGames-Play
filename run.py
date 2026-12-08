#!/usr/bin/env python3
"""Launch one local GameAgent worker. The selected adapter owns game I/O."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

PROJECT = Path(__file__).resolve().parent
RUNTIME = PROJECT / "runtime"
sys.path.insert(0, str(RUNTIME))
from environment import adapter_for, inside, write_json
from persistent_gameagent import serve


def positive_env_int(parser, name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        parser.error(f"{name} 必须是正整数")
    if value <= 0:
        parser.error(f"{name} 必须是正整数")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", default=os.getenv("GAMEAGENT_ADAPTER", "sandbox"))
    parser.add_argument("--once", action="store_true", help="Run one observation/decision cycle")
    parser.add_argument("--fresh", action="store_true",
                        help="Start a new bundled example under local/ (sandbox, taxi, doorworld)")
    args = parser.parse_args()
    context_window = positive_env_int(parser, "GAMEAGENT_MODEL_CONTEXT_WINDOW", 131_072)
    model_timeout_ms = positive_env_int(parser, "GAMEAGENT_MODEL_TIMEOUT_MS", 12_000)
    home = inside(PROJECT, os.getenv("GAMEAGENT_HOME", PROJECT / "data"))
    if not args.fresh:
        state = inside(PROJECT, os.getenv("GAMEAGENT_ROOT", PROJECT / "state"))
        if state == home or state in home.parents or home in state.parents:
            parser.error("运行数据和环境状态目录必须分开")
    adapter = adapter_for(args.adapter)
    key = os.getenv("GAMEAGENT_API_KEY") or os.getenv("DEEPSEEK_API_KEY")
    if not key:
        parser.error("请设置 GAMEAGENT_API_KEY 或 DEEPSEEK_API_KEY")
    if not (RUNTIME / "node_modules/.bin/pi").exists():
        parser.error("请先在 runtime 目录运行 npm ci")
    if args.fresh:
        fixtures = {"sandbox": ("fixture.json", {"position": 0, "destination": 3, "revision": 1}),
                    "taxi": ("episode.json", PROJECT / "examples/taxi/episode.json"),
                    "doorworld": ("episode.json", PROJECT / "examples/minigrid/worlds/door-key-8x8.json")}
        if args.adapter not in fixtures:
            parser.error("--fresh supports the bundled sandbox, taxi and doorworld examples")
        filename, template = fixtures[args.adapter]
        seed = json.loads(template.read_text(encoding="utf-8")) if isinstance(template, Path) else template
        local = inside(PROJECT, PROJECT / "local")
        if local == home or home in local.parents:
            parser.error("GAMEAGENT_HOME must be separate from fresh state directories")
        local.mkdir(mode=0o700, exist_ok=True)
        state = Path(tempfile.mkdtemp(prefix=args.adapter + "-", dir=local))
        seed["session" if args.adapter == "sandbox" else "name"] = state.name
        write_json(state / filename, seed)
        print(f"Game state: {state}", flush=True)
    for directory in (state, home):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Lock both resources before changing shared configuration or starting a model session.
    with (state / ".gameagent.lock").open("a") as world_lock, (home / "worker.lock").open("a") as worker_lock:
        for lock in (world_lock, worker_lock):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.error("已有 GameAgent 使用此状态目录或会话目录")
        model = os.getenv("GAMEAGENT_MODEL", "deepseek-flash")
        config = home / "config"
        config.mkdir(mode=0o700, exist_ok=True)
        base_url = os.getenv("GAMEAGENT_MODEL_URL", "https://api.deepseek.com")
        # Pi sends DeepSeek's explicit thinking toggle only for a reasoning-capable model.
        provider = {"baseUrl": base_url,
                    "api": "openai-completions", "apiKey": "$GAMEAGENT_API_KEY",
                    "models": [{"id": model, "name": model, "input": ["text"], "reasoning": urlsplit(base_url).hostname == "api.deepseek.com",
                                "contextWindow": context_window, "maxTokens": 1024}]}
        write_json(config / "models.json", {"providers": {"gameagent": provider}})
        settings_file = config / "settings.json"
        settings = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else {}
        # Bound both the wait for headers and silence after a streaming response starts.
        settings["httpIdleTimeoutMs"] = model_timeout_ms
        retry = settings.setdefault("retry", {})
        retry["enabled"] = False
        # The worker retries from a fresh observation after backoff.
        retry.setdefault("provider", {}).update(timeoutMs=model_timeout_ms, maxRetries=0)
        write_json(settings_file, settings)
        env = dict(os.environ, GAMEAGENT_API_KEY=key, GAMEAGENT_HOME=str(home),
                   GAMEAGENT_ROOT=str(state), GAMEAGENT_ADAPTER=args.adapter,
                   GAMEAGENT_PYTHON=sys.executable, PI_CODING_AGENT_DIR=str(config),
                   GAMEAGENT_PROMPT_CLOCK=str(home / "round.json"),
                   GAMEAGENT_TRACE_DIR=str(home / "flow-trace"))
        return serve(home, adapter, model, env, args.once)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(str(error))
