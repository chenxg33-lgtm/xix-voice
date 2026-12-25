"""刚连上、识别组件还没就绪时说的话要留住，不能丢。"""
import asyncio
import queue
from types import SimpleNamespace

from core.connection import ConnectionHandler


def test_audio_before_components_are_ready_is_kept():
    async def run():
        ready = asyncio.Event()
        ready.set()
        conn = SimpleNamespace(
            bind_completed_event=ready, need_bind=False, vad=None, asr=None,
            conn_from_mqtt_gateway=False, asr_audio_queue=queue.Queue(),
            _decode_opus_packet=lambda packet: b"pcm:" + packet,
        )
        await ConnectionHandler._route_message(conn, b"1")
        await ConnectionHandler._route_message(conn, b"2")
        return [conn.asr_audio_queue.get_nowait() for _ in range(2)]

    assert asyncio.run(run()) == [b"pcm:1", b"pcm:2"]
