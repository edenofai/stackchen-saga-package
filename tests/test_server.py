import asyncio
import unittest
from unittest import mock

from aiohttp import WSCloseCode, WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from stackchan.audio import Audio, FRAME_BYTES, FRAME_MS
from stackchan.camera import CAMERA
from stackchan.device import Device
from stackchan.server import make_app
from stackchan.tools import HEAD
from support import Backend


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def test_bootstrap_and_auth(self):
        async with TestClient(TestServer(make_app("robot-secret", Backend()))) as client:
            for method in ("GET", "POST"):
                response = await client.request(method, "/xiaozhi/ota/robot-secret")
                self.assertEqual(response.status, 200)
                websocket = (await response.json())["websocket"]
                self.assertEqual(websocket["version"], 3)
                self.assertEqual(websocket["token"], "robot-secret")
                self.assertTrue(websocket["url"].endswith("/xiaozhi/ws"))
            self.assertEqual((await client.post("/xiaozhi/ota/wrong")).status, 404)
            self.assertEqual((await client.get("/xiaozhi/ws")).status, 401)

    async def test_stopping_the_bridge_hangs_up_on_a_robot_in_a_session(self):
        client = TestClient(TestServer(make_app("robot-secret", Backend())))
        await client.start_server()
        # Like the firmware, the robot does not answer a close frame.
        robot = await client.ws_connect("/xiaozhi/ws", autoclose=False,
                                        headers={"Authorization": "Bearer robot-secret"})
        await robot.send_json({"type": "hello", "transport": "websocket", "version": 3,
                               "audio_params": {"format": "opus", "channels": 1, "sample_rate": 16000}})
        self.assertEqual((await robot.receive_json(timeout=5))["type"], "hello")

        stopping = asyncio.create_task(client.server.close())  # the bridge only: client.close() closes the robot
        try:
            # Without the hang-up, aiohttp holds the session open, deaf, for its 60 s shutdown timeout.
            message = await robot.receive(timeout=2)
            self.assertEqual((message.type, message.data), (WSMsgType.CLOSE, WSCloseCode.GOING_AWAY))
        finally:
            await robot.close()  # drops the connection, so the bridge stops waiting for a close reply
            await stopping
            await client.close()


class DeviceTest(unittest.IsolatedAsyncioTestCase):
    def test_audio_framing(self):
        for version in (1, 2, 3):
            with self.subTest(version=version):
                codec = Audio(version)
                packet = codec.encode(bytes(FRAME_BYTES))
                self.assertEqual(len(codec.decode(packet)), FRAME_BYTES)
                self.assertEqual(len(Audio(version, 16000).decode(packet)), FRAME_MS * 16 * 2)

    async def test_discovery_follows_tool_pages(self):
        device = Device(mock.AsyncMock(), {"version": 3, "features": {"mcp": True}}, "http://bridge/vision")
        device.rpc = mock.AsyncMock(side_effect=[{}, {"tools": [{"name": HEAD}], "nextCursor": "2"},
                                                 {"tools": [{"name": CAMERA}]}])
        self.assertEqual(await device.discover(), {HEAD, CAMERA})
        self.assertEqual(device.rpc.await_args_list[1:], [mock.call("tools/list", {"cursor": ""}),
                                                         mock.call("tools/list", {"cursor": "2"})])

    async def test_goodbye_waits_for_the_requested_reply(self):
        socket = mock.AsyncMock()
        device = Device(socket, {"version": 3}, "http://bridge/vision")
        device.sleep = True
        pending = True
        device.turn_busy = lambda: pending
        with mock.patch("stackchan.device.GOODBYE", 0):
            watcher = asyncio.create_task(device.hang_up_when_quiet())
            await asyncio.sleep(0)
            socket.close.assert_not_awaited()
            pending = False
            await asyncio.wait_for(watcher, 2)
        socket.close.assert_awaited_once()

    async def test_audio_waits_for_speaking_and_resyncs_after_a_gap(self):
        loop = asyncio.get_running_loop()
        sent = []

        class Socket:
            closed = False

            async def send_json(self, data):
                sent.append((loop.time(), data["type"]))

            async def send_bytes(self, data):
                sent.append((loop.time(), "audio"))

        device = Device(Socket(), {"version": 3}, "http://bridge/xiaozhi/vision")
        await device.play(bytes(FRAME_BYTES * 2))
        (started, kind), (first_audio, _) = sent[:2]
        self.assertEqual(kind, "tts")
        # The device discards audio that arrives before it has switched to speaking.
        self.assertGreaterEqual(first_audio - started, Device.SETTLE - 0.01)
        await asyncio.sleep(2 * FRAME_MS / 1000 + 0.1)  # both frames have played; the device is quiet
        await device.play(bytes(FRAME_BYTES * 2))
        # The frames after the gap share one resumed playback timeline.
        with self.assertLogs(level="INFO") as logs:
            await device.stop()
        self.assertIn("Speech paused 1 time(s)", logs.output[0])
