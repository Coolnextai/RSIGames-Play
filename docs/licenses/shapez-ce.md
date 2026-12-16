# Third-party notice: shapez Community Edition

The Shapez example connects RSIGames-Play to the open-source game shapez Community Edition.

- Upstream: https://github.com/tobspr-games/shapez-community-edition, pinned at commit `fb1717a`
- Upstream license: GPL-3.0

The game itself is not copied into this repository. Users clone it and build it locally.

## Files under GPL-3.0-only

The following files import or modify shapez code. They are derived works and are distributed under GPL-3.0-only, not under the repository's Apache-2.0 license. Each carries an SPDX header.

- `examples/shapez/bridge/ai_bridge_server.ts`
- `examples/shapez/bridge/bridge.js`
- `examples/shapez/bridge/planner.js`
- `examples/shapez/bridge/router.js`
- `examples/shapez/patches/shapez-ce-fb1717a.patch`

The license text is in [examples/shapez/LICENSE.GPL-3.0.txt](../../examples/shapez/LICENSE.GPL-3.0.txt).

## Files under Apache-2.0

`adapters/shapez.py`, `tests/test_shapez_adapter.py`, `examples/shapez/prepare.py`, `examples/shapez/solver.py`, `examples/shapez/sample_receipt.json` and the example READMEs talk to the game only over HTTP or Git. They remain under the repository's Apache-2.0 license.

---

Shapez 示例中，`examples/shapez/bridge/` 下的四个文件和 `examples/shapez/patches/` 下的补丁引用或修改了 shapez Community Edition 的代码，以 GPL-3.0-only 发布，不适用仓库的 Apache-2.0 许可。适配器、测试、`prepare.py`、`solver.py` 和示例说明仍为 Apache-2.0。
