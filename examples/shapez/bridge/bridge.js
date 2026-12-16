// SPDX-License-Identifier: GPL-3.0-only
// Derived from shapez Community Edition (GPL-3.0). See examples/shapez/LICENSE.GPL-3.0.txt.
import { MOD_SIGNALS } from "../../mods/mod_signals";
import { GAME_LOADING_STATES } from "../../states/ingame";
import { AiFactoryPlanner } from "./planner";

function newSessionId() {
    if (typeof crypto !== "undefined" && crypto.randomUUID) {
        return "shapez-" + crypto.randomUUID().slice(0, 8);
    }
    return "shapez-" + Math.random().toString(36).slice(2, 10);
}

class ShapezAiBridge {
    constructor(app) {
        this.app = app;
        this.planner = null;
        this.speedMultiplier = 1;
        this.autoDismissDialogs = true;
        this.pendingConfig = null;
        this.resetWaiters = [];
        this.autoStarted = false;
        this.bootConfig = { autoStart: true, seed: undefined, level: 1, speed: 1 };
    }

    async init() {
        const ipc = window.ipcRenderer;
        if (ipc && ipc.invoke) {
            try {
                const cfg = await ipc.invoke("ai-bridge-config");
                if (cfg && typeof cfg === "object") {
                    this.bootConfig = {
                        autoStart: cfg.autoStart !== false,
                        seed: typeof cfg.seed === "number" ? cfg.seed : undefined,
                        level: Math.max(1, Number(cfg.level) || 1),
                        speed: Math.max(1, Math.min(64, Number(cfg.speed) || 1)),
                    };
                    this.speedMultiplier = this.bootConfig.speed;
                }
            } catch {
                // Ignore if running outside Electron bridge
            }
        }

        if (this.bootConfig.autoStart) {
            try {
                if (this.app.settings?.getAllSettings?.().offerHints) {
                    await this.app.settings.updateSetting("offerHints", false);
                }
            } catch {
                // Ignore settings errors
            }
        }

        MOD_SIGNALS.gameStarted.add(root => {
            this.onGameStarted(root);
        });

        MOD_SIGNALS.stateEntered.add(state => {
            if (state.key === "MainMenuState" && this.bootConfig.autoStart && !this.autoStarted) {
                this.autoStarted = true;
                void this.startNewGame(this.bootConfig);
            }
        });

        const curState = this.app.stateMgr?.getCurrentState?.();
        if (curState?.key === "MainMenuState" && this.bootConfig.autoStart && !this.autoStarted) {
            this.autoStarted = true;
            void this.startNewGame(this.bootConfig);
        }

        if (ipc && ipc.on && ipc.send) {
            ipc.on("ai-bridge-request", (_event, msg) => {
                void this.handleIpcRequest(msg);
            });
            ipc.send("ai-bridge-ready");
        }
    }

    onGameStarted(root) {
        if (this.planner) {
            this.planner.dispose();
            this.planner = null;
        }
        const sessionId = newSessionId();
        this.planner = new AiFactoryPlanner(root, sessionId);
        // Slightly zoomed out camera around the hub so factories are visible
        if (root.camera) {
            root.camera.zoomLevel = 0.65;
        }
        const waiters = this.resetWaiters.splice(0, this.resetWaiters.length);
        for (const resolve of waiters) {
            resolve(this.planner);
        }
    }

    onGameDestroyed() {
        if (this.planner) {
            this.planner.dispose();
            this.planner = null;
        }
    }

    applyPendingGameConfig(root) {
        const cfg = this.pendingConfig;
        if (!cfg) {
            return;
        }
        this.pendingConfig = null;
        if (typeof cfg.seed === "number" && Number.isFinite(cfg.seed)) {
            root.map.seed = Math.abs(Math.trunc(cfg.seed));
        }
        const targetLevel = Math.max(1, Number(cfg.level) || 1);
        if (targetLevel > 1) {
            const defs = root.gameMode.getLevelDefinitions();
            for (let lvl = 1; lvl < targetLevel; ++lvl) {
                const def = defs[lvl - 1];
                if (def && def.reward) {
                    root.hubGoals.gainedRewards.add(def.reward);
                }
            }
            root.hubGoals.level = targetLevel;
            root.hubGoals.computeNextGoal();
        }
    }

    async startNewGame({ seed, level = 1, speed } = {}) {
        if (typeof speed === "number" && Number.isFinite(speed)) {
            this.speedMultiplier = Math.max(1, Math.min(64, Math.trunc(speed)));
        }
        this.pendingConfig = {
            seed: typeof seed === "number" && Number.isFinite(seed) ? Math.abs(Math.trunc(seed)) : undefined,
            level: Math.max(1, Number(level) || 1),
        };
        this.onGameDestroyed();
        if (this.app.settings?.getAllSettings?.().offerHints) {
            try {
                await this.app.settings.updateSetting("offerHints", false);
            } catch {
                // Ignore
            }
        }
        const savegame = this.app.savegameMgr.createNewSavegame();
        if (this.app.stateMgr.getCurrentState()?.key === "InGameState") {
            this.app.stateMgr.moveToState("MainMenuState");
        }
        this.app.stateMgr.moveToState("InGameState", {
            savegame,
            fastEnter: true,
        });
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => {
                reject(new Error("Timed out waiting for InGameState to start"));
            }, 9000);
            this.resetWaiters.push(planner => {
                clearTimeout(timer);
                resolve({
                    ok: true,
                    session: planner.session,
                    seed: planner.root.map.seed,
                    level: planner.root.hubGoals.level,
                    speed: this.speedMultiplier,
                });
            });
        });
    }

    isRunningInGame() {
        const state = this.app.stateMgr.getCurrentState();
        return Boolean(
            state &&
                state.key === "InGameState" &&
                state.stage === GAME_LOADING_STATES.s10_gameRunning &&
                this.planner &&
                this.planner.root
        );
    }

    async handleRoute(route, payload) {
        if (route === "health") {
            return {
                ready: this.isRunningInGame(),
                state: this.app.stateMgr.getCurrentState()?.key || null,
                session: this.planner?.session || null,
                level: this.planner?.root?.hubGoals?.level || null,
                speed: this.speedMultiplier,
            };
        }
        if (route === "speed") {
            const val = Number(payload?.speed);
            if (!Number.isFinite(val) || val < 1) {
                return { ok: false, error: "Invalid speed" };
            }
            this.speedMultiplier = Math.max(1, Math.min(64, Math.trunc(val)));
            return { ok: true, speed: this.speedMultiplier };
        }
        if (route === "reset") {
            return await this.startNewGame(payload || {});
        }
        if (route === "observe") {
            if (!this.isRunningInGame()) {
                return { ready: false, reason: "game_loading" };
            }
            return this.planner.observe(this.speedMultiplier);
        }
        if (route === "act") {
            if (!this.isRunningInGame()) {
                return {
                    id: payload?.id,
                    session: payload?.session,
                    status: "rejected",
                    reason: "game_loading",
                };
            }
            return this.planner.act(payload);
        }
        return { error: `Unknown route: ${route}` };
    }

    async handleIpcRequest({ reqId, route, payload }) {
        const ipc = window.ipcRenderer;
        try {
            const data = await this.handleRoute(route, payload);
            ipc.send("ai-bridge-response", { reqId, ok: true, data });
        } catch (err) {
            ipc.send("ai-bridge-response", {
                reqId,
                ok: false,
                error: err instanceof Error ? err.message : String(err),
            });
        }
    }
}

export function installShapezAiBridge(app) {
    const bridge = new ShapezAiBridge(app);
    window.__shapezBridge = bridge;
    void bridge.init();
    return bridge;
}
