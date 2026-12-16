<div align="center">

# RSIGames-Play：跨局自我改进的开源打游戏智能体框架

[![Verify](https://github.com/Coolnextai/RSIGames-Play/actions/workflows/verify.yml/badge.svg)](https://github.com/Coolnextai/RSIGames-Play/actions/workflows/verify.yml) ![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB) ![Node 24+](https://img.shields.io/badge/Node-24%2B-339933) [![Apache 2.0](https://img.shields.io/badge/License-Apache--2.0-blue)](LICENSE) [![加入 Discord 社区](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fdiscord.com%2Fapi%2Fv10%2Finvites%2F2MECXbC6Q%3Fwith_counts%3Dtrue&query=%24.approximate_presence_count&suffix=%20online&label=Chat%20on%20Discord&logo=discord&logoColor=white&color=5865F2)](https://discord.gg/2MECXbC6Q)

[English](README.md) · **简体中文**

</div>

![蓝金色角色与环绕她的游戏场景](docs/media/rsigames-play-hero.png)

RSIGames-Play 让智能体把上一局的教训带到下一局。学习层从游戏回执中找出哪些动作在什么条件下会失败，把它们提炼成带条件和证据的规则；规则冻结并复测有效后，放回打游戏的 Harness，在相同条件下提醒模型。模型本身不变，变得更好的是它所用的 Harness。

**同一套框架，可以接入不同游戏。** 每款游戏通过适配器的 `observe` 提供可见状态和可选动作，通过 `act` 执行动作并返回实际结果。运行时、对局记录和回放核验流程可以复用。新游戏的任务起点和成功判据由适配器开发者定义。

![RSIGames-Play 框架](docs/media/rsi-framework-zh.svg)

- **打游戏层**在执行前核对会话和状态版本，执行后向游戏读取回执，记录这一步实际发生了什么。
- **学习层**把经验保存为带条件和证据的规则。支持经验提示的适配器可以启用指定版本，复测时也可以关闭提示，对比同一模型的表现。
- **下一步**是让评测结果反馈到学习层，改变它提出和筛选规则的方法，再用新的留出任务检验。这个环节是项目的递归自我改进（RSI）目标。[学习层设计](docs/learning.md)

### 现在有什么

- **可运行的框架**包括游戏运行时、监控面板和离线学习脚本。可以从沙盒、出租车或基于 MiniGrid 的开门环境入手。[快速开始](#快速开始)
- **马力欧三关盲测**比较 10 个模型学出的冻结规则，统一由 Hydrogen 执行。每模型每关 3 局，共 90 局盲测。[三关榜单](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/README.md) · [历史 1-1 整关榜](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/world-1-1/README.md)
- **游戏参考**收录六款商业游戏的实机动图、成功录像，以及候选控制接口。首个计划接入的是《杀戮尖塔 2》。[查看游戏参考](#游戏参考)

## 快速开始

安装 Git 和 Python 3.12，即可离线验证归档对局。CI 使用 Python 3.12，以下离线回放也已在 macOS 的 Python 3.13 上验证通过。

```sh
git clone https://github.com/Coolnextai/RSIGames-Play.git
cd RSIGames-Play
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python benchmarks/replay.py
```

全部回放通过后，最后一行应为 `Verified 62 episodes, 1050 native steps.`。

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

### 让模型玩一局

运行需要 Node.js 24+ 和 DeepSeek 密钥。默认模型为 `deepseek-flash`。实时运行器支持 macOS、Linux 和 Windows 原生环境。

```sh
(cd runtime && npm ci --ignore-scripts --no-audit --no-fund)
export DEEPSEEK_API_KEY='你的密钥'
.venv/bin/python run.py --adapter sandbox --fresh
```

<details>
<summary>Windows PowerShell</summary>

```powershell
cd runtime; npm ci --ignore-scripts --no-audit --no-fund; cd ..
$env:DEEPSEEK_API_KEY = '你的密钥'
.\.venv\Scripts\python.exe run.py --adapter sandbox --fresh
```

按 Ctrl+C 停止。

</details>

另开终端运行 `.venv/bin/python monitor.py`，查看每轮观察、动作和回执。其他支持流式 Chat Completions 和工具调用的服务可通过 `GAMEAGENT_API_KEY`、`GAMEAGENT_MODEL_URL`、`GAMEAGENT_MODEL` 配置。

`GAMEAGENT_MODEL_CONTEXT_WINDOW` 以 token 为单位，默认 `131072`。请填模型服务实际提供的上下文大小，并在服务端单独配置容量。`GAMEAGENT_MODEL_TIMEOUT_MS` 以毫秒为单位，默认 `12000`，用于等待模型响应和流式输出期间的活动。`GAMEAGENT_MODEL_MAX_TOKENS` 限制每次模型回复的 token 数，默认 `1024`。三项均接受正整数。

慢思考模型单轮可能需要 15–40 秒，建议调高超时和回复上限，例如 `GAMEAGENT_MODEL_TIMEOUT_MS=90000`、`GAMEAGENT_MODEL_MAX_TOKENS=4096`。适配器的 `valid_for` 也应长于模型单轮耗时，否则决策会被游戏以 `observation_changed` 拒收。`GAMEAGENT_INTERVAL`（秒）用于定期复核没有变化的局面；不设置时，决策被拒收后仍会自动复查，间隔从 15 秒起逐次加倍，最长 5 分钟。

## 马力欧实时整关评测

<a id="冻结规则后的复测"></a>
<a id="代表录像与逐局成绩"></a>

查看三关逐局成绩、实机录像和离线复算方法。[三关盲测报告](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/README.md) · [逐局 CSV](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/runs.csv) · [历史 1-1 整关榜](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/world-1-1/README.md)

## 接入自己的游戏

新建 `adapters/<名称>.py`，实现以下两个函数。最小示例是一个从位置 0 走到位置 3 的沙盒。[沙盒源码](adapters/sandbox.py) · [完整适配器协议](docs/adapters.md)

| 接口 | 游戏适配器负责什么 |
| --- | --- |
| `observe(root)` | 返回当前目标、玩家可见的信息和可选动作，附上游戏会话、状态版本和快照有效期。 |
| `act(root, intent)` | 执行前复核会话和版本，按意图 ID 去重，再从游戏读取实际结果。 |

正式评测还需可重复的起点、可核验的成功判据和独立留出任务。[为新游戏定义训练任务](docs/adapters.md#为新游戏定义训练任务)

<details>
<summary>和端到端视觉模型有什么不同</summary>

视觉模型可以在 Play 中负责看画面、选动作。下面以重新训练或微调视觉策略为例，说明两种改进方式各自作用在哪一层。

| 维度 | 训练视觉策略 | Play 的跨局学习 |
| --- | --- | --- |
| 改进什么 | 用训练数据更新模型权重 | 用对局证据更新 Harness 中的条件规则 |
| 怎样检查一次改动 | 用相同任务比较不同模型版本 | 查看规则、触发条件和来源对局，固定模型做开关对照 |
| 怎样确认动作结果 | 取决于游戏接口提供的反馈 | 适配器执行前核对状态，执行后读取游戏回执 |
| 更换模型后 | 需要验证新模型的视觉判断和动作选择 | 规则和测试任务可保留，在新模型上重新检验收益 |
| 接入条件 | 模型需要能处理画面并输出游戏可用的动作 | 模型服务需支持流式 Chat Completions 和工具调用；视觉任务还需支持图像输入 |

</details>

## 游戏参考

动图展示成功片段。右栏给出控制接口和成功录像链接。

<table width="100%">
  <thead><tr>
    <th scope="col">游戏</th>
    <th scope="col">实机片段</th>
    <th scope="col">控制接口参考与录屏结果</th>
  </tr></thead>
  <tbody>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/slay-the-spire-2.jpg" width="144" alt="杀戮尖塔 2 封面"><br>
      <strong>杀戮尖塔 2</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/slay-the-spire-2-floor-33-preview.gif" width="100%" alt="击败第 33 层首领">
    </td>
    <td width="36%">
      <a href="https://github.com/LightEnding/autoSpire">autoSpire</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/slay-the-spire-2-floor-33.mp4">成功</a> · 第 33 层击败首领，进入选牌（26 秒）。
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/overcooked-2.jpg" width="144" alt="胡闹厨房 2 封面"><br>
      <strong>胡闹厨房 2</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/overcooked-2-level-2-5-preview.gif" width="100%" alt="双人协作完成订单">
    </td>
    <td width="36%">
      <a href="https://github.com/tungyee/overcooked-ai-teammate/tree/main/plugin">CoChef</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/overcooked-2-level-2-5.mp4">成功</a> · 双人协作，483 分（16 秒）。
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/dave-the-diver.jpg" width="144" alt="潜水员戴夫 封面"><br>
      <strong>潜水员戴夫</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/dave-the-diver-fishing-preview.gif" width="100%" alt="水下捕获大鱼">
    </td>
    <td width="36%">
      <a href="https://github.com/masonan777/Daves-the-Diver-Coop-Mod/tree/main/src">Daves the Divers</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/dave-the-diver-fishing.mp4">成功</a> · 水下捕获大鱼（12 秒）。
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/gta-v.jpg" width="144" alt="GTA V 封面"><br>
      <strong>GTA V</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/gta-v-crystal-maze-preview.gif" width="100%" alt="完成「冰毒迷宫」任务">
    </td>
    <td width="36%">
      <a href="https://github.com/scripthookvdotnet/scripthookvdotnet">Script&#8203;HookV&#8203;DotNet</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/gta-v-crystal-maze.mp4">成功</a> · 「冰毒迷宫」任务通过（43 秒）。
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/rdr2.jpg" width="144" alt="荒野大镖客 2 封面"><br>
      <strong>荒野大镖客 2</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/rdr2-train-jump-preview.gif" width="100%" alt="跃上行驶中的火车">
    </td>
    <td width="36%">
      <a href="https://github.com/BAAI-Agents/Cradle/tree/main/cradle/environment/rdr2">Cradle · RDR2</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/rdr2-train-jump.mp4">成功</a> · 从山脊跃上行驶的火车（30 秒）。
    </td>
  </tr>
  <tr>
    <td align="center" width="24%">
      <img src="docs/media/game-cases/covers/cyberpunk-2077.jpg" width="144" alt="赛博朋克 2077 封面"><br>
      <strong>赛博朋克 2077</strong>
    </td>
    <td align="center" width="40%">
      <img src="docs/media/game-cases/cyberpunk-2077-lizzies-bar-preview.gif" width="100%" alt="步行抵达丽姿酒吧">
    </td>
    <td width="36%">
      <a href="https://github.com/Guikingone/WkMCP/tree/main/live-bridge/CETBridge">WkMCP · CETBridge</a><br>
      <a href="https://github.com/Coolnextai/RSIGames-Play/releases/download/media-v1/cyberpunk-2077-lizzies-bar.mp4">成功</a> · 提前下车，步行抵达丽姿酒吧（43 秒）。
    </td>
  </tr>
  </tbody>
</table>

六款商业游戏用于实机展示，优先接入《杀戮尖塔 2》。进入评测排名的任务需能程序化复位、自动判定成功、固定版本，并可由第三方复现。[完整游戏参考](docs/games.md)

## 参与贡献

欢迎贡献游戏适配器、评测场景标定和新游戏提议。[贡献指南](CONTRIBUTING.md)

<details>
<summary>本地测试（无需模型密钥）</summary>

```sh
(cd runtime && npm ci --ignore-scripts --no-audit --no-fund)
.venv/bin/python -m unittest discover -s tests -v
查看三关逐局成绩、实机录像和离线复算方法。[三关盲测报告](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/README.md) · [逐局 CSV](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/smb1-three-stage/runs.csv) · [历史 1-1 整关榜](https://github.com/Coolnextai/RSIGames-PlayBench/blob/main/benchmarks/world-1-1/README.md)
.venv/bin/python -m unittest discover -s benchmarks/smb1 -v  # 历史短任务题集
node --test tests/test_*.mjs
.venv/bin/python benchmarks/replay.py
```

</details>

## 许可与鸣谢

[Apache License 2.0](LICENSE)。`examples/shapez/bridge/` 和 `examples/shapez/patches/` 下的 Shapez 桥接代码与补丁除外，以 GPL-3.0-only 发布（[说明](docs/licenses/shapez-ce.md)）。[依赖许可](docs/licenses/) · [游戏素材来源](docs/licenses/game-media.md) · 感谢 [@JunyeZzzz](https://github.com/JunyeZzzz) 和 [@belfiore04](https://github.com/belfiore04)。
