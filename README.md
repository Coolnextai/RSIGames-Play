<div align="center">

# RSIGames-Play — An open-source framework for game agents that learn across episodes

[![Verify](https://github.com/Coolnextai/RSIGames-Play/actions/workflows/verify.yml/badge.svg)](https://github.com/Coolnextai/RSIGames-Play/actions/workflows/verify.yml) ![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB) ![Node 24+](https://img.shields.io/badge/Node-24%2B-339933) [![Apache 2.0](https://img.shields.io/badge/License-Apache--2.0-blue)](LICENSE) [![Chat on Discord](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fdiscord.com%2Fapi%2Fv10%2Finvites%2F2MECXbC6Q%3Fwith_counts%3Dtrue&query=%24.approximate_presence_count&suffix=%20online&label=Chat%20on%20Discord&logo=discord&logoColor=white&color=5865F2)](https://discord.gg/2MECXbC6Q)

**English** · [简体中文](README.zh-CN.md)

</div>

![A character in blue and gold surrounded by game scenes](docs/media/rsigames-play-hero.png)

RSIGames-Play lets an agent carry a lesson from one episode into the next. Its learning layer uses game receipts to identify when an action fails and turns those observations into rules with conditions and supporting evidence. Once frozen and tested, a rule can guide the same model through its gameplay harness without updating the model’s weights.

**One framework can serve different games.** Each game supplies an adapter. Its `observe` function exposes the visible state and available actions. Its `act` function executes an action and reports what happened. Games share the runtime, episode logging and replay checks. The adapter developer defines the starting conditions and success criteria for each new task.

![RSIGames-Play architecture](docs/media/rsi-framework-en.svg)

- **The gameplay layer** checks the session and state revision before acting, then reads the outcome from the game and records it.
- **The learning layer** stores rules with their conditions and supporting evidence. Adapters that support experience hints can enable a particular version. Paired runs can switch those hints off to measure their effect on the same model.
- **The next step** is to use evaluation results to change how the learning layer proposes and selects rules, then test the change on fresh held-out tasks. This is the project’s recursive self-improvement (RSI) goal. [Learning design (中文)](docs/learning.md)

### What’s available now?

- **Runnable framework.** Try the runtime, monitor and offline learning scripts with the sandbox, Taxi or a MiniGrid door-and-key environment. [Quick start](#quick-start)
- **Mario three-level blind evaluation.** Hydrogen plays with frozen rules from ten learners across three stages and 90 blind runs. [Three-level leaderboard](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/README.en.md) · [Historical World 1-1 leaderboard](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/world-1-1/README.en.md)
- **Game references.** Six commercial games have inline previews, recordings of successful runs, and candidate control interfaces. Slay the Spire 2 is the first planned commercial adapter. [Explore the games](#game-references)

## Quick start

Use Git and Python 3.12 to verify the archived games offline. CI uses Python 3.12. The offline replay has also passed on macOS with Python 3.13.

```sh
git clone https://github.com/Coolnextai/RSIGames-Play.git
cd RSIGames-Play
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python benchmarks/replay.py
```

The last line of a successful replay reads `Verified 62 episodes, 1050 native steps.`

<details>
<summary>Windows PowerShell</summary>

```powershell
git clone https://github.com/Coolnextai/RSIGames-Play.git
cd RSIGames-Play
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe benchmarks/replay.py
```

</details>

### Play a live episode

You need Node.js 24+ and a DeepSeek API key. The default model is `deepseek-flash`. The live runner works on macOS, Linux and native Windows.

```sh
(cd runtime && npm ci --ignore-scripts --no-audit --no-fund)
export DEEPSEEK_API_KEY='your-api-key'
.venv/bin/python run.py --adapter sandbox --fresh
```

<details>
<summary>Windows PowerShell</summary>

```powershell
cd runtime; npm ci --ignore-scripts --no-audit --no-fund; cd ..
$env:DEEPSEEK_API_KEY = 'your-api-key'
.\.venv\Scripts\python.exe run.py --adapter sandbox --fresh
```

Stop the worker with Ctrl+C.

</details>

Run `.venv/bin/python monitor.py` in another terminal to inspect observations, actions and receipts. For another streaming Chat Completions provider with tool calls, set `GAMEAGENT_API_KEY`, `GAMEAGENT_MODEL_URL` and `GAMEAGENT_MODEL`.

Set `GAMEAGENT_MODEL_CONTEXT_WINDOW` to the context size provided by the model server, in tokens (default `131072`). Configure the model server's own context size separately. `GAMEAGENT_MODEL_TIMEOUT_MS` sets how long the client waits for the provider response and for activity during streaming, in milliseconds (default `12000`). `GAMEAGENT_MODEL_MAX_TOKENS` caps each model response, in tokens (default `1024`). All three settings accept positive integers.

Slow reasoning models can take 15–40 seconds per round. For them, raise the timeout and the response cap, for example `GAMEAGENT_MODEL_TIMEOUT_MS=90000` and `GAMEAGENT_MODEL_MAX_TOKENS=4096`. Also make the adapter's `valid_for` longer than one model round, or the game rejects the decision as `observation_changed`. `GAMEAGENT_INTERVAL` (seconds) re-reviews a scene that has not changed; without it, the worker still rechecks after a rejected decision, starting at 15 seconds and backing off to 5 minutes.

## Mario real-time full-level benchmark

<a id="retesting-frozen-rules"></a>
<a id="replays-and-per-run-scores"></a>

Explore stage scores, recordings and offline verification. [Three-level blind report](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/README.en.md) · [Per-run CSV](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/runs.csv) · [Historical World 1-1 results](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/world-1-1/README.en.md)

## Build an adapter

Create `adapters/<name>.py` and implement two functions. The sandbox shows the complete path from a starting position of 0 to a goal of 3. [Sandbox source](adapters/sandbox.py) · [Adapter protocol (中文)](docs/adapters.md)

| Function | Responsibility |
| --- | --- |
| `observe(root)` | Return the goal, visible state and available actions, together with session identity, state version and snapshot expiry. |
| `act(root, intent)` | Recheck that the intent is current, deduplicate its ID, submit the action and read back the actual game outcome. |

Formal evaluation also needs reproducible starts, verifiable success criteria and independent held-out tasks. [Define tasks for a new game](docs/adapters.md#为新游戏定义训练任务)

<details>
<summary>How does Play work with a vision model?</summary>

A vision model can interpret frames and choose actions within Play. Training that policy and revising its gameplay harness change different parts of the system.

| Question | Training a visual policy | Cross-episode learning in Play |
| --- | --- | --- |
| What changes? | Training examples update the model weights. | Recorded outcomes inform conditional rules in the harness. |
| How is a change checked? | Compare model versions on the same tasks. | Inspect a rule and its source episodes, then test the same model with the rule on and off. |
| How is an action verified? | Feedback depends on the game interface. | The adapter checks state before acting and reads the result from the game. |
| What carries over to a new model? | The new model’s perceptions and decisions need evaluation. | Rules and tasks can be reused. Their benefit is measured again on the new model. |
| What interface is needed? | The model takes frames and produces actions the game accepts. | The model service supports streaming Chat Completions and tool calls. Visual tasks also require image input. |

</details>

## Game references

The GIFs preview successful runs. The last column links to each control interface and successful run.

<table width="100%">
  <thead><tr>
    <th scope="col">Game</th>
    <th scope="col">Clip</th>
    <th scope="col">Control interfaces and recorded outcomes</th>
  </tr></thead>
  <tbody>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/slay-the-spire-2.jpg" width="144" alt="Slay the Spire 2 cover"><br>
      <strong>Slay the Spire 2</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/slay-the-spire-2-floor-33-preview.gif" width="100%" alt="Defeating the floor 33 boss">
    </td>
    <td width="36%">
      <a href="https://github.com/LightEnding/autoSpire">autoSpire</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/slay-the-spire-2-floor-33.mp4">Success</a> · Floor 33 boss defeated. Card reward shown (26 s).
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/overcooked-2.jpg" width="144" alt="Overcooked! 2 cover"><br>
      <strong>Overcooked! 2</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/overcooked-2-level-2-5-preview.gif" width="100%" alt="Two chefs working together">
    </td>
    <td width="36%">
      <a href="https://github.com/tungyee/overcooked-ai-teammate/tree/main/plugin">CoChef</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/overcooked-2-level-2-5.mp4">Success</a> · Two chefs scored 483 (16 s).
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/dave-the-diver.jpg" width="144" alt="Dave the Diver cover"><br>
      <strong>Dave the Diver</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/dave-the-diver-fishing-preview.gif" width="100%" alt="Catching a large fish underwater">
    </td>
    <td width="36%">
      <a href="https://github.com/masonan777/Daves-the-Diver-Coop-Mod/tree/main/src">Daves the Divers</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/dave-the-diver-fishing.mp4">Success</a> · Caught a large fish (12 s).
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/gta-v.jpg" width="144" alt="GTA V cover"><br>
      <strong>GTA V</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/gta-v-crystal-maze-preview.gif" width="100%" alt="Completing Crystal Maze">
    </td>
    <td width="36%">
      <a href="https://github.com/scripthookvdotnet/scripthookvdotnet">Script&#8203;HookV&#8203;DotNet</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/gta-v-crystal-maze.mp4">Success</a> · Crystal Maze mission passed (43 s).
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/rdr2.jpg" width="144" alt="Red Dead Redemption 2 cover"><br>
      <strong>Red Dead Redemption 2</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/rdr2-train-jump-preview.gif" width="100%" alt="Jumping onto a moving train">
    </td>
    <td width="36%">
      <a href="https://github.com/BAAI-Agents/Cradle/tree/main/cradle/environment/rdr2">Cradle · RDR2</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/rdr2-train-jump.mp4">Success</a> · Jumped from the ridge onto the moving train (30 s).
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/cyberpunk-2077.jpg" width="144" alt="Cyberpunk 2077 cover"><br>
      <strong>Cyberpunk 2077</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/cyberpunk-2077-lizzies-bar-preview.gif" width="100%" alt="Walking to Lizzie’s Bar">
    </td>
    <td width="36%">
      <a href="https://github.com/Guikingone/WkMCP/tree/main/live-bridge/CETBridge">WkMCP · CETBridge</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/cyberpunk-2077-lizzies-bar.mp4">Success</a> · Reached Lizzie’s Bar on foot after leaving the car (43 s).
    </td>
  </tr>
  </tbody>
</table>

These six commercial games are showcases. Slay the Spire 2 is the first planned adapter. Ranked tasks require programmable resets, automatic success checks, pinned versions and independent reproduction. [Full game reference](docs/games.md)

## Contributing

Contribute an adapter, calibrate a benchmark scene or propose a game. [Contribution guide](CONTRIBUTING.md)

<details>
<summary>Local tests (no model key required)</summary>

```sh
(cd runtime && npm ci --ignore-scripts --no-audit --no-fund)
.venv/bin/python -m unittest discover -s tests -v
Explore stage scores, recordings and offline verification. [Three-level blind report](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/README.en.md) · [Per-run CSV](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/runs.csv) · [Historical World 1-1 results](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/world-1-1/README.en.md)
.venv/bin/python -m unittest discover -s benchmarks/smb1 -v  # historical short tasks
node --test tests/test_*.mjs
.venv/bin/python benchmarks/replay.py
```

</details>

## License and acknowledgements

[Apache License 2.0](LICENSE), except the Shapez bridge and patch under `examples/shapez/bridge/` and `examples/shapez/patches/`, which are GPL-3.0-only ([notice](docs/licenses/shapez-ce.md)). [Dependency licenses](docs/licenses/) · [Game media sources](docs/licenses/game-media.md). Thanks to [@JunyeZzzz](https://github.com/JunyeZzzz) and [@belfiore04](https://github.com/belfiore04).
