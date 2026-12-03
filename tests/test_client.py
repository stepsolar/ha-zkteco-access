"""Client dell'integrazione verso l'add-on e verso Gestione Hotel (server finto con aiohttp)."""
import asyncio
import importlib.util
import pathlib

import pytest

aiohttp = pytest.importorskip("aiohttp")
from aiohttp import web  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "zk_api", pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "zkteco_access" / "api.py")
api = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(api)

KEY = "ghzk_prova"


def make_app(prefix: str, key: str):
    seen = []

    def ok(req):
        if key and req.headers.get("Authorization") != f"Bearer {key}":
            return web.json_response({"error": "accesso negato"}, status=403)
        return None

    async def state(req):
        return ok(req) or web.json_response({"doors": [{"id": 1, "name": "Ingresso"}], "panels": []})

    async def door_open(req):
        if (r := ok(req)):
            return r
        seen.append((req.match_info["id"], await req.json()))
        return web.json_response({"ok": True})

    async def stream(req):
        if (r := ok(req)):
            return r
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(req)
        await resp.write(b": ping\n\n")
        await resp.write(b'data: {"type": "event", "n": 1}\n\n')
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_get(prefix + "/api/state", state)
    app.router.add_post(prefix + "/api/doors/{id}/open", door_open)
    app.router.add_get(prefix + "/api/stream", stream)
    return app, seen


async def _serve(app):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, port


def test_gestione_hotel():
    async def run():
        app, seen = make_app("/api/zkteco", KEY)
        runner, port = await _serve(app)
        try:
            async with aiohttp.ClientSession() as s:
                c = api.AddonClient(s, token=KEY, url=f"http://127.0.0.1:{port}/")
                assert c.base == f"http://127.0.0.1:{port}/api/zkteco/"
                assert (await c.state())["doors"][0]["name"] == "Ingresso"
                await c.open_door(1, 5)
                assert seen == [("1", {"seconds": 5})]
                msgs = [m async for m in c.stream()]
                assert msgs == [{"type": "event", "n": 1}]
                bad = api.AddonClient(s, token="ghzk_sbagliata", url=f"http://127.0.0.1:{port}")
                with pytest.raises(api.AddonError) as err:
                    await bad.state()
                assert err.value.kind == "forbidden" and "Gestione Hotel" in str(err.value)
        finally:
            await runner.cleanup()
    asyncio.run(run())


def test_addon_invariato():
    async def run():
        app, _ = make_app("", "")
        runner, port = await _serve(app)
        try:
            async with aiohttp.ClientSession() as s:
                c = api.AddonClient(s, "127.0.0.1", port)
                assert c.base == f"http://127.0.0.1:{port}/"
                assert "doors" in await c.state()
            async with aiohttp.ClientSession() as s:
                c = api.AddonClient(s, "127.0.0.1", 9)
                with pytest.raises(api.AddonError) as err:
                    await c.state()
                assert err.value.kind == "connect" and "127.0.0.1:9" in str(err.value)
        finally:
            await runner.cleanup()
    asyncio.run(run())
