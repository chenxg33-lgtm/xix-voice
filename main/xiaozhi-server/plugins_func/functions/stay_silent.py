from typing import TYPE_CHECKING

from config.logger import setup_logging
from plugins_func.register import Action, ActionResponse, ToolType, register_function

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

stay_silent_function_desc = {
    "type": "function",
    "function": {
        "name": "stay_silent",
        "description": (
            "听到的话不是对你说的时调用：别人之间在聊天、开会、打电话、电视或视频的声音，"
            "或者只有听不出意思的只言片语。调用后不出声并退出对话。调用时不要同时输出任何文字。"
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


@register_function("stay_silent", stay_silent_function_desc, ToolType.SYSTEM_CTL)
def stay_silent(conn: "ConnectionHandler"):
    """不接话，这一轮结束后断开；要再说话得重新叫名字。"""
    conn.close_after_chat = True
    logger.bind(tag=TAG).info("不是对我说的话，不接")
    return ActionResponse(action=Action.NONE, result="已保持安静", response="")
