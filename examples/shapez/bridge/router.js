// SPDX-License-Identifier: GPL-3.0-only
// Derived from shapez Community Edition (GPL-3.0). See examples/shapez/LICENSE.GPL-3.0.txt.
import { globalConfig } from "../../core/config";
import { gMetaBuildingRegistry } from "../../core/global_registries";
import { enumAngleToDirection, enumDirection, enumDirectionToAngle, enumDirectionToVector, enumInvertedDirections, Vector } from "../../core/vector";
import { MetaBeltBuilding } from "../buildings/belt";
import { enumUndergroundBeltMode, MetaUndergroundBeltBuilding } from "../buildings/underground_belt";
import { defaultBuildingVariant } from "../meta_building";
import { enumHubGoalRewards } from "../tutorial_goals";

const DIRS = [enumDirection.top, enumDirection.right, enumDirection.bottom, enumDirection.left];

function tileKey(x, y) {
    return x + "," + y;
}

function manhattan(ax, ay, bx, by) {
    return Math.abs(ax - bx) + Math.abs(ay - by);
}

export function isHubReservedTile(x, y) {
    return x >= -5 && x <= 4 && y >= -5 && y <= 4;
}

export function getHubEntryCandidates() {
    const entries = [];
    for (let i = 0; i < 4; ++i) {
        const hx = -2 + i;
        const hy = -2 + i;
        entries.push({ x: hx, y: -3, outDir: enumDirection.bottom });
        entries.push({ x: hx, y: 2, outDir: enumDirection.top });
        entries.push({ x: -3, y: hy, outDir: enumDirection.right });
        entries.push({ x: 2, y: hy, outDir: enumDirection.left });
    }
    return entries;
}

export function getSlotWorldExit(entity, slotIndex = 0) {
    const staticComp = entity.components.StaticMapEntity;
    const ejector = entity.components.ItemEjector;
    const slot = ejector.slots[slotIndex];
    const tile = staticComp.localTileToWorld(slot.pos);
    const outDir = staticComp.localDirectionToWorld(slot.direction);
    const vec = enumDirectionToVector[outDir];
    return {
        buildingTile: tile,
        beltTile: tile.add(vec),
        outDir,
    };
}

export function getSlotWorldEntry(entity, slotIndex = 0) {
    const staticComp = entity.components.StaticMapEntity;
    const acceptor = entity.components.ItemAcceptor;
    const slot = acceptor.slots[slotIndex];
    const tile = staticComp.localTileToWorld(slot.pos);
    const fromDir = staticComp.localDirectionToWorld(slot.direction);
    const vec = enumDirectionToVector[fromDir];
    return {
        buildingTile: tile,
        beltTile: tile.add(vec),
        requiredBeltOutDir: enumInvertedDirections[fromDir],
    };
}

export class DepositScanner {
    constructor(root) {
        this.root = root;
        this.scannedRadius = -1;
        this.shapeTiles = new Map();
        this.colorTiles = new Map();
    }

    ensureRadius(targetChunkRadius) {
        for (let r = this.scannedRadius + 1; r <= targetChunkRadius; ++r) {
            for (let cx = -r; cx <= r; ++cx) {
                for (let cy = -r; cy <= r; ++cy) {
                    if (Math.max(Math.abs(cx), Math.abs(cy)) !== r) {
                        continue;
                    }
                    const chunk = this.root.map.getChunk(cx, cy, true);
                    for (let lx = 0; lx < globalConfig.mapChunkSize; ++lx) {
                        for (let ly = 0; ly < globalConfig.mapChunkSize; ++ly) {
                            const item = chunk.lowerLayer[lx][ly];
                            if (!item) {
                                continue;
                            }
                            const wx = chunk.tileX + lx;
                            const wy = chunk.tileY + ly;
                            const dist = Math.abs(wx) + Math.abs(wy);
                            if (item.getItemType() === "shape") {
                                const hash = item.definition.getHash();
                                if (!this.shapeTiles.has(hash)) {
                                    this.shapeTiles.set(hash, []);
                                }
                                this.shapeTiles.get(hash).push({ x: wx, y: wy, dist });
                            } else if (item.getItemType() === "color") {
                                const color = item.color;
                                if (!this.colorTiles.has(color)) {
                                    this.colorTiles.set(color, []);
                                }
                                this.colorTiles.get(color).push({ x: wx, y: wy, dist });
                            }
                        }
                    }
                }
            }
            this.scannedRadius = r;
        }
    }

    _hasOpenEscape(startX, startY, minerX, minerY, minVisited = 60) {
        const visited = new Set([`${minerX},${minerY}`, `${startX},${startY}`]);
        const queue = [[startX, startY]];
        let head = 0;
        while (head < queue.length && visited.size < minVisited + 2) {
            const [cx, cy] = queue[head++];
            for (const dir of DIRS) {
                const vec = enumDirectionToVector[dir];
                const nx = cx + vec.x;
                const ny = cy + vec.y;
                const k = `${nx},${ny}`;
                if (visited.has(k)) {
                    continue;
                }
                if (this.root.map.getLayerContentXY(nx, ny, "regular")) {
                    continue;
                }
                visited.add(k);
                queue.push([nx, ny]);
            }
        }
        return visited.size >= minVisited + 2;
    }

    findNearestFreeTile(kind, key, maxChunkRadius = 18, reservedTiles = null) {
        const map = kind === "shape" ? this.shapeTiles : this.colorTiles;
        const pickFree = () => {
            const list = map.get(key);
            if (!list || list.length === 0) {
                return null;
            }
            list.sort((a, b) => a.dist - b.dist);
            for (let i = 0; i < list.length; ++i) {
                const pos = list[i];
                if (this.root.map.getLayerContentXY(pos.x, pos.y, "regular")) {
                    continue;
                }
                if (reservedTiles && reservedTiles.has(tileKey(pos.x, pos.y))) {
                    continue;
                }
                // Find an adjacent empty tile to eject onto with open escape route
                const dirs = [...DIRS].sort((da, db) => {
                    const va = enumDirectionToVector[da];
                    const vb = enumDirectionToVector[db];
                    return manhattan(pos.x + va.x, pos.y + va.y, 0, 0) - manhattan(pos.x + vb.x, pos.y + vb.y, 0, 0);
                });
                for (const dir of dirs) {
                    const vec = enumDirectionToVector[dir];
                    const nx = pos.x + vec.x;
                    const ny = pos.y + vec.y;
                    if (this.root.map.getLayerContentXY(nx, ny, "regular")) {
                        continue;
                    }
                    if (reservedTiles && reservedTiles.has(tileKey(nx, ny))) {
                        continue;
                    }
                    if (this._hasOpenEscape(nx, ny, pos.x, pos.y, 60)) {
                        return { x: pos.x, y: pos.y, outDir: dir };
                    }
                }
            }
            return null;
        };

        this.ensureRadius(Math.max(4, this.scannedRadius));
        let found = pickFree();
        let radius = this.scannedRadius;
        while (!found && radius < maxChunkRadius) {
            radius = Math.min(maxChunkRadius, radius + 3);
            this.ensureRadius(radius);
            found = pickFree();
        }
        return found;
    }

    getSummary(maxChunkRadius = 10) {
        this.ensureRadius(Math.max(4, this.scannedRadius));
        // Make sure star/blue are discovered if nearby enough
        if (!this.colorTiles.has("blue") || !this.shapeTiles.has("SuSuSuSu")) {
            this.ensureRadius(Math.max(this.scannedRadius, maxChunkRadius));
        }
        const shapes = {};
        for (const [k, list] of this.shapeTiles.entries()) {
            const free = list.filter(t => !this.root.map.getLayerContentXY(t.x, t.y, "regular")).length;
            shapes[k] = { total_tiles: list.length, free_tiles: free };
        }
        const colors = {};
        for (const [k, list] of this.colorTiles.entries()) {
            const free = list.filter(t => !this.root.map.getLayerContentXY(t.x, t.y, "regular")).length;
            colors[k] = { total_tiles: list.length, free_tiles: free };
        }
        return { shapes, colors };
    }
}

export function placeBuildingSafe(root, { metaBuilding, origin, rotation = 0, rotationVariant = 0, variant = defaultBuildingVariant }) {
    return root.logic.tryPlaceBuilding({
        origin: new Vector(origin.x, origin.y),
        rotation,
        originalRotation: rotation,
        rotationVariant,
        variant,
        building: metaBuilding,
    });
}

export function deleteEntitiesSafe(root, uids) {
    if (!uids || uids.length === 0) {
        return;
    }
    const uidSet = new Set(uids);
    const entities = [];
    for (const entity of root.entityMgr.entities.values()) {
        if (uidSet.has(entity.uid)) {
            entities.push(entity);
        }
    }
    for (const entity of entities) {
        if (!entity.destroyed) {
            root.logic.tryDeleteBuilding(entity);
        }
    }
}

export function findFreeProcessingOrigins(root, width, height, anchorX = 0, anchorY = 0, limit = 6) {
    // Search spaced 5x5 bays around the Hub (outside [-5..4] hub ring, avoiding resource patches and buildings)
    const candidates = [];
    for (let ring = 1; ring <= 14; ++ring) {
        for (let gx = -ring; gx <= ring; ++gx) {
            for (let gy = -ring; gy <= ring; ++gy) {
                if (Math.max(Math.abs(gx), Math.abs(gy)) !== ring) {
                    continue;
                }
                const ox = gx * 5;
                const oy = gy * 5;
                if (ox >= -7 && ox <= 6 && oy >= -7 && oy <= 6) {
                    continue;
                }
                candidates.push({
                    x: ox,
                    y: oy,
                    score: manhattan(ox, oy, anchorX, anchorY) + 0.25 * manhattan(ox, oy, 0, 0),
                });
            }
        }
    }
    candidates.sort((a, b) => a.score - b.score);

    const results = [];
    for (const cand of candidates) {
        let ok = true;
        // Require 1-tile perimeter around footprint so input/output belts always have room
        for (let x = cand.x - 1; x <= cand.x + width; ++x) {
            for (let y = cand.y - 1; y <= cand.y + height; ++y) {
                if (isHubReservedTile(x, y)) {
                    ok = false;
                    break;
                }
                if (root.map.getLayerContentXY(x, y, "regular")) {
                    ok = false;
                    break;
                }
                if (root.map.getLowerLayerContentXY(x, y)) {
                    ok = false;
                    break;
                }
            }
            if (!ok) {
                break;
            }
        }
        if (ok) {
            results.push({ x: cand.x, y: cand.y });
            if (results.length >= limit) {
                break;
            }
        }
    }
    return results;
}

export function findFreeProcessingOrigin(root, width, height, anchorX = 0, anchorY = 0) {
    return findFreeProcessingOrigins(root, width, height, anchorX, anchorY, 1)[0] || null;
}

class MinHeap {
    constructor() {
        this.items = [];
    }
    push(node) {
        this.items.push(node);
        let idx = this.items.length - 1;
        while (idx > 0) {
            const parent = (idx - 1) >> 1;
            if (this.items[parent].f <= this.items[idx].f) {
                break;
            }
            [this.items[parent], this.items[idx]] = [this.items[idx], this.items[parent]];
            idx = parent;
        }
    }
    pop() {
        const top = this.items[0];
        const last = this.items.pop();
        if (this.items.length > 0) {
            this.items[0] = last;
            let idx = 0;
            const len = this.items.length;
            while (true) {
                let best = idx;
                const left = idx * 2 + 1;
                const right = left + 1;
                if (left < len && this.items[left].f < this.items[best].f) best = left;
                if (right < len && this.items[right].f < this.items[best].f) best = right;
                if (best === idx) break;
                [this.items[idx], this.items[best]] = [this.items[best], this.items[idx]];
                idx = best;
            }
        }
        return top;
    }
    get size() {
        return this.items.length;
    }
}

export function routeBeltsAStar(root, startTile, startInDir, goalTile, goalOutDir, maxIterations = 40000, reservedTiles = null) {
    const startOccupied = root.map.getLayerContentXY(startTile.x, startTile.y, "regular");
    const goalOccupied = root.map.getLayerContentXY(goalTile.x, goalTile.y, "regular");
    if (startOccupied || goalOccupied) {
        return { ok: false, reason: "endpoint_blocked" };
    }

    const tunnelUnlocked = root.hubGoals.isRewardUnlocked(enumHubGoalRewards.reward_tunnel);
    const maxTunnelRange = globalConfig.undergroundBeltMaxTilesByTier[0]; // 5 tiles distance

    const pad = 36;
    const minX = Math.min(startTile.x, goalTile.x) - pad;
    const maxX = Math.max(startTile.x, goalTile.x) + pad;
    const minY = Math.min(startTile.y, goalTile.y) - pad;
    const maxY = Math.max(startTile.y, goalTile.y) + pad;

    const startK = tileKey(startTile.x, startTile.y);
    const goalK = tileKey(goalTile.x, goalTile.y);

    const isFree = (x, y) => {
        if (x < minX || x > maxX || y < minY || y > maxY) {
            return false;
        }
        const k = tileKey(x, y);
        if (reservedTiles && k !== startK && k !== goalK && reservedTiles.has(k)) {
            return false;
        }
        return !root.map.getLayerContentXY(x, y, "regular");
    };

    const hasUndergroundObstacle = (x, y) => {
        const ent = root.map.getLayerContentXY(x, y, "regular");
        return Boolean(ent && ent.components.UndergroundBelt);
    };

    const heap = new MinHeap();
    const bestG = new Map();
    const startStateKey = `${startTile.x},${startTile.y},${startInDir}`;
    bestG.set(startStateKey, 0);
    heap.push({
        x: startTile.x,
        y: startTile.y,
        inDir: startInDir,
        g: 0,
        f: manhattan(startTile.x, startTile.y, goalTile.x, goalTile.y),
        prev: null,
        stepFromPrev: null,
        endedWithTunnel: false,
    });

    let goalNode = null;
    let iterations = 0;

    while (heap.size > 0 && iterations < maxIterations) {
        ++iterations;
        const cur = heap.pop();
        const curKey = `${cur.x},${cur.y},${cur.inDir}`;
        if (cur.g > (bestG.get(curKey) ?? Infinity)) {
            continue;
        }
        if (cur.x === goalTile.x && cur.y === goalTile.y) {
            // Avoid 180-degree U-turn on the final tile
            if (cur.inDir !== enumInvertedDirections[goalOutDir]) {
                if (!cur.endedWithTunnel || cur.inDir === goalOutDir) {
                    goalNode = cur;
                    break;
                }
            }
        }

        // 1. Plain belt steps
        for (const dir of DIRS) {
            if (dir === enumInvertedDirections[cur.inDir]) {
                continue;
            }
            const vec = enumDirectionToVector[dir];
            const nx = cur.x + vec.x;
            const ny = cur.y + vec.y;
            if (!isFree(nx, ny)) {
                continue;
            }
            const turnCost = dir === cur.inDir ? 0 : 0.2;
            const ng = cur.g + 1 + turnCost;
            const nKey = `${nx},${ny},${dir}`;
            if (ng < (bestG.get(nKey) ?? Infinity)) {
                bestG.set(nKey, ng);
                heap.push({
                    x: nx,
                    y: ny,
                    inDir: dir,
                    g: ng,
                    f: ng + manhattan(nx, ny, goalTile.x, goalTile.y),
                    prev: cur,
                    stepFromPrev: { kind: "belt", x: cur.x, y: cur.y, inDir: cur.inDir, outDir: dir },
                    endedWithTunnel: false,
                });
            }
        }

        // 2. Straight underground tunnel jumps (sender at cur, receiver at (rx, ry), next at (nx, ny))
        if (tunnelUnlocked && !(cur.x === goalTile.x && cur.y === goalTile.y)) {
            const dir = cur.inDir;
            const vec = enumDirectionToVector[dir];
            for (let dist = 2; dist <= maxTunnelRange; ++dist) {
                const ix = cur.x + vec.x * (dist - 1);
                const iy = cur.y + vec.y * (dist - 1);
                if (hasUndergroundObstacle(ix, iy)) {
                    break;
                }
                const rx = cur.x + vec.x * dist;
                const ry = cur.y + vec.y * dist;
                if (!isFree(rx, ry)) {
                    continue;
                }
                if (rx === goalTile.x && ry === goalTile.y && dir === goalOutDir) {
                    const ng = cur.g + dist + 3.5;
                    const nKey = `${rx},${ry},${dir}`;
                    if (ng < (bestG.get(nKey) ?? Infinity)) {
                        bestG.set(nKey, ng);
                        heap.push({
                            x: rx,
                            y: ry,
                            inDir: dir,
                            g: ng,
                            f: ng,
                            prev: cur,
                            stepFromPrev: { kind: "tunnel", sx: cur.x, sy: cur.y, ex: rx, ey: ry, dir },
                            endedWithTunnel: true,
                        });
                    }
                    continue;
                }
                const nx = rx + vec.x;
                const ny = ry + vec.y;
                if (!isFree(nx, ny)) {
                    continue;
                }
                const ng = cur.g + dist + 4.5;
                const nKey = `${nx},${ny},${dir}`;
                if (ng < (bestG.get(nKey) ?? Infinity)) {
                    bestG.set(nKey, ng);
                    heap.push({
                        x: nx,
                        y: ny,
                        inDir: dir,
                        g: ng,
                        f: ng + manhattan(nx, ny, goalTile.x, goalTile.y),
                        prev: cur,
                        stepFromPrev: { kind: "tunnel", sx: cur.x, sy: cur.y, ex: rx, ey: ry, dir },
                        endedWithTunnel: false,
                    });
                }
            }
        }
    }

    if (!goalNode) {
        return { ok: false, reason: "route_blocked" };
    }

    // Reconstruct path steps
    const steps = [];
    let node = goalNode;
    while (node.prev) {
        steps.push(node.stepFromPrev);
        node = node.prev;
    }
    steps.reverse();
    if (!goalNode.endedWithTunnel) {
        steps.push({
            kind: "belt",
            x: goalTile.x,
            y: goalTile.y,
            inDir: goalNode.inDir,
            outDir: goalOutDir,
        });
    }

    // Materialize into Shapez CE entities
    const metaBelt = gMetaBuildingRegistry.findByClass(MetaBeltBuilding);
    const metaTunnel = gMetaBuildingRegistry.findByClass(MetaUndergroundBeltBuilding);
    const createdUids = [];

    for (const step of steps) {
        if (step.kind === "belt") {
            const inAngle = enumDirectionToAngle[step.inDir];
            const outAngle = enumDirectionToAngle[step.outDir];
            const diff = (outAngle - inAngle + 360) % 360;
            let rotationVariant = 0;
            let rotation = outAngle;
            if (diff === 90) {
                rotationVariant = 2; // right turn
                rotation = inAngle;
            } else if (diff === 270) {
                rotationVariant = 1; // left turn
                rotation = inAngle;
            }
            const entity = root.logic.tryPlaceBuilding({
                origin: new Vector(step.x, step.y),
                rotation,
                originalRotation: outAngle,
                rotationVariant,
                variant: defaultBuildingVariant,
                building: metaBelt,
            });
            if (!entity) {
                deleteEntitiesSafe(root, createdUids);
                return { ok: false, reason: "belt_placement_failed" };
            }
            createdUids.push(entity.uid);
        } else {
            const angle = enumDirectionToAngle[step.dir];
            const sender = placeBuildingSafe(root, {
                metaBuilding: metaTunnel,
                origin: { x: step.sx, y: step.sy },
                rotation: angle,
                rotationVariant: 0,
                variant: defaultBuildingVariant,
            });
            if (!sender) {
                deleteEntitiesSafe(root, createdUids);
                return { ok: false, reason: "tunnel_sender_failed" };
            }
            createdUids.push(sender.uid);
            const receiver = placeBuildingSafe(root, {
                metaBuilding: metaTunnel,
                origin: { x: step.ex, y: step.ey },
                rotation: angle,
                rotationVariant: 1,
                variant: defaultBuildingVariant,
            });
            if (!receiver) {
                deleteEntitiesSafe(root, createdUids);
                return { ok: false, reason: "tunnel_receiver_failed" };
            }
            createdUids.push(receiver.uid);
        }
    }

    return { ok: true, entities: createdUids, tilesCount: steps.length };
}
