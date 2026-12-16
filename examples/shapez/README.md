# Shapez CE Adapter Example

[简体中文](README.zh-CN.md)

This directory packages a reproducible open-source factory-building benchmark environment for `RSIGames-Play` built on **`shapez-community-edition`** (`shapez 1`), running unmodified core `RSIGames-Play` runtime loops through `adapters/shapez.py`.

## Game Version, Platform & License

- **Upstream game**: [`tobspr-games/shapez-community-edition`](https://github.com/tobspr-games/shapez-community-edition)
- **Pinned commit**: `fb1717a` (Electron desktop build)
- **Platforms**: Cross-platform Electron + Node.js (`win32`, `linux`, `darwin`); verified end-to-end on native Windows 11 (Python 3.12 + Node 24)
- **License**: `shapez-community-edition` is licensed under **GPL-3.0**. The bridge sources in `examples/shapez/bridge/` and the patch in `examples/shapez/patches/` import or modify shapez code, so they are distributed under **GPL-3.0-only** ([license text](LICENSE.GPL-3.0.txt)) and carry SPDX headers. They are not covered by the repository's Apache-2.0 license. `prepare.py` applies them onto your local clone of `shapez-community-edition`. The adapter `adapters/shapez.py`, `prepare.py`, `solver.py` and the rest of this directory talk to the game only over HTTP or Git and remain under Apache-2.0.

## Control Layer Architecture

Rather than issuing pixel-level mouse drags for hundreds of individual conveyor tiles, the in-game bridge exposes a **logical production-line port DAG** while delegating physical placement and routing to the game engine:

- `bridge/router.js`: Scans nearby shape/color deposits (`DepositScanner`), finds conflict-free building pads (`findFreeProcessingOrigins`), and routes belts via **A\*** with automatic underground tunnels (`tunnel`) when unlocked and reserved buffer tiles around unconnected ports/Hub entries.
- `bridge/planner.js`: Tracks logical nodes (`N1`, `N2`, ...), port expectations (`CuCuCuCu`, `----CuCu`, etc.), unlock progression, idempotent receipts (`receiptsById`), and action candidates (`tap_shape`, `tap_color`, `attach`, `combine`, `connect_hub`, `demolish`, `clear_factory`, `wait_delivery`).
- `bridge/ai_bridge_server.ts`: Local HTTP bridge on `127.0.0.1:18765` forwarding `/health`, `/observe`, `/act`, `/reset`, and `/speed` over Electron IPC with `backgroundThrottling: false`.
- `adapters/shapez.py`: Stateless HTTP adapter reading `bridge_url` from `<GAMEAGENT_ROOT>/config.json` (recommended because `runtime/game-tools.mjs`'s `childEnvironment()` does not forward custom env vars) or `SHAPEZ_BRIDGE_URL`, bypassing system HTTP proxies for `127.0.0.1`.

## Reset, Speed & Success Signal

- **Programmatic reset (`POST /reset`)**: Starts a clean game with configurable `seed`, starting `level` (vanilla unlocks up to `level - 1`), and simulation `speed` (`1`–`64`), generating a fresh `session` ID and `revision: "1"`.
  ```json
  {"seed": 1001, "level": 1, "speed": 32}
  ```
- **Speed control (`POST /speed`)**: Sets simulation ticks per frame (`{"speed": 48}`) for fast deterministic verification or slower human-watchable agent runs (`speed: 4`).
- **Success signal**: Observed via native game state `facts.level > N` (or `facts.delivered >= facts.required`) and confirmed `facts.delivered_recent_counts[target_shape]` at the Hub.

## Reproducible Setup

1. Clone and prepare `shapez-community-edition` at pinned commit `fb1717a`:

   ```sh
   git clone https://github.com/tobspr-games/shapez-community-edition.git
   git -C shapez-community-edition checkout fb1717a
   python examples/shapez/prepare.py --game ./shapez-community-edition
   ```

2. Build the standalone web bundle and Electron main process (requires Node.js + Java for TexturePacker):

   ```sh
   (cd shapez-community-edition && npm install && npx gulp --cwd gulp build.standalone.all && npx gulp --cwd gulp js.standalone.prod.build)
   (cd shapez-community-edition/electron && npm install && npx tsc)
   ```

3. Run the deterministic end-to-end verification solver (clears Levels 1–10, verifies Level 11 Stacker `CgScScCg`, and tests `/reset` to Level 5 with `seed=2026`):

   ```sh
   python examples/shapez/solver.py --launch --game-dir ./shapez-community-edition --speed 48
   ```

## Minimal `run.py` Launch Command

Start the game in one terminal (example: seed `1001`, level `1`, 4x speed):

```sh
SHAPEZ_SEED=1001 SHAPEZ_LEVEL=1 SHAPEZ_SPEED=4 npm start --prefix shapez-community-edition/electron
```

In a second terminal (with your `RSIGames-Play` `.venv`), write `config.json` into a state directory separate from `GAMEAGENT_HOME` and launch `run.py`:

```sh
mkdir -p local/shapez-state local/shapez-home
printf '{"bridge_url": "http://127.0.0.1:18765"}\n' > local/shapez-state/config.json
export GAMEAGENT_ROOT="$(pwd)/local/shapez-state"
export GAMEAGENT_HOME="$(pwd)/local/shapez-home"
export GAMEAGENT_API_KEY="your-api-key"
export GAMEAGENT_MODEL_URL="https://api.deepseek.com"
export GAMEAGENT_MODEL="deepseek-flash"
# Recommended for slower/reasoning models:
export GAMEAGENT_MODEL_TIMEOUT_MS=90000
export GAMEAGENT_MODEL_MAX_TOKENS=4096
export GAMEAGENT_INTERVAL=15
.venv/bin/python run.py --adapter shapez --once
```

## Sample Before/After Observation & Receipt

See [sample_receipt.json](sample_receipt.json) for a real sanitized Level 1 snapshot (`CuCuCuCu`), model tool intent, completed miner placement receipt (`N1:out`), idempotency guarantee, and `/reset` response.
