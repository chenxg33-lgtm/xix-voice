"""副屏快照：采集过滤、接口校验、每轮注入。"""
import asyncio
import importlib.util
import json
import time
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from core.api.desk_handler import DeskHandler
from core.auth import AuthManager
from core.utils import iris_desk
from core.utils.dialogue import Dialogue, Message

_FEED = Path(__file__).resolve().parents[4] / "desk" / "xix_desk_feed.py"
_spec = importlib.util.spec_from_file_location("xix_desk_feed", _FEED)
feed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(feed)


def ctx(key, title, permission="standard", chain=None):
    return {"key": key, "title": title, "permission": permission,
            "inheritance_chain": chain or [key], "last_activity_at": "2026-01-01"}


def task(title, state, key, **kw):
    return {"title": title, "state": state, "context_key": key,
            "assignee": None, "requested_by": None, "due_at": None, "updated_at": "", **kw}


class FakeIris:
    contexts = [
        ctx("a", "项目甲"), ctx("a-1", "子项", chain=["a-1", "a"]),
        ctx("g", "保密权限", "guarded"), ctx("t", "保密档位"), ctx("x-1", "排除"),
    ]
    tiers = {"a": "open", "a-1": "standard", "t": "guarded", "x-1": "open"}
    tasks = [
        task("在做的", "in_progress", "a-1", assignee="bot"),
        task("等我<b>\n回话", "waiting_me", "a", requested_by="me"),
        task("等别人", "waiting_me", "a", requested_by="other"),
        task("卡住的", "stuck", "a"),
        task("秘密一", "waiting_me", "g", requested_by="me"),
        task("秘密二", "waiting_me", "t", requested_by="me"),
        task("秘密三", "stuck", "x-1"),
        task("没挂卡", "stuck", None),
    ]

    def pages(self, path, key, **_):
        return [dict(r) for r in getattr(self, key)]

    def get(self, path):
        key, what = path.split("/")[-2:]
        if what == "privacy":
            return {"data": {"tier": self.tiers[key]}}
        return {"data": {"progress": {"done": 1, "total": 4}, "goal": None,
                         "current_stage": {"title": "第二段"}, "context_archived": False}}


@pytest.fixture
def snapshot(tmp_path):
    data = feed.collect(FakeIris(), "me", frozenset({"x-*"}))
    path = tmp_path / "desk.json"
    feed.write_atomic(path, data)
    iris_desk.configure({"iris_desk": {"snapshot": str(path)}})
    yield path, data
    iris_desk.configure({})


def test_collect_filters_and_counts(snapshot):
    _, data = snapshot
    assert (data["waiting"], data["doing"], data["stuck"]) == (1, 1, 1)
    assert [t["title"] for t in data["tasks"]] == ["等我b 回话", "卡住的", "在做的"]
    assert data["projects"] == [{"name": "项目甲", "done": 1, "total": 4, "waiting": 1, "doing": 1}]
    dumped = json.dumps(data, ensure_ascii=False)
    for hidden in ("秘密", "保密", "没挂卡", "排除"):
        assert hidden not in dumped


def test_own_todo_is_not_waiting():
    def is_what(state, **kw):
        task = {"state": state, "assignee": None, "requested_by": None, **kw}
        return feed.is_waiting(task, "me"), feed.is_own(task, "me")

    assert is_what("todo", assignee="me") == (False, True)
    assert is_what("in_progress", assignee="me") == (False, True)
    assert is_what("todo", assignee="bot") == (False, False)
    assert is_what("waiting_me", requested_by="me") == (True, False)
    assert is_what("waiting_me", assignee="me") == (True, False)


def test_failed_tier_lookup_aborts_round():
    class Broken(FakeIris):
        def get(self, path):
            raise feed.FeedError("privacy HTTP 503")

    with pytest.raises(feed.FeedError):
        feed.collect(Broken(), "me")


def test_stale_or_broken_snapshot_is_unavailable(snapshot):
    path, data = snapshot
    assert iris_desk.load() is not None
    assert iris_desk.load(now=time.time() + 301) is None
    path.write_text("[]")
    assert iris_desk.load() is None
    assert "暂时连不上" in iris_desk.voice_context()


def test_handler_requires_device_token(snapshot):
    path, _ = snapshot
    config = {"server": {"auth_key": "k" * 32}}
    token = AuthManager("k" * 32).generate_token("client", "device")
    good = {"Authorization": f"Bearer {token}", "Device-Id": "device", "Client-Id": "client"}

    handler = DeskHandler(config)

    async def run():
        app = web.Application()
        app.add_routes([web.get("/xiaozhi/desk", handler.handle_get)])
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/xiaozhi/desk")).status == 401
            assert (await client.get("/xiaozhi/desk", headers={**good, "Device-Id": "z"})).status == 401
            resp = await client.get("/xiaozhi/desk", headers=good)
            assert resp.status == 200
            body = await resp.json()
            assert body["waiting"] == 1 and "voice" not in body and "updated_at" not in body
            path.unlink()
            assert (await client.get("/xiaozhi/desk", headers=good)).status == 503

    asyncio.run(run())


def test_prompt_reads_snapshot_every_turn(snapshot):
    path, data = snapshot
    dialogue = Dialogue()
    dialogue.put(Message(role="system", content="资料：{{iris_desk}}"))
    assert "卡住的" in dialogue.get_llm_dialogue_with_memory()[0]["content"]
    data["voice"] = "换了"
    feed.write_atomic(path, data)
    assert dialogue.get_llm_dialogue_with_memory()[0]["content"] == "资料：换了"


def test_iris_template_renders():
    from jinja2 import Template

    root = Path(__file__).resolve().parents[2]
    text = Template((root / "iris-base-prompt.txt").read_text(encoding="utf-8")).render(
        base_prompt="你是 Iris", iris_desk=iris_desk.PLACEHOLDER,
        iris_identity=iris_desk.IDENTITY_PLACEHOLDER, current_time="{{current_time}}",
        language="中文", emoji_enabled=False)
    assert iris_desk.PLACEHOLDER in text and iris_desk.IDENTITY_PLACEHOLDER in text and "{{current_time}}" in text


def test_identity_follows_settings_even_when_stale(snapshot):
    path, data = snapshot
    dialogue = Dialogue()
    dialogue.put(Message(role="system", content="你是 Iris。{{iris_identity}}"))
    assert dialogue.get_llm_dialogue_with_memory()[0]["content"] == "你是 Iris。"
    feed.write_atomic(path, {**data, "name": "小艾", "persona": "话少", "updated_at": 0})
    text = dialogue.get_llm_dialogue_with_memory()[0]["content"]
    assert "小艾" in text and "话少" in text


def test_settings_kept_when_iris_fails():
    class Iris:
        def __init__(self, data):
            self.data, self.asked = data, None

        def get(self, path, **params):
            self.asked = (path, params)
            if self.data is None:
                raise feed.FeedError("HTTP 404")
            return {"data": self.data}

    iris = Iris({"name": "小艾", "persona": "温和\n话少", "volume": 60, "volume_rev": 2})
    got = feed.device_settings(iris, {"seen_age": 3}, {})
    assert got == {"name": "小艾", "persona": "温和 话少", "volume": 60, "volume_rev": 2}
    assert iris.asked == ("/api/v2/voice-device", {"seen_age": 3})
    assert feed.device_settings(Iris(None), {}, got) == got
    untouched = Iris({"name": "小艾", "persona": "", "volume": None, "volume_rev": 0})
    assert "volume" not in feed.device_settings(untouched, {}, {})
    quiet = Iris({"name": "小艾", "persona": "", "volume": None, "quiet": True, "quiet_rev": 3})
    got = feed.device_settings(quiet, {}, {})
    assert (got["quiet"], got["quiet_rev"]) == (True, 3)


def test_seen_goes_through_file(snapshot, tmp_path, monkeypatch):
    path, data = snapshot
    feed.write_atomic(path, {**data, "volume": 60, "volume_rev": 1})
    seen = tmp_path / "seen.json"
    monkeypatch.setattr(iris_desk, "_seen", {"volume": None, "quiet": None, "written": None})
    iris_desk.configure({"iris_desk": {"snapshot": str(path), "seen_file": str(seen)}})
    token = AuthManager("k" * 32).generate_token("client", "device")
    headers = {"Authorization": f"Bearer {token}", "Device-Id": "device",
               "Client-Id": "client", "X-Volume": "45", "X-Quiet": "1"}
    handler = DeskHandler({"server": {"auth_key": "k" * 32}})
    assert feed.device_seen(None) == {} and feed.device_seen(str(seen)) == {}

    async def run():
        app = web.Application()
        app.add_routes([web.get("/xiaozhi/desk", handler.handle_get)])
        async with TestClient(TestServer(app)) as client:
            await client.get("/xiaozhi/desk", headers={**headers, "Device-Id": "z"})
            assert not seen.exists()
            body = await (await client.get("/xiaozhi/desk", headers=headers)).json()
            assert (body["volume"], body["volume_rev"]) == (60, 1)

    asyncio.run(run())
    got = feed.device_seen(str(seen), now=time.time() + 40)
    assert 39 <= got["seen_age"] <= 41 and (got["volume"], got["quiet"]) == (45, 1)

    # 10 秒内不重写；对话不带音量，写的时候保留上次的。
    seen.unlink()
    iris_desk.touch()
    assert not seen.exists()
    iris_desk._seen["written"] -= iris_desk.SEEN_INTERVAL
    iris_desk.touch()
    assert feed.device_seen(str(seen))["volume"] == 45
    for broken in ("", "[]", "{}", '{"at": "x"}'):
        seen.write_text(broken)
        assert feed.device_seen(str(seen)) == {}

    # 目录没了也不影响设备取数据。
    iris_desk.configure({"iris_desk": {"seen_file": str(tmp_path / "gone" / "seen.json")}})
    iris_desk._seen["written"] = None
    iris_desk.touch(30)


def test_readings_are_spoken_but_not_shown():
    from core.providers.tts.base import TTSProviderBase

    class Tts(TTSProviderBase):
        async def text_to_speak(self, text, output_file):
            pass

    config = {
        "iris_desk": {"readings": {"abcd": "阿布"}},
        "selected_module": {"TTS": "X"},
        "TTS": {"X": {"output_dir": "tmp", "correct_words": ["甲|乙"]}},
    }
    iris_desk.configure(config)
    try:
        iris_desk.configure(config)  # 重复加载不会重复添加
        assert config["TTS"]["X"]["correct_words"].count("abcd|阿布") == 1
        tts = Tts(config["TTS"]["X"], True)
        for spelling in ("abcd", "ABCD", "Abcd"):
            tts._pending_prefix = ""
            spoken = []
            # 模型逐段吐字，一个词可能被切开。
            for piece in ("看", spelling[:2], spelling[2:], "官网"):
                done, tts._pending_prefix = tts._match_stream_text(piece)
                spoken += done
            assert "".join(spoken) == "看阿布官网"
        assert tts._restore_original_text("看阿布官网") == "看abcd官网"
        assert "用户说「阿布」或同音的词，指的就是「abcd」" in iris_desk.identity_context()
        iris_desk.configure({"iris_desk": {"readings": {"efgh": {"say": "effig", "heard": ["艾菲", "诶非"]}}}})
        text = iris_desk.identity_context()
        assert "「艾菲」「诶非」" in text and "「efgh」" in text and "effig" not in text
    finally:
        iris_desk.configure({})
    assert iris_desk.identity_context() == ""
