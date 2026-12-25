"""「没事了」「息屏」这类话不经过大模型：马上回「好的」，说完就断开。"""
import asyncio
import re
import uuid
from typing import TYPE_CHECKING

from core.handle.sendAudioHandle import send_stt_message
from core.providers.tools.device_mcp import call_mcp_tool
from core.utils.dialogue import Message
from core.utils.util import remove_punctuation_and_length

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
SCREEN_OFF_TOOL = "self_screen_turn_off"

# 只认整句。「好的」「可以」可能是在回答问题，不算。
_LEAD = r"(?:艾瑞斯|爱瑞斯|iris|嗯+|啊|哦+|噢|那|好的?|行|ok)*"
_TAIL = r"(?:了|啦|吧|啊|哈|呢|谢谢你?|艾瑞斯|iris)*"
_END = re.compile(
    _LEAD
    + r"(?:没事儿?|没别的事儿?|没有?别的|没什么事儿?|没有了|没了|不用了|不聊|不说|先这样|就这样|就先这样"
    r"|谢谢你?|再见|拜拜|晚安|退下|你?退下|你?休息|结束对话)"
    + _TAIL,
    re.IGNORECASE,
)
# 「息屏」常被听成同音字。
_SCREEN_OFF = re.compile(
    _LEAD
    + r"(?:请|帮我|给我|麻烦)*(?:[息熄吸西习席]屏|黑屏|关屏"
    r"|(?:把)?屏幕(?:给我)?(?:关掉|关闭|关上|关|熄灭|熄掉|熄|息)"
    r"|(?:关掉|关闭|关上|关|熄灭|熄掉)(?:一下)?屏幕?)"
    r"(?:一下|掉)?"
    + _TAIL,
    re.IGNORECASE,
)


def _clean(text: str) -> str:
    return re.sub(r"[。、？！…]", "", remove_punctuation_and_length(text)[1])


def is_ending(text: str) -> bool:
    return _END.fullmatch(_clean(text)) is not None


def is_screen_off(text: str) -> bool:
    return _SCREEN_OFF.fullmatch(_clean(text)) is not None


async def _turn_screen_off(conn: "ConnectionHandler"):
    try:
        await call_mcp_tool(conn, conn.mcp_client, SCREEN_OFF_TOOL, "{}", timeout=5)
    except Exception as e:
        # 设备收到后可能先断开，等不到回执。
        conn.logger.bind(tag=TAG).info(f"息屏没等到回执: {e}")


async def handle_quick_end(conn: "ConnectionHandler", text: str) -> bool:
    screen_off = is_screen_off(text)
    if screen_off:
        client = getattr(conn, "mcp_client", None)
        if client is None or not await client.is_ready() or not client.has_tool(SCREEN_OFF_TOOL):
            return False
    elif not is_ending(text):
        return False

    from core.handle.intentHandler import speak_txt

    conn.logger.bind(tag=TAG).info("息屏并结束对话" if screen_off else "结束对话")
    await send_stt_message(conn, text)
    conn.client_abort = False
    conn.close_after_chat = True
    conn.sentence_id = uuid.uuid4().hex
    conn.dialogue.put(Message(role="user", content=text))
    if screen_off:
        conn.quick_end_task = asyncio.create_task(_turn_screen_off(conn))
    speak_txt(conn, "好的")
    return True
