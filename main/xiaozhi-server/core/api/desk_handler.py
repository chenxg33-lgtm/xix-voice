from aiohttp import web

from core.api.base_handler import BaseHandler
from core.auth import AuthManager
from core.utils import iris_desk

TAG = __name__


class DeskHandler(BaseHandler):
    """副屏数据接口。令牌就是 OTA 下发给设备的 WebSocket 令牌，始终校验。"""

    def __init__(self, config: dict):
        super().__init__(config)
        server = config["server"]
        self.auth = AuthManager(
            secret_key=server["auth_key"],
            expire_seconds=(server.get("auth") or {}).get("expire_seconds"),
        )

    def _authorized(self, request) -> bool:
        header = request.headers.get("authorization", "")
        device_id = request.headers.get("device-id", "")
        client_id = request.headers.get("client-id", "")
        if not header.startswith("Bearer ") or not device_id or not client_id:
            return False
        return self.auth.verify_token(header[7:], client_id, device_id)

    async def handle_get(self, request):
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        volume = request.headers.get("x-volume", "")
        iris_desk.touch(int(volume) if volume.isascii() and volume.isdigit() and int(volume) <= 100 else None)
        data = iris_desk.load()
        if data is None:
            return web.json_response({"error": "unavailable"}, status=503)
        return web.json_response(
            iris_desk.device_payload(data), headers={"Cache-Control": "no-store"}
        )

    async def handle_seen(self, request):
        """设备几秒前联系过、音量多少；只答本机上的 xix-desk-feed。"""
        local = request.transport.get_extra_info("sockname")
        if request.remote not in ("127.0.0.1", local[0] if local else None):
            return web.json_response({"error": "forbidden"}, status=403)
        return web.json_response(iris_desk.seen(), headers={"Cache-Control": "no-store"})
