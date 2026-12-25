"""「没事了」「息屏」：不问大模型，回「好的」就结束。"""
import asyncio
import time
from types import SimpleNamespace

import pytest

from core.handle import intentHandler, quickEndHandle as quick


@pytest.mark.parametrize("text", [
    "没事了。", "没事", "嗯，没事儿了", "好的，没事了，谢谢", "不用了。", "没有了", "就这样吧",
    "艾瑞斯，退下吧", "再见！", "谢谢",
])
def test_endings(text):
    assert quick.is_ending(text) and not quick.is_screen_off(text)


@pytest.mark.parametrize("text", ["息屏。", "帮我息屏", "熄屏吧", "把屏幕关掉", "关屏幕", "关闭屏幕", "屏幕关了吧"])
def test_screen_off(text):
    assert quick.is_screen_off(text)


@pytest.mark.parametrize("text", [
    "好的", "可以", "没事了的话帮我看下待办", "谢谢你帮我看下待办", "不用了那个项目怎么样",
    "息屏时间改成一分钟", "屏幕亮一点", "关闭那个任务", "关了", "",
])
def test_other_words_go_to_the_model(text):
    assert not quick.is_ending(text) and not quick.is_screen_off(text)


def make_conn(tools):
    async def ready():
        return True

    log = SimpleNamespace(info=lambda *a: None)
    return SimpleNamespace(
        logger=SimpleNamespace(bind=lambda **k: log), close_after_chat=False, client_abort=True,
        sentence_id=None, dialogue=SimpleNamespace(put=lambda m: None),
        mcp_client=SimpleNamespace(is_ready=ready, has_tool=lambda name: name in tools),
    )


def run(monkeypatch, conn, text):
    spoken, called = [], []

    async def stt(conn, text):
        pass

    async def call(conn, client, name, args, timeout):
        called.append(name)

    monkeypatch.setattr(quick, "send_stt_message", stt)
    monkeypatch.setattr(quick, "call_mcp_tool", call)
    monkeypatch.setattr(intentHandler, "speak_txt", lambda conn, text: spoken.append(text))

    async def go():
        handled = await quick.handle_quick_end(conn, text)
        await asyncio.sleep(0)
        return handled

    return asyncio.run(go()), spoken, called


def test_says_one_word_and_closes(monkeypatch):
    conn = make_conn([])
    assert run(monkeypatch, conn, "没事了") == (True, ["好的"], [])
    assert conn.close_after_chat and conn.sentence_id


def test_turns_the_screen_off(monkeypatch):
    conn = make_conn([quick.SCREEN_OFF_TOOL])
    assert run(monkeypatch, conn, "息屏") == (True, ["好的"], [quick.SCREEN_OFF_TOOL])


def test_older_firmware_without_the_tool(monkeypatch):
    assert run(monkeypatch, make_conn([]), "息屏") == (False, [], [])


def test_a_long_hum_does_not_stall_the_server():
    started = time.perf_counter()
    text = "嗯" * 200 + "哦" * 200 + "怎么"
    assert not quick.is_ending(text) and not quick.is_screen_off(text)
    assert time.perf_counter() - started < 0.5
