"""Iris 桌面快照：副屏和语音共用的一份只读数据。

快照由另一个账户的 xix-desk-feed 定时写成 JSON 文件；本服务只读这个文件，
不持有 Iris 令牌，也不直接访问 Iris。文件路径在配置的 `iris_desk.snapshot`。
"""

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

from config.logger import setup_logging

PLACEHOLDER = "{{iris_desk}}"
IDENTITY_PLACEHOLDER = "{{iris_identity}}"
DEVICE_FIELDS = ("v", "waiting", "doing", "stuck", "next", "tasks", "projects", "volume", "volume_rev", "quiet", "quiet_rev")
MAX_BYTES = 256 * 1024
DEFAULT_MAX_AGE = 300
SEEN_INTERVAL = 10
TAG = __name__
logger = setup_logging()

_settings: Dict[str, Any] = {"path": None, "max_age": DEFAULT_MAX_AGE, "readings": {}, "heard": {}, "seen_file": None}
# 设备最近一次联系：取副屏数据或正在对话都算。写到 `iris_desk.seen_file`，给 xix-desk-feed 转报。
_seen: Dict[str, Any] = {"volume": None, "quiet": None, "written": None}


def configure(config: Dict[str, Any]) -> None:
    desk = config.get("iris_desk") or {}
    _settings["path"] = desk.get("snapshot") or None
    _settings["max_age"] = int(desk.get("max_age_seconds") or DEFAULT_MAX_AGE)
    _settings["seen_file"] = desk.get("seen_file") or None
    _settings["readings"], _settings["heard"] = {}, {}
    for word, value in (desk.get("readings") or {}).items():
        # 简写是「原文: 念法」；念法和用户的叫法不同时写成 {say: 念法, heard: [叫法, …]}。
        entry = value if isinstance(value, dict) else {"say": value}
        if word and entry.get("say"):
            say = str(entry["say"])
            _settings["readings"][str(word)] = say
            _settings["heard"][str(word)] = [str(h) for h in entry.get("heard") or [say]]
    _apply_readings(config)


def _apply_readings(config: Dict[str, Any]) -> None:
    """读音表并进所选 TTS 的替换词：合成时念读音，字幕由 TTS 模块还原成原文。"""
    if not _settings["readings"]:
        return
    tts = (config.get("TTS") or {}).get((config.get("selected_module") or {}).get("TTS"))
    if not isinstance(tts, dict):
        return
    words = list(tts.get("correct_words") or [])
    known = {item.split("|", 1)[0] for item in words}
    for word, reading in _settings["readings"].items():
        # 原样写法放最后：几种大小写共用一个读音，还原字幕时用最后一个。
        for form in dict.fromkeys((word.lower(), word.upper(), word.capitalize(), word)):
            if form not in known and form != word:
                words.append(f"{form}|{reading}")
        if word not in known:
            words.append(f"{word}|{reading}")
    tts["correct_words"] = words


def touch(volume: Optional[int] = None, quiet: Optional[bool] = None) -> None:
    """记下设备刚联系过。最多每 10 秒写一次；写失败只记日志，不影响设备。"""
    if volume is not None:
        _seen["volume"] = volume
    if quiet is not None:
        _seen["quiet"] = quiet
    path, now = _settings["seen_file"], time.monotonic()
    if not path or (_seen["written"] is not None and now - _seen["written"] < SEEN_INTERVAL):
        return
    _seen["written"] = now
    try:
        _write_seen(Path(path), {"at": int(time.time()), "volume": _seen["volume"], "quiet": _seen["quiet"]})
    except OSError as e:
        logger.bind(tag=TAG).warning(f"写设备联系时间失败: {type(e).__name__}")


def _write_seen(path: Path, data: Dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".seen.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        # 另一个账户要读；谁能进这个目录由目录权限管。
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _read() -> Optional[Dict[str, Any]]:
    if not _settings["path"]:
        return None
    try:
        with Path(_settings["path"]).open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("v") == 1 else None


def load(now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """读快照；没配置、读不到、格式不对或过期都返回 None。"""
    data = _read()
    try:
        age = (time.time() if now is None else now) - float(data["updated_at"])
    except (KeyError, ValueError, TypeError):
        return None
    return data if age <= _settings["max_age"] else None


def device_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """屏幕只拿它要画的字段，语音用的明细不下发。"""
    return {k: data[k] for k in DEVICE_FIELDS if k in data}


def voice_context() -> str:
    """给模型看的文字版；每轮对话现读，不经过提示词缓存。"""
    touch()
    data = load()
    if data is None:
        return "（现在读不到 Iris 的数据。用户问待办或项目时，直说暂时连不上，不要编。）"
    return str(data.get("voice") or "（没有待办和项目数据）")


def identity_context() -> str:
    """用户在 Iris 设备页定的名称和性格。快照过期也照用：它们不是会变旧的数据。"""
    data = _read() or {}
    lines = []
    if data.get("name"):
        lines.append(f"用户给你起的名字是「{data['name']}」，问起名字就说这个。")
    if data.get("persona"):
        lines.append(f"用户希望你的性格和说话方式：{data['persona']}\n与上面的说法不一致时，以这条为准。")
    for word in _settings["readings"]:
        heard = "".join(f"「{h}」" for h in _settings["heard"][word])
        lines.append(f"用户说{heard}或同音的词，指的就是「{word}」；你回答时照写「{word}」，不要拆成字母，也不要写成别的字。")
    return "\n".join(lines)
