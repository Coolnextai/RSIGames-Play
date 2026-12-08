#!/usr/bin/env python3
"""Launch one local GameAgent worker. The selected adapter owns game I/O."""
import argparse
from contextlib import ExitStack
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
from file_lock import exclusive_lock
from persistent_gameagent import PI_PACKAGE, serve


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
    max_tokens = positive_env_int(parser, "GAMEAGENT_MODEL_MAX_TOKENS", 1024)
    home = inside(PROJECT, os.getenv("GAMEAGENT_HOME", PROJECT / "data"))
    if not args.fresh:
        state = inside(PROJECT, os.getenv("GAMEAGENT_ROOT", PROJECT / "state"))
        if state == home or state in home.parents or home in state.parents:
            parser.error("运行数据和环境状态目录必须分开")
    adapter = adapter_for(args.adapter)
    key = os.getenv("GAMEAGENT_API_KEY") or os.getenv("DEEPSEEK_API_KEY")
    if not key:
        parser.error("请设置 GAMEAGENT_API_KEY 或 DEEPSEEK_API_KEY")
    if not (PI_PACKAGE / "package.json").exists():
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
    with ExitStack() as locks:
        for lock in (state / ".gameagent.lock", home / "worker.lock"):
            try:
                locks.enter_context(exclusive_lock(lock, blocking=False))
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
                                "contextWindow": context_window, "maxTokens": max_tokens}]}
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
    # Messages are Chinese; a Windows pipe would otherwise use a legacy code page and escape them.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(str(error))
