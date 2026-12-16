// SPDX-License-Identifier: GPL-3.0-only
// Derived from shapez Community Edition (GPL-3.0). See examples/shapez/LICENSE.GPL-3.0.txt.
import { gMetaBuildingRegistry } from "../../core/global_registries";
import { enumDirectionToAngle, enumDirectionToVector, Vector } from "../../core/vector";
import { MetaCutterBuilding } from "../buildings/cutter";
import { MetaMinerBuilding } from "../buildings/miner";
import { MetaMixerBuilding } from "../buildings/mixer";
import { MetaPainterBuilding } from "../buildings/painter";
import { enumRotatorVariants, MetaRotatorBuilding } from "../buildings/rotator";
import { MetaStackerBuilding } from "../buildings/stacker";
import { MetaTrashBuilding } from "../buildings/trash";
import { enumColorMixingResults } from "../colors";
import { enumItemProcessorTypes } from "../components/item_processor";
import { defaultBuildingVariant } from "../meta_building";
import { enumHubGoalRewards } from "../tutorial_goals";
import {
    deleteEntitiesSafe,
    DepositScanner,
    findFreeProcessingOrigins,
    getHubEntryCandidates,
    getSlotWorldEntry,
    getSlotWorldExit,
    placeBuildingSafe,
    routeBeltsAStar,
} from "./router";

function itemToLabel(item) {
    if (!item) {
        return null;
    }
    if (item.getItemType() === "shape") {
        return item.definition.getHash();
    }
    if (item.getItemType() === "color") {
        return item.color;
    }
    return String(item.getItemType());
}

export class AiFactoryPlanner {
    constructor(root, sessionId) {
        this.root = root;
        this.session = sessionId;
        this.revision = 1;
        this.nodeSeq = 0;
        this.nodes = new Map(); // nodeId -> node record
        this.ports = new Map(); // portId -> port record
        this.edges = []; // { fromPortId, toNodeId, toSlotIndex, beltUids, hubEntryKey? }
        this.usedHubEntries = new Set();
        this.receiptsById = new Map();
        this.lastResult = null;
        this.deliveredCounts = {};
        this.lastLevelSeen = root.hubGoals.level;
        this.scanner = new DepositScanner(root);

        this._shapeSignalHandler = def => {
            const hash = def.getHash();
            this.deliveredCounts[hash] = (this.deliveredCounts[hash] || 0) + 1;
        };
        this._levelSignalHandler = () => {
            this.revision += 1;
            this.lastLevelSeen = this.root.hubGoals.level;
        };
        this.root.signals.shapeDelivered.add(this._shapeSignalHandler);
        this.root.signals.storyGoalCompleted.add(this._levelSignalHandler);
    }

    dispose() {
        this.root.signals.shapeDelivered.remove(this._shapeSignalHandler);
        this.root.signals.storyGoalCompleted.remove(this._levelSignalHandler);
    }

    getUnlockedSummary() {
        const hg = this.root.hubGoals;
        return {
            miner: true,
            belt: true,
            cutter: hg.isRewardUnlocked(enumHubGoalRewards.reward_cutter_and_trash),
            trash: hg.isRewardUnlocked(enumHubGoalRewards.reward_cutter_and_trash),
            balancer: hg.isRewardUnlocked(enumHubGoalRewards.reward_balancer),
            rotator_cw: hg.isRewardUnlocked(enumHubGoalRewards.reward_rotator),
            rotator_ccw: hg.isRewardUnlocked(enumHubGoalRewards.reward_rotator_ccw),
            rotator_180: hg.isRewardUnlocked(enumHubGoalRewards.reward_rotator_180),
            tunnel: hg.isRewardUnlocked(enumHubGoalRewards.reward_tunnel),
            painter: hg.isRewardUnlocked(enumHubGoalRewards.reward_painter),
            mixer: hg.isRewardUnlocked(enumHubGoalRewards.reward_mixer),
            stacker: hg.isRewardUnlocked(enumHubGoalRewards.reward_stacker),
        };
    }

    _getEntity(uid) {
        return this.root.entityMgr.findByUid(uid, false) || null;
    }

    _inspectPortLive(port) {
        const entity = this._getEntity(port.entityUid);
        if (!entity || entity.destroyed) {
            return { actual: null, stalled: false };
        }
        const ejector = entity.components.ItemEjector;
        const slot = ejector?.slots?.[port.slotIndex];
        let actual = slot ? itemToLabel(slot.lastItem || slot.item) : null;
        const stalled = Boolean(slot && slot.item && !port.connectedTo);
        if (!actual && port.connectedTo) {
            const exitInfo = getSlotWorldExit(entity, port.slotIndex);
            const beltEnt = this.root.map.getLayerContentXY(exitInfo.beltTile.x, exitInfo.beltTile.y, "regular");
            const beltPath = beltEnt?.components?.Belt?.assignedPath;
            if (beltPath && beltPath.items && beltPath.items.length > 0) {
                actual = itemToLabel(beltPath.items[0][1]);
            }
        }
        return { actual, stalled };
    }

    _computeExpectedForPort(port) {
        const node = this.nodes.get(port.nodeId);
        if (!node) {
            return null;
        }
        const mgr = this.root.shapeDefinitionMgr;
        if (node.kind === "miner") {
            return node.resourceKey;
        }
        if (node.kind === "trash") {
            return null;
        }
        const inputValues = node.inputPorts.map(pid => this.ports.get(pid)?.expected ?? null);
        if (inputValues.some(v => v === null)) {
            return null;
        }
        if (node.kind === "rotator_cw" || node.kind === "rotator_ccw" || node.kind === "rotator_180") {
            const def = mgr.getShapeFromShortKey(inputValues[0]);
            const outDef =
                node.kind === "rotator_cw"
                    ? mgr.shapeActionRotateCW(def)
                    : node.kind === "rotator_ccw"
                    ? mgr.shapeActionRotateCCW(def)
                    : mgr.shapeActionRotate180(def);
            return outDef.getHash();
        }
        if (node.kind === "cutter") {
            const def = mgr.getShapeFromShortKey(inputValues[0]);
            const [leftDef, rightDef] = mgr.shapeActionCutHalf(def);
            const chosen = port.slotIndex === 0 ? leftDef : rightDef;
            return chosen.isEntirelyEmpty() ? null : chosen.getHash();
        }
        if (node.kind === "painter") {
            const def = mgr.getShapeFromShortKey(inputValues[0]);
            const color = inputValues[1];
            return mgr.shapeActionPaintWith(def, color).getHash();
        }
        if (node.kind === "mixer") {
            const c1 = inputValues[0];
            const c2 = inputValues[1];
            return enumColorMixingResults[c1]?.[c2] || c1;
        }
        if (node.kind === "stacker") {
            const lower = mgr.getShapeFromShortKey(inputValues[0]);
            const upper = mgr.getShapeFromShortKey(inputValues[1]);
            return mgr.shapeActionStack(lower, upper).getHash();
        }
        return null;
    }

    _refreshPortExpectations() {
        for (const port of this.ports.values()) {
            port.expected = this._computeExpectedForPort(port);
        }
    }

    _buildWarnings() {
        const warnings = [];
        for (const node of this.nodes.values()) {
            if (node.kind === "cutter") {
                const unconnected = node.outputPorts
                    .map(pid => this.ports.get(pid))
                    .filter(p => p && p.expected !== null && !p.connectedTo);
                if (unconnected.length === 1) {
                    const p = unconnected[0];
                    warnings.push(
                        `切割器 ${node.id} 的输出口 ${p.id}（产物 ${p.expected}）未连接；若不接入垃圾桶或下游，切割器会堵塞停产。`
                    );
                }
            }
        }
        return warnings;
    }

    _buildActions(unlocked) {
        const actions = [];
        const targetShape = this.root.hubGoals.currentGoal.definition.getHash();

        // 1. High-priority hub connections for ports matching or ready
        const freePorts = [];
        for (const port of this.ports.values()) {
            if (!port.connectedTo && port.expected !== null) {
                freePorts.push(port);
            }
        }

        const freeShapePorts = freePorts.filter(p => p.itemKind === "shape");
        const freeColorPorts = freePorts.filter(p => p.itemKind === "color");

        for (const p of freeShapePorts) {
            if (this.usedHubEntries.size < 16) {
                const matchMark = p.expected === targetShape ? "（匹配当前关卡目标！）" : "";
                actions.push({
                    id: `connect_hub:${p.id}`,
                    description: `将端口 ${p.id}（输出 ${p.expected}）自动布线接入枢纽${matchMark}`,
                });
            }
        }

        // 2. Attach single-input processors to free shape ports
        for (const p of freeShapePorts) {
            if (unlocked.cutter) {
                actions.push({
                    id: `attach:${p.id}:cutter`,
                    description: `在 ${p.id}（${p.expected}）后接切割器，拆分出 left 与 right 两个端口`,
                });
            }
            if (unlocked.rotator_cw) {
                actions.push({
                    id: `attach:${p.id}:rotator_cw`,
                    description: `在 ${p.id}（${p.expected}）后接顺时针旋转器（90° CW）`,
                });
            }
            if (unlocked.rotator_ccw) {
                actions.push({
                    id: `attach:${p.id}:rotator_ccw`,
                    description: `在 ${p.id}（${p.expected}）后接逆时针旋转器（90° CCW）`,
                });
            }
            if (unlocked.rotator_180) {
                actions.push({
                    id: `attach:${p.id}:rotator_180`,
                    description: `在 ${p.id}（${p.expected}）后接 180° 旋转器`,
                });
            }
            if (unlocked.trash) {
                actions.push({
                    id: `attach:${p.id}:trash`,
                    description: `将 ${p.id}（${p.expected}）接入垃圾桶销毁（防堵塞）`,
                });
            }
        }

        // 3. Combine two-input processors over free ports
        if (unlocked.painter) {
            for (const sp of freeShapePorts) {
                for (const cp of freeColorPorts) {
                    actions.push({
                        id: `combine:${sp.id}+${cp.id}:painter`,
                        description: `用染色器将图形 ${sp.id}（${sp.expected}）与颜料 ${cp.id}（${cp.expected}）染色`,
                    });
                }
            }
        }
        if (unlocked.mixer) {
            for (let i = 0; i < freeColorPorts.length; ++i) {
                for (let j = i + 1; j < freeColorPorts.length; ++j) {
                    const a = freeColorPorts[i];
                    const b = freeColorPorts[j];
                    if (a.expected === b.expected) {
                        continue;
                    }
                    actions.push({
                        id: `combine:${a.id}+${b.id}:mixer`,
                        description: `用混色器混合颜料 ${a.id}（${a.expected}）与 ${b.id}（${b.expected}）`,
                    });
                }
            }
        }
        if (unlocked.stacker) {
            for (let i = 0; i < freeShapePorts.length; ++i) {
                for (let j = 0; j < freeShapePorts.length; ++j) {
                    if (i === j) {
                        continue;
                    }
                    const lower = freeShapePorts[i];
                    const upper = freeShapePorts[j];
                    actions.push({
                        id: `combine:${lower.id}+${upper.id}:stacker`,
                        description: `用堆叠器将 ${upper.id}（${upper.expected}）叠放到 ${lower.id}（${lower.expected}）上方`,
                    });
                }
            }
        }

        // 4. Tap raw resource deposits
        for (const shapeKey of ["CuCuCuCu", "RuRuRuRu", "SuSuSuSu"]) {
            actions.push({
                id: `tap_shape:${shapeKey}`,
                description: `在最近空闲 ${shapeKey} 图形矿点放置采矿机`,
            });
        }
        if (unlocked.painter) {
            for (const color of ["red", "green", "blue"]) {
                actions.push({
                    id: `tap_color:${color}`,
                    description: `在最近空闲 ${color} 颜料矿点放置采矿机`,
                });
            }
        }

        // 5. Demolish / Clear / Wait
        for (const node of this.nodes.values()) {
            actions.push({
                id: `demolish:${node.id}`,
                description: `拆除节点 ${node.id}（${node.kind}）及其出入口传送带`,
            });
        }
        if (this.nodes.size > 0) {
            actions.push({
                id: "clear_factory",
                description: "清空当前所有已建产线节点与传送带，重新规划",
            });
        }
        actions.push({
            id: "wait_delivery",
            description: "保持当前产线运转，观察枢纽交付与实测产物",
        });

        return actions.slice(0, 60);
    }

    observe(speedMultiplier = 1) {
        this._refreshPortExpectations();
        const hg = this.root.hubGoals;
        const goalDef = hg.currentGoal.definition;
        const targetShape = goalDef.getHash();
        const delivered = hg.getCurrentGoalDelivered();
        const required = hg.currentGoal.required;
        const unlocked = this.getUnlockedSummary();

        const nodesView = [];
        for (const node of this.nodes.values()) {
            const portsView = node.outputPorts.map(pid => {
                const port = this.ports.get(pid);
                const live = this._inspectPortLive(port);
                return {
                    id: port.id,
                    kind: port.itemKind,
                    expected: port.expected,
                    actual: live.actual,
                    stalled: live.stalled,
                    connected_to: port.connectedTo,
                };
            });
            nodesView.push({
                id: node.id,
                kind: node.kind,
                origin: node.origin,
                inputs: node.inputPorts,
                outputs: portsView,
            });
        }

        const warnings = this._buildWarnings();
        const actions = this._buildActions(unlocked);

        return {
            ready: true,
            session: this.session,
            revision: String(this.revision),
            level: hg.level,
            target_shape: targetShape,
            delivered,
            required,
            throughput_only: Boolean(hg.currentGoal.throughputOnly),
            speed: speedMultiplier,
            seed: this.root.map.seed,
            unlocked,
            deposits: this.scanner.getSummary(8),
            nodes: nodesView,
            hub_connections: this.usedHubEntries.size,
            delivered_recent_counts: { ...this.deliveredCounts },
            warnings,
            actions,
            last_result: this.lastResult,
        };
    }

    _recordReceipt(receipt) {
        this.lastResult = receipt;
        if (receipt.id) {
            this.receiptsById.set(receipt.id, receipt);
            if (this.receiptsById.size > 200) {
                const oldestKey = this.receiptsById.keys().next().value;
                this.receiptsById.delete(oldestKey);
            }
        }
        return receipt;
    }

    _reject(intent, reason, extra = {}) {
        return {
            id: intent.id,
            session: intent.session,
            action: intent.action,
            status: "rejected",
            reason,
            ...extra,
        };
    }

    _nextNodeId() {
        return `N${++this.nodeSeq}`;
    }

    _registerNode({ id, kind, entity, origin, inputPorts = [], outputDefs, ownedUids }) {
        const outputPortIds = [];
        for (let i = 0; i < outputDefs.length; ++i) {
            const def = outputDefs[i];
            const portId = `${id}:${def.name}`;
            outputPortIds.push(portId);
            this.ports.set(portId, {
                id: portId,
                nodeId: id,
                slotIndex: def.slotIndex,
                itemKind: def.itemKind,
                entityUid: entity.uid,
                expected: null,
                connectedTo: null,
            });
        }
        const node = {
            id,
            kind,
            entityUid: entity.uid,
            origin,
            inputPorts,
            outputPorts: outputPortIds,
            ownedUids,
        };
        this.nodes.set(id, node);
        this._refreshPortExpectations();
        return node;
    }

    _tapDeposit(intent, kind, key) {
        const deposit = this.scanner.findNearestFreeTile(kind, key, 18, this._getReservedPortTiles());
        if (!deposit) {
            return this._reject(intent, "no_free_deposit", { resource: key });
        }
        const metaMiner = gMetaBuildingRegistry.findByClass(MetaMinerBuilding);
        const rotation = enumDirectionToAngle[deposit.outDir];
        const entity = placeBuildingSafe(this.root, {
            metaBuilding: metaMiner,
            origin: { x: deposit.x, y: deposit.y },
            rotation,
            rotationVariant: 0,
            variant: defaultBuildingVariant,
        });
        if (!entity) {
            return this._reject(intent, "miner_placement_failed");
        }
        const nodeId = this._nextNodeId();
        const node = this._registerNode({
            id: nodeId,
            kind: "miner",
            entity,
            origin: { x: deposit.x, y: deposit.y },
            outputDefs: [{ name: "out", slotIndex: 0, itemKind: kind }],
            ownedUids: [entity.uid],
        });
        node.resourceKey = key;
        this._refreshPortExpectations();
        this.revision += 1;
        return this._recordReceipt({
            id: intent.id,
            session: this.session,
            action: intent.action,
            status: "completed",
            node_id: nodeId,
            port_id: `${nodeId}:out`,
            origin: node.origin,
            expected: key,
        });
    }

    _getReservedPortTiles() {
        const reserved = new Set();
        for (const port of this.ports.values()) {
            if (!port.connectedTo) {
                const ent = this._getEntity(port.entityUid);
                if (ent && !ent.destroyed) {
                    const ex = getSlotWorldExit(ent, port.slotIndex);
                    reserved.add(`${ex.beltTile.x},${ex.beltTile.y}`);
                }
            }
        }
        for (const entry of getHubEntryCandidates()) {
            const k = `${entry.x},${entry.y}`;
            if (!this.usedHubEntries.has(k)) {
                reserved.add(k);
            }
        }
        return reserved;
    }

    _connectPortToEntitySlot(fromPort, toEntity, toSlotIndex, toNodeId) {
        const fromEntity = this._getEntity(fromPort.entityUid);
        if (!fromEntity || fromEntity.destroyed) {
            return { ok: false, reason: "source_entity_missing" };
        }
        const exitInfo = getSlotWorldExit(fromEntity, fromPort.slotIndex);
        const entryInfo = getSlotWorldEntry(toEntity, toSlotIndex);
        const reserved = this._getReservedPortTiles();
        const route = routeBeltsAStar(
            this.root,
            exitInfo.beltTile,
            exitInfo.outDir,
            entryInfo.beltTile,
            entryInfo.requiredBeltOutDir,
            25000,
            reserved
        );
        if (!route.ok) {
            return route;
        }
        this.edges.push({
            fromPortId: fromPort.id,
            toNodeId,
            toSlotIndex,
            beltUids: route.entities,
        });
        fromPort.connectedTo = `${toNodeId}:in${toSlotIndex}`;
        return { ok: true, beltUids: route.entities, tilesCount: route.tilesCount };
    }

    _attachProcessor(intent, portId, procKind) {
        const unlocked = this.getUnlockedSummary();
        if (!unlocked[procKind]) {
            return this._reject(intent, "building_locked", { building: procKind });
        }
        const port = this.ports.get(portId);
        if (!port) {
            return this._reject(intent, "port_not_found", { port_id: portId });
        }
        if (port.connectedTo) {
            return this._reject(intent, "port_already_connected", { port_id: portId });
        }
        if (port.itemKind !== "shape") {
            return this._reject(intent, "invalid_input_type", { expected: "shape", got: port.itemKind });
        }

        const srcEntity = this._getEntity(port.entityUid);
        if (!srcEntity || srcEntity.destroyed) {
            return this._reject(intent, "source_entity_missing");
        }
        const srcExit = getSlotWorldExit(srcEntity, port.slotIndex);

        let metaBuilding;
        let variant = defaultBuildingVariant;
        let width = 1;
        let height = 1;
        let outputDefs = [{ name: "out", slotIndex: 0, itemKind: "shape" }];

        if (procKind === "trash") {
            metaBuilding = gMetaBuildingRegistry.findByClass(MetaTrashBuilding);
            outputDefs = [];
            // Fast path: place 1x1 trash directly at the port exit tile (0 belts, never wraps sibling ports)
            const directPos = { x: srcExit.beltTile.x, y: srcExit.beltTile.y };
            if (!this.root.map.getLayerContentXY(directPos.x, directPos.y, "regular")) {
                const directTrash = placeBuildingSafe(this.root, {
                    metaBuilding,
                    origin: directPos,
                    rotation: 0,
                    rotationVariant: 0,
                    variant: defaultBuildingVariant,
                });
                if (directTrash) {
                    const directNodeId = this._nextNodeId();
                    this.edges.push({
                        fromPortId: port.id,
                        toNodeId: directNodeId,
                        toSlotIndex: 0,
                        beltUids: [],
                    });
                    port.connectedTo = `${directNodeId}:in0`;
                    const directNode = this._registerNode({
                        id: directNodeId,
                        kind: procKind,
                        entity: directTrash,
                        origin: directPos,
                        inputPorts: [portId],
                        outputDefs,
                        ownedUids: [directTrash.uid],
                    });
                    this.revision += 1;
                    return this._recordReceipt({
                        id: intent.id,
                        session: this.session,
                        action: intent.action,
                        status: "completed",
                        node_id: directNode.id,
                        origin: directNode.origin,
                        tiles_routed: 0,
                        outputs: [],
                    });
                }
            }
        } else if (procKind === "cutter") {
            metaBuilding = gMetaBuildingRegistry.findByClass(MetaCutterBuilding);
            width = 2;
            outputDefs = [
                { name: "left", slotIndex: 0, itemKind: "shape" },
                { name: "right", slotIndex: 1, itemKind: "shape" },
            ];
        } else if (procKind === "rotator_cw") {
            metaBuilding = gMetaBuildingRegistry.findByClass(MetaRotatorBuilding);
        } else if (procKind === "rotator_ccw") {
            metaBuilding = gMetaBuildingRegistry.findByClass(MetaRotatorBuilding);
            variant = enumRotatorVariants.ccw;
        } else if (procKind === "rotator_180") {
            metaBuilding = gMetaBuildingRegistry.findByClass(MetaRotatorBuilding);
            variant = enumRotatorVariants.rotate180;
        } else {
            return this._reject(intent, "unknown_processor", { procKind });
        }

        const origins = findFreeProcessingOrigins(this.root, width, height, srcExit.beltTile.x, srcExit.beltTile.y, 8);
        if (origins.length === 0) {
            return this._reject(intent, "no_free_space");
        }
        let entity = null;
        let chosenOrigin = null;
        let route = null;
        let lastReason = "route_blocked";
        const nodeId = this._nextNodeId();
        for (const origin of origins) {
            const placed = placeBuildingSafe(this.root, {
                metaBuilding,
                origin,
                rotation: 0,
                rotationVariant: 0,
                variant,
            });
            if (!placed) {
                lastReason = "building_placement_failed";
                continue;
            }
            const attempt = this._connectPortToEntitySlot(port, placed, 0, nodeId);
            if (attempt.ok) {
                entity = placed;
                chosenOrigin = origin;
                route = attempt;
                break;
            }
            lastReason = attempt.reason;
            deleteEntitiesSafe(this.root, [placed.uid]);
        }
        if (!entity) {
            return this._reject(intent, lastReason);
        }

        const node = this._registerNode({
            id: nodeId,
            kind: procKind,
            entity,
            origin: chosenOrigin,
            inputPorts: [portId],
            outputDefs,
            ownedUids: [entity.uid],
        });
        this.revision += 1;
        return this._recordReceipt({
            id: intent.id,
            session: this.session,
            action: intent.action,
            status: "completed",
            node_id: node.id,
            origin: node.origin,
            tiles_routed: route.tilesCount,
            outputs: node.outputPorts.map(pid => ({
                id: pid,
                expected: this.ports.get(pid)?.expected ?? null,
            })),
        });
    }

    _combinePorts(intent, portAId, portBId, procKind) {
        const unlocked = this.getUnlockedSummary();
        if (!unlocked[procKind]) {
            return this._reject(intent, "building_locked", { building: procKind });
        }
        const portA = this.ports.get(portAId);
        const portB = this.ports.get(portBId);
        if (!portA || !portB) {
            return this._reject(intent, "port_not_found");
        }
        if (portA.id === portB.id || portA.connectedTo || portB.connectedTo) {
            return this._reject(intent, "port_already_connected");
        }

        let metaBuilding;
        let outputKind = "shape";
        if (procKind === "painter") {
            if (portA.itemKind !== "shape" || portB.itemKind !== "color") {
                return this._reject(intent, "invalid_input_type", { expected: "shape+color" });
            }
            metaBuilding = gMetaBuildingRegistry.findByClass(MetaPainterBuilding);
        } else if (procKind === "mixer") {
            if (portA.itemKind !== "color" || portB.itemKind !== "color") {
                return this._reject(intent, "invalid_input_type", { expected: "color+color" });
            }
            metaBuilding = gMetaBuildingRegistry.findByClass(MetaMixerBuilding);
            outputKind = "color";
        } else if (procKind === "stacker") {
            if (portA.itemKind !== "shape" || portB.itemKind !== "shape") {
                return this._reject(intent, "invalid_input_type", { expected: "shape+shape" });
            }
            metaBuilding = gMetaBuildingRegistry.findByClass(MetaStackerBuilding);
        } else {
            return this._reject(intent, "unknown_combiner");
        }

        const entA = this._getEntity(portA.entityUid);
        const entB = this._getEntity(portB.entityUid);
        if (!entA || !entB || entA.destroyed || entB.destroyed) {
            return this._reject(intent, "source_entity_missing");
        }
        const exitA = getSlotWorldExit(entA, portA.slotIndex);
        const exitB = getSlotWorldExit(entB, portB.slotIndex);
        const anchorX = Math.round((exitA.beltTile.x + exitB.beltTile.x) / 2);
        const anchorY = Math.round((exitA.beltTile.y + exitB.beltTile.y) / 2);

        const origins = findFreeProcessingOrigins(this.root, 2, 1, anchorX, anchorY, 8);
        if (origins.length === 0) {
            return this._reject(intent, "no_free_space");
        }
        let entity = null;
        let chosenOrigin = null;
        let routeA = null;
        let routeB = null;
        let lastReason = "route_blocked";
        let failedInput = null;
        const nodeId = this._nextNodeId();
        for (const origin of origins) {
            const placed = placeBuildingSafe(this.root, {
                metaBuilding,
                origin,
                rotation: 0,
                rotationVariant: 0,
                variant: defaultBuildingVariant,
            });
            if (!placed) {
                lastReason = "building_placement_failed";
                continue;
            }
            const attemptA = this._connectPortToEntitySlot(portA, placed, 0, nodeId);
            if (!attemptA.ok) {
                lastReason = attemptA.reason;
                failedInput = portA.id;
                deleteEntitiesSafe(this.root, [placed.uid]);
                continue;
            }
            const attemptB = this._connectPortToEntitySlot(portB, placed, 1, nodeId);
            if (!attemptB.ok) {
                lastReason = attemptB.reason;
                failedInput = portB.id;
                deleteEntitiesSafe(this.root, [...attemptA.beltUids, placed.uid]);
                this.edges = this.edges.filter(e => e.toNodeId !== nodeId);
                portA.connectedTo = null;
                continue;
            }
            entity = placed;
            chosenOrigin = origin;
            routeA = attemptA;
            routeB = attemptB;
            break;
        }
        if (!entity) {
            return this._reject(intent, lastReason, failedInput ? { failed_input: failedInput } : {});
        }

        const node = this._registerNode({
            id: nodeId,
            kind: procKind,
            entity,
            origin: chosenOrigin,
            inputPorts: [portA.id, portB.id],
            outputDefs: [{ name: "out", slotIndex: 0, itemKind: outputKind }],
            ownedUids: [entity.uid],
        });
        this.revision += 1;
        return this._recordReceipt({
            id: intent.id,
            session: this.session,
            action: intent.action,
            status: "completed",
            node_id: node.id,
            origin: node.origin,
            tiles_routed: routeA.tilesCount + routeB.tilesCount,
            outputs: node.outputPorts.map(pid => ({
                id: pid,
                expected: this.ports.get(pid)?.expected ?? null,
            })),
        });
    }

    _connectHub(intent, portId) {
        const port = this.ports.get(portId);
        if (!port) {
            return this._reject(intent, "port_not_found", { port_id: portId });
        }
        if (port.connectedTo) {
            return this._reject(intent, "port_already_connected", { port_id: portId });
        }
        if (port.itemKind !== "shape") {
            return this._reject(intent, "invalid_input_type", { expected: "shape", got: port.itemKind });
        }
        const entity = this._getEntity(port.entityUid);
        if (!entity || entity.destroyed) {
            return this._reject(intent, "source_entity_missing");
        }
        const exitInfo = getSlotWorldExit(entity, port.slotIndex);
        const candidates = getHubEntryCandidates()
            .map(entry => ({
                ...entry,
                key: `${entry.x},${entry.y}`,
                dist: Math.abs(entry.x - exitInfo.beltTile.x) + Math.abs(entry.y - exitInfo.beltTile.y),
            }))
            .filter(entry => !this.usedHubEntries.has(entry.key) && !this.root.map.getLayerContentXY(entry.x, entry.y, "regular"))
            .sort((a, b) => a.dist - b.dist);

        if (candidates.length === 0) {
            return this._reject(intent, "hub_full");
        }

        const reserved = this._getReservedPortTiles();
        for (const cand of candidates) {
            const route = routeBeltsAStar(this.root, exitInfo.beltTile, exitInfo.outDir, cand, cand.outDir, 25000, reserved);
            if (route.ok) {
                this.usedHubEntries.add(cand.key);
                this.edges.push({
                    fromPortId: port.id,
                    toNodeId: "HUB",
                    toSlotIndex: 0,
                    beltUids: route.entities,
                    hubEntryKey: cand.key,
                });
                port.connectedTo = "HUB";
                this.revision += 1;
                return this._recordReceipt({
                    id: intent.id,
                    session: this.session,
                    action: intent.action,
                    status: "completed",
                    hub_entry: cand.key,
                    tiles_routed: route.tilesCount,
                    expected: port.expected,
                });
            }
        }

        return this._reject(intent, "route_blocked");
    }

    _demolishNode(intent, nodeId) {
        const node = this.nodes.get(nodeId);
        if (!node) {
            return this._reject(intent, "node_not_found", { node_id: nodeId });
        }
        // Delete incoming and outgoing edges attached to this node
        const incomingEdges = this.edges.filter(e => e.toNodeId === nodeId);
        const outgoingEdges = this.edges.filter(e => e.fromPortId.startsWith(nodeId + ":"));
        for (const edge of incomingEdges) {
            deleteEntitiesSafe(this.root, edge.beltUids);
            const srcPort = this.ports.get(edge.fromPortId);
            if (srcPort) {
                srcPort.connectedTo = null;
            }
        }
        for (const edge of outgoingEdges) {
            deleteEntitiesSafe(this.root, edge.beltUids);
            if (edge.hubEntryKey) {
                this.usedHubEntries.delete(edge.hubEntryKey);
            }
        }
        this.edges = this.edges.filter(e => e.toNodeId !== nodeId && !e.fromPortId.startsWith(nodeId + ":"));
        deleteEntitiesSafe(this.root, node.ownedUids);
        for (const pid of node.outputPorts) {
            this.ports.delete(pid);
        }
        this.nodes.delete(nodeId);
        this._refreshPortExpectations();
        this.revision += 1;
        return this._recordReceipt({
            id: intent.id,
            session: this.session,
            action: intent.action,
            status: "completed",
            demolished: nodeId,
        });
    }

    _clearFactory(intent) {
        const uids = [];
        for (const entity of this.root.entityMgr.entities.values()) {
            if (!entity.components.Hub) {
                uids.push(entity.uid);
            }
        }
        deleteEntitiesSafe(this.root, uids);
        this.nodes.clear();
        this.ports.clear();
        this.edges = [];
        this.usedHubEntries.clear();
        this.revision += 1;
        return this._recordReceipt({
            id: intent.id,
            session: this.session,
            action: intent.action,
            status: "completed",
            cleared_entities: uids.length,
        });
    }

    act(intent) {
        if (!intent || typeof intent.id !== "string" || !intent.id) {
            return { status: "rejected", reason: "invalid_intent" };
        }
        const existing = this.receiptsById.get(intent.id);
        if (existing) {
            return existing;
        }
        if (intent.session !== this.session || String(intent.revision) !== String(this.revision)) {
            return this._reject(intent, "world_changed", {
                expected_session: this.session,
                expected_revision: String(this.revision),
            });
        }
        const action = String(intent.action || "");
        if (action === "wait_delivery") {
            return this._recordReceipt({
                id: intent.id,
                session: this.session,
                action,
                status: "completed",
                level: this.root.hubGoals.level,
                delivered: this.root.hubGoals.getCurrentGoalDelivered(),
                required: this.root.hubGoals.currentGoal.required,
            });
        }
        if (action === "clear_factory") {
            return this._clearFactory(intent);
        }
        if (action.startsWith("demolish:")) {
            return this._demolishNode(intent, action.slice("demolish:".length));
        }
        if (action.startsWith("tap_shape:")) {
            return this._tapDeposit(intent, "shape", action.slice("tap_shape:".length));
        }
        if (action.startsWith("tap_color:")) {
            if (!this.getUnlockedSummary().painter) {
                return this._reject(intent, "building_locked", { building: "painter" });
            }
            return this._tapDeposit(intent, "color", action.slice("tap_color:".length));
        }
        if (action.startsWith("connect_hub:")) {
            return this._connectHub(intent, action.slice("connect_hub:".length));
        }
        if (action.startsWith("attach:")) {
            const parts = action.split(":");
            if (parts.length !== 4) {
                return this._reject(intent, "invalid_action");
            }
            const portId = `${parts[1]}:${parts[2]}`;
            return this._attachProcessor(intent, portId, parts[3]);
        }
        if (action.startsWith("combine:")) {
            const rest = action.slice("combine:".length);
            const lastColon = rest.lastIndexOf(":");
            if (lastColon === -1) {
                return this._reject(intent, "invalid_action");
            }
            const pair = rest.slice(0, lastColon);
            const procKind = rest.slice(lastColon + 1);
            const plus = pair.indexOf("+");
            if (plus === -1) {
                return this._reject(intent, "invalid_action");
            }
            return this._combinePorts(intent, pair.slice(0, plus), pair.slice(plus + 1), procKind);
        }
        return this._reject(intent, "unknown_action");
    }
}
