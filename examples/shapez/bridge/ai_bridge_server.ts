// SPDX-License-Identifier: GPL-3.0-only
// Derived from shapez Community Edition (GPL-3.0). See examples/shapez/LICENSE.GPL-3.0.txt.
import { BrowserWindow, ipcMain } from "electron";
import http from "node:http";

export interface BridgeConfig {
    port: number;
    autoStart: boolean;
    seed?: number;
    level: number;
    speed: number;
}

interface PendingRequest {
    resolve: (value: unknown) => void;
    reject: (err: Error) => void;
    timer: NodeJS.Timeout;
}

function parseOptionalInt(value: string | undefined): number | undefined {
    if (!value || !value.trim()) {
        return undefined;
    }
    const parsed = Number.parseInt(value, 10);
    return Number.isFinite(parsed) ? parsed : undefined;
}

export function getBridgeConfigFromEnv(): BridgeConfig {
    const port = parseOptionalInt(process.env.SHAPEZ_BRIDGE_PORT) ?? 18765;
    const autoStart = process.env.SHAPEZ_AUTO_START !== "0";
    const seed = parseOptionalInt(process.env.SHAPEZ_SEED);
    const level = Math.max(1, parseOptionalInt(process.env.SHAPEZ_LEVEL) ?? 1);
    const speed = Math.max(1, Math.min(64, parseOptionalInt(process.env.SHAPEZ_SPEED) ?? 1));
    return { port, autoStart, seed, level, speed };
}

function readJsonBody(req: http.IncomingMessage): Promise<Record<string, unknown>> {
    return new Promise((resolve, reject) => {
        const chunks: Buffer[] = [];
        let total = 0;
        req.on("data", (chunk: Buffer) => {
            total += chunk.length;
            if (total > 1024 * 1024) {
                reject(new Error("Request body too large"));
                req.destroy();
                return;
            }
            chunks.push(chunk);
        });
        req.on("end", () => {
            if (chunks.length === 0) {
                resolve({});
                return;
            }
            try {
                resolve(JSON.parse(Buffer.concat(chunks).toString("utf8")));
            } catch (err) {
                reject(err instanceof Error ? err : new Error(String(err)));
            }
        });
        req.on("error", reject);
    });
}

function sendJson(res: http.ServerResponse, statusCode: number, body: unknown) {
    const text = JSON.stringify(body);
    res.writeHead(statusCode, {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
    });
    res.end(text);
}

export class AiBridgeServer {
    private server: http.Server | null = null;
    private window: BrowserWindow | null = null;
    private rendererReady = false;
    private counter = 0;
    private readonly pending = new Map<string, PendingRequest>();
    readonly config: BridgeConfig;

    constructor(config = getBridgeConfigFromEnv()) {
        this.config = config;
    }

    install(window: BrowserWindow) {
        this.window = window;
        this.rendererReady = false;

        ipcMain.handle("ai-bridge-config", () => this.config);
        ipcMain.on("ai-bridge-ready", () => {
            this.rendererReady = true;
        });
        ipcMain.on(
            "ai-bridge-response",
            (_event, msg: { reqId: string; ok: boolean; data?: unknown; error?: string }) => {
                const entry = this.pending.get(msg.reqId);
                if (!entry) {
                    return;
                }
                this.pending.delete(msg.reqId);
                clearTimeout(entry.timer);
                if (msg.ok) {
                    entry.resolve(msg.data);
                } else {
                    entry.reject(new Error(msg.error || "Renderer bridge error"));
                }
            }
        );

        if (this.server) {
            return;
        }
        this.server = http.createServer((req, res) => {
            void this.handleHttp(req, res);
        });
        this.server.listen(this.config.port, "127.0.0.1", () => {
            console.log(`[ai-bridge] listening on http://127.0.0.1:${this.config.port}`);
        });
        this.server.on("error", err => {
            console.error("[ai-bridge] server error:", err);
        });
    }

    close() {
        for (const entry of this.pending.values()) {
            clearTimeout(entry.timer);
            entry.reject(new Error("Bridge shutting down"));
        }
        this.pending.clear();
        if (this.server) {
            this.server.close();
            this.server = null;
        }
    }

    private callRenderer(route: string, payload: unknown, timeoutMs = 5000): Promise<unknown> {
        if (!this.window || this.window.isDestroyed() || !this.rendererReady) {
            return Promise.resolve({ ready: false, reason: "waiting_for_renderer" });
        }
        const reqId = `req-${++this.counter}`;
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => {
                this.pending.delete(reqId);
                reject(new Error(`Renderer bridge timeout on ${route}`));
            }, timeoutMs);
            this.pending.set(reqId, { resolve, reject, timer });
            this.window!.webContents.send("ai-bridge-request", { reqId, route, payload });
        });
    }

    private async handleHttp(req: http.IncomingMessage, res: http.ServerResponse) {
        const url = new URL(req.url || "/", "http://127.0.0.1");
        try {
            if (req.method === "GET" && url.pathname === "/health") {
                const data = await this.callRenderer("health", null, 2000);
                sendJson(res, 200, data);
                return;
            }
            if (req.method === "GET" && url.pathname === "/observe") {
                const data = await this.callRenderer("observe", null, 3000);
                sendJson(res, 200, data);
                return;
            }
            if (req.method === "POST" && url.pathname === "/act") {
                const body = await readJsonBody(req);
                const data = await this.callRenderer("act", body, 5000);
                sendJson(res, 200, data);
                return;
            }
            if (req.method === "POST" && url.pathname === "/reset") {
                const body = await readJsonBody(req);
                const data = await this.callRenderer("reset", body, 10000);
                sendJson(res, 200, data);
                return;
            }
            if (req.method === "POST" && url.pathname === "/speed") {
                const body = await readJsonBody(req);
                const data = await this.callRenderer("speed", body, 2000);
                sendJson(res, 200, data);
                return;
            }
            sendJson(res, 404, { error: "Not found" });
        } catch (err) {
            sendJson(res, 500, {
                ready: false,
                error: err instanceof Error ? err.message : String(err),
            });
        }
    }
}
