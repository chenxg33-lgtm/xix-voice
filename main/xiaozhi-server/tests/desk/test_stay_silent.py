"""听到不是对自己说的话：不出声，这一轮结束后断开。"""
from types import SimpleNamespace

from core.providers.tools.server_plugins.plugin_executor import ServerPluginExecutor
from plugins_func.functions import stay_silent as plugin
from plugins_func.register import Action


def test_ends_the_conversation_without_a_word():
    conn = SimpleNamespace(close_after_chat=False)
    result = plugin.stay_silent(conn)
    assert conn.close_after_chat is True
    assert result.action is Action.NONE and not result.response


def test_is_always_offered_to_the_model():
    conn = SimpleNamespace(config={
        "selected_module": {"Intent": "function_call"},
        "Intent": {"function_call": {"functions": []}},
    })
    executor = ServerPluginExecutor(conn)
    executor.config = conn.config
    assert "stay_silent" in executor.get_tools()
