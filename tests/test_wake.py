import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import worker

ENV = {"WOL_MAC": "AA:BB:CC:DD:EE:0F", "WOL_HOST": "192.0.2.10", "WOL_BROADCAST": "192.0.2.255"}


class WakeTests(unittest.IsolatedAsyncioTestCase):
    async def post(self, awake, env=ENV, result=(0, "")):
        self.command = AsyncMock(return_value=result)
        with patch.dict(os.environ, env), patch.object(worker, "command", self.command), \
                patch.object(worker, "is_awake", AsyncMock(side_effect=awake)), \
                patch.object(worker, "WOL_WAIT_SECONDS", 0.05), patch.object(worker, "WOL_POLL_SECONDS", 0.01):
            app = web.Application()
            app.router.add_post("/wake", worker.wake)
            async with TestClient(TestServer(app)) as client:
                response = await client.post("/wake")
                return response.status, (await response.json())["message"]

    async def test_already_awake_sends_nothing(self):
        status, message = await self.post([True])
        self.assertEqual(status, 200)
        self.assertIn("이미 켜져", message)
        self.command.assert_not_awaited()

    async def test_wakes_and_waits(self):
        status, message = await self.post([False, False, True])
        self.assertEqual(status, 200)
        self.assertIn("켜졌습니다", message)
        args = self.command.await_args.args
        self.assertEqual(args[args.index("--network") + 1], "host")
        self.assertEqual(args[-2:], (ENV["WOL_MAC"], ENV["WOL_BROADCAST"]))

    async def test_no_answer(self):
        status, message = await self.post(lambda host: False)
        self.assertEqual(status, 200)
        self.assertIn("응답이 없습니다", message)

    async def test_send_failure(self):
        status, message = await self.post([False], result=(125, "no image"))
        self.assertEqual(status, 500)
        self.assertIn("no image", message)

    async def test_bad_config(self):
        for bad in ({"WOL_MAC": ""}, {"WOL_MAC": "--privileged"}, {"WOL_HOST": "x"}, {"WOL_BROADCAST": ""}):
            status, _ = await self.post([False], env=ENV | bad)
            self.assertEqual(status, 400)
            self.command.assert_not_awaited()

    async def test_port_answers(self):
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        self.assertTrue(await worker.port_answers("127.0.0.1", port))
        server.close()
        await server.wait_closed()
        self.assertTrue(await worker.port_answers("127.0.0.1", port))  # 거부도 켜진 상태

    def test_packet(self):
        sent = []

        class FakeSocket:
            def __init__(self, *args): pass
            def setsockopt(self, *args): pass
            def sendto(self, data, address): sent.append((data, address))

        with patch("socket.socket", FakeSocket), patch("time.sleep"), \
                patch("sys.argv", ["-c", ENV["WOL_MAC"], ENV["WOL_BROADCAST"]]):
            exec(worker.WOL_SCRIPT, {})
        self.assertEqual(sent, [(b"\xff" * 6 + bytes.fromhex("AABBCCDDEE0F") * 16, ("192.0.2.255", 9))] * 3)


if __name__ == "__main__":
    unittest.main()
