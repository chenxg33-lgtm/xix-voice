"""火山鉴权头和日志脱敏：以前是装机时打的补丁，换版本就丢，2026-12-25 改进代码。"""
import re
from pathlib import Path

from core.providers.asr.doubao_stream import ASRProvider

CORE = Path(__file__).resolve().parents[2] / "core"


def test_asr_sends_new_console_key():
    asr = ASRProvider.__new__(ASRProvider)
    asr.appid, asr.access_token, asr.resource_id = "app", "fake", "res"
    assert asr.token_auth()["X-Api-Key"] == "fake"


def test_tts_sends_new_console_key_everywhere():
    text = (CORE / "providers/tts/huoshan_double_stream.py").read_text(encoding="utf-8")
    assert text.count('"X-Api-Key": self.access_token') == text.count('"X-Api-App-Key":') == 2


def test_logs_only_name_headers_and_params():
    for name in ("providers/asr/doubao_stream.py", "connection.py"):
        text = (CORE / name).read_text(encoding="utf-8")
        assert not re.search(r"\{(self\.)?(headers|request_params)\}", text), name
