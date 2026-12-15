from __future__ import annotations

import logging

from aiohttp import web

log = logging.getLogger(__name__)


async def health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "emad-viva-storebot"})


def make_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health)
    return app


async def start_health_server(port: int) -> web.AppRunner:
    runner = web.AppRunner(make_app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    log.info("health endpoint listening on port %s", port)
    return runner
