"""Iris 桌面快照：副屏和语音共用的一份只读数据。

快照由另一个账户的 xix-desk-feed 定时写成 JSON 文件；本服务只读这个文件，
不持有 Iris 令牌，也不直接访问 Iris。文件路径在配置的 `iris_desk.snapshot`。
"""

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

PLACEHOLDER = "{{iris_desk}}"
DEVICE_FIELDS = ("v", "waiting", "doing", "stuck", "next", "tasks", "projects")
MAX_BYTES = 256 * 1024
DEFAULT_MAX_AGE = 300

_settings: Dict[str, Any] = {"path": None, "max_age": DEFAULT_MAX_AGE}


def configure(config: Dict[str, Any]) -> None:
    desk = config.get("iris_desk") or {}
    _settings["path"] = desk.get("snapshot") or None
    _settings["max_age"] = int(desk.get("max_age_seconds") or DEFAULT_MAX_AGE)


def load(now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """读快照；没配置、读不到、格式不对或过期都返回 None。"""
    if not _settings["path"]:
        return None
    try:
        with Path(_settings["path"]).open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        data = json.loads(raw)
        age = (time.time() if now is None else now) - float(data["updated_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if data.get("v") != 1 or age > _settings["max_age"]:
        return None
    return data


def device_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """屏幕只拿它要画的字段，语音用的明细不下发。"""
    return {k: data[k] for k in DEVICE_FIELDS if k in data}


def voice_context() -> str:
    """给模型看的文字版；每轮对话现读，不经过提示词缓存。"""
    data = load()
    if data is None:
        return "（现在读不到 Iris 的数据。用户问待办或项目时，直说暂时连不上，不要编。）"
    return str(data.get("voice") or "（没有待办和项目数据）")
