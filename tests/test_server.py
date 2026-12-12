import asyncio
import unittest

from aiohttp import WSCloseCode, WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from stackchan.server import make_app
from stackchan.status import row


class Backend:
    mic_rate = 16000
    visemes = False

    async def start(self):
        pass

    async def stop(self):
        pass

    async def session(self, device):
        async for _ in device.events():  # a conversation lasts until the socket closes
            pass

    async def describe(self):
        return [row("Mode", "Test")]


class ShutdownTest(unittest.IsolatedAsyncioTestCase):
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
