# 《异形工厂》（shapez CE）适配器示例

[English](README.md)

本目录提供一套基于开源游戏 **`shapez-community-edition`**（《异形工厂》1）的可复现工厂建造评测环境，不修改 `RSIGames-Play` 核心决策循环，直接通过 [adapters/shapez.py](../../adapters/shapez.py) 接入运行。

## 游戏版本、平台与许可说明

- **上游游戏仓库**：[`tobspr-games/shapez-community-edition`](https://github.com/tobspr-games/shapez-community-edition)
- **固定版本提交**：`fb1717a`（Electron 桌面端）
- **运行平台**：跨平台 Electron + Node.js（支持 Windows / macOS / Linux）；已在 Windows 11 原生环境（Python 3.12 + Node 24）完整实测通过
- **许可**：`shapez-community-edition` 采用 **GPL-3.0** 协议。`examples/shapez/bridge/` 下的桥接源码和 `examples/shapez/patches/` 下的补丁引用或修改了 shapez 代码，因此以 **GPL-3.0-only** 发布（[许可全文](LICENSE.GPL-3.0.txt)），文件带有 SPDX 头，不适用仓库的 Apache-2.0 许可。`prepare.py` 会把它们注入到本地的游戏仓库副本中。适配器 `adapters/shapez.py`、`prepare.py`、`solver.py` 及本目录其他文件只通过 HTTP 或 Git 与游戏交互，仍为 Apache-2.0。

## 控制层设计（端口 DAG + A* 自动布线）

为了避免让大模型直接操纵上百次像素级传送带拖拽，游戏内桥接把操控抽象为**逻辑产线端口有向无环图（DAG）**，物理摆厂与传送带布线由游戏端自动完成：

- `bridge/router.js`：扫描附近图形与颜色矿点（`DepositScanner`），寻找无冲突空地（`findFreeProcessingOrigins`），并使用支持地下隧道（`tunnel`）且避开未连接端口/枢纽缓冲格的 **A\*** 算法自动铺设传送带。
- `bridge/planner.js`：维护逻辑节点（`N1`、`N2`…）、端口预期产物、科技解锁进度、基于意图 ID 的幂等回执缓存（`receiptsById`）以及动作候选（`tap_shape`、`tap_color`、`attach`、`combine`、`connect_hub`、`demolish`、`clear_factory`、`wait_delivery`）。
- `bridge/ai_bridge_server.ts`：在 `127.0.0.1:18765` 启动本地 HTTP 桥接（`/health`、`/observe`、`/act`、`/reset`、`/speed`），并开启 Electron `backgroundThrottling: false`，窗口切到后台也能正常推演。
- `adapters/shapez.py`：无状态适配器，优先从 `<GAMEAGENT_ROOT>/config.json` 读取 `bridge_url`（推荐，因为 `runtime/game-tools.mjs` 的 `childEnvironment()` 默认不透传自定义环境变量），也兼容 `SHAPEZ_BRIDGE_URL`，并对 `127.0.0.1` 绕过系统代理。

## 复位方式、倍速与成功判据

- **程序化复位（`POST /reset`）**：按指定 `seed`、起始 `level`（同步解锁前置关卡建筑）和 `speed`（`1`–`64`）重置整局，生成全新 `session` 与 `revision: "1"`：
  ```json
  {"seed": 1001, "level": 1, "speed": 32}
  ```
- **动态调速（`POST /speed`）**：实时调整每帧物理推演倍率（如自动化求解器验证用 `48`，观摩大模型游玩用 `4`）。
- **成功判据**：由游戏原生状态 `facts.level > 当前关卡`（或 `facts.delivered >= facts.required`）及枢纽实时交付统计 `facts.delivered_recent_counts[target_shape]` 确认。

## 复现构建与端到端校验步骤

1. 检出固定提交 `fb1717a` 的 `shapez-community-edition` 并注入桥接：

   ```sh
   git clone https://github.com/tobspr-games/shapez-community-edition.git
   git -C shapez-community-edition checkout fb1717a
   python examples/shapez/prepare.py --game ./shapez-community-edition
   ```

2. 构建独立前端包与 Electron 主进程（需 Node.js 与 Java 环境）：

   ```sh
   (cd shapez-community-edition && npm install && npx gulp --cwd gulp build.standalone.all && npx gulp --cwd gulp js.standalone.prod.build)
   (cd shapez-community-edition/electron && npm install && npx tsc)
   ```

3. 运行确定性端到端求解器校验（自动打通第 1–10 关、验证第 11 关堆叠器 `CgScScCg`，并测试 `/reset` 到 `seed=2026, level=5`）：

   ```sh
   python examples/shapez/solver.py --launch --game-dir ./shapez-community-edition --speed 48
   ```

## `run.py --adapter shapez` 最小启动命令

先启动游戏窗口（示例：种子 `1001`、第 `1` 关、4 倍速）：

```sh
SHAPEZ_SEED=1001 SHAPEZ_LEVEL=1 SHAPEZ_SPEED=4 npm start --prefix shapez-community-edition/electron
```

再另开终端运行智能体（状态目录 `GAMEAGENT_ROOT` 与会话目录 `GAMEAGENT_HOME` 需分开，并在 `config.json` 写入桥接地址）：

```powershell
mkdir local\shapez-state, local\shapez-home -Force | Out-Null
'{"bridge_url": "http://127.0.0.1:18765"}' | Set-Content -Encoding UTF8 local\shapez-state\config.json
$env:GAMEAGENT_ROOT = "$PWD\local\shapez-state"
$env:GAMEAGENT_HOME = "$PWD\local\shapez-home"
$env:GAMEAGENT_API_KEY = "你的密钥"
$env:GAMEAGENT_MODEL_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
$env:GAMEAGENT_MODEL = "kimi-k3.1-pro"
# 慢思考模型建议配置：
$env:GAMEAGENT_MODEL_TIMEOUT_MS = "90000"
$env:GAMEAGENT_MODEL_MAX_TOKENS = "4096"
$env:GAMEAGENT_INTERVAL = "15"
.\.venv\Scripts\python.exe run.py --adapter shapez --once
```

## 真实动作前后观察与回执样例

详见 [sample_receipt.json](sample_receipt.json)，包含第 1 关（`CuCuCuCu`）的真实快照、`tap_shape:CuCuCuCu` 动作意图与 `completed` 回执、幂等去重说明以及 `/reset` 返回结果。
