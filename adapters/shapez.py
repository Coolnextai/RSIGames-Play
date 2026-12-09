"""RSIGames-Play adapter for Shapez 1 (shapez Community Edition) via local HTTP bridge."""
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request

DEFAULT_BRIDGE_URL = "http://127.0.0.1:18765"
DEFAULT_OBSERVATION_TTL = 180
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _observation_ttl():
    raw = os.getenv("SHAPEZ_OBSERVATION_TTL", "").strip()
    if raw:
        try:
            return max(15.0, float(raw))
        except ValueError:
            pass
    return DEFAULT_OBSERVATION_TTL


def bridge_url(root):
    config_path = Path(root) / "config.json"
    if config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(cfg, dict) and isinstance(cfg.get("bridge_url"), str) and cfg["bridge_url"]:
                return cfg["bridge_url"].rstrip("/")
        except (OSError, ValueError):
            pass
    return os.getenv("SHAPEZ_BRIDGE_URL", DEFAULT_BRIDGE_URL).rstrip("/")


def _http_json(url, payload=None, timeout=3.5):
    data = None
    headers = {"Accept": "application/json"}
    method = "GET"
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with _DIRECT_OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _format_goal(view):
    level = view.get("level", 1)
    target = view.get("target_shape", "")
    required = view.get("required", 0)
    unit = "件/秒" if view.get("throughput_only") else "件"
    return (
        f"《异形工厂》第 {level} 关：生产并向枢纽交付 {required} {unit}图形 {target}。"
        f"图形码按层用 ':' 分隔，每层 4 象限依次为 [右上,右下,左下,左上]；"
        f"切割器 left(slot0) 输出左半(--,--,BL,TL)，right(slot1) 输出右半(TR,BR,--,--)；"
        f"注意将切割器多余半边接垃圾桶以防堵塞。"
    )


def features(observation):
    facts = observation.get("facts") or {}
    return {
        "level": facts.get("level"),
        "target_shape": facts.get("target_shape"),
        "has_warnings": bool(facts.get("warnings")),
        "node_count": len(facts.get("nodes") or []),
    }


def observe(root):
    url = bridge_url(root)
    try:
        raw = _http_json(f"{url}/observe", timeout=3.0)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ready": False, "reason": "waiting_for_shapez", "detail": str(exc)[:200]}

    if raw.get("ready") is not True:
        return {
            "ready": False,
            "reason": raw.get("reason") or "game_not_ready",
            **({"last_result": raw["last_result"]} if raw.get("last_result") else {}),
        }

    actions = []
    for item in raw.get("actions") or []:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
            actions.append({
                "id": item["id"],
                "description": str(item.get("description") or item["id"]),
            })

    facts = {
        "level": raw.get("level"),
        "target_shape": raw.get("target_shape"),
        "delivered": raw.get("delivered"),
        "required": raw.get("required"),
        "throughput_only": raw.get("throughput_only", False),
        "speed": raw.get("speed", 1),
        "seed": raw.get("seed"),
        "unlocked": raw.get("unlocked") or {},
        "deposits": raw.get("deposits") or {},
        "nodes": raw.get("nodes") or [],
        "hub_connections": raw.get("hub_connections", 0),
        "delivered_recent_counts": raw.get("delivered_recent_counts") or {},
        "warnings": raw.get("warnings") or [],
    }

    return {
        "ready": True,
        "session": str(raw["session"]),
        "revision": str(raw["revision"]),
        "goal": _format_goal(raw),
        "observed_at": time.time(),
        "valid_for": _observation_ttl(),
        "facts": facts,
        "actions": actions,
        "last_result": raw.get("last_result"),
    }


def act(root, intent):
    url = bridge_url(root)
    payload = {
        key: intent[key]
        for key in ("id", "session", "revision", "action", "subgoal")
        if key in intent
    }
    try:
        receipt = _http_json(f"{url}/act", payload=payload, timeout=5.0)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "id": intent["id"],
            "session": intent["session"],
            "action": intent["action"],
            "status": "unknown",
            "reason": str(exc)[:200],
        }
    if not isinstance(receipt, dict):
        return {
            "id": intent["id"],
            "session": intent["session"],
            "action": intent["action"],
            "status": "unknown",
            "reason": "invalid_bridge_response",
        }
    receipt.setdefault("id", intent["id"])
    receipt.setdefault("session", intent["session"])
    return receipt
