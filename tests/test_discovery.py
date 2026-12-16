import asyncio
import hashlib
import hmac
import unittest
from unittest import mock

from aiohttp import WSServerHandshakeError, WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from stackchan.admin import Admin
from stackchan.discovery import Discovery, advertise
from stackchan.server import make_app
from stackchan.settings import SettingsFile
from support import Backend, copy_settings, make_people, make_prompts


KEY = "00112233445566778899aabb"
DEVICE = "aa:bb:cc:dd:ee:ff"
NONCE = "0123456789abcdef" * 2
ADMIN = {"Authorization": "Bearer robot-secret"}


def mac(key, text):
    return hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()


class DiscoveryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.settings_file = SettingsFile(copy_settings(self))
        await self.start_bridge()

    async def start_bridge(self):
        self.admin = Admin(make_prompts(self), make_people(self), self.settings_file)
        self.client = TestClient(TestServer(make_app("robot-secret", Backend(), self.admin)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def pair(self):
        identity = mac(KEY, "stackchan-id")[:16]
        code = "0011 2233 4455 6677\n8899 AABB " + identity[:4].upper()
        response = await self.client.post("/admin/api/pairings", json={"code": code}, headers=ADMIN)
        self.assertEqual(await response.json(), {"pairings": [identity]})
        return identity

    async def challenge(self, key):
        headers = {"StackChan-Key": mac(key, "stackchan-id")[:16], "StackChan-Nonce": NONCE,
                   "Device-Id": DEVICE, "Host": "wrong-address.local:1234"}
        response = await self.client.post("/xiaozhi/discover", headers=headers)
        self.assertEqual(response.status, 200)
        body = await response.text()
        self.assertEqual(len(body), 96)
        context = f"127.0.0.1:{self.client.port}/{DEVICE}/{NONCE}/{body[:32]}"
        self.assertEqual(body[32:], mac(key, "bridge/" + context))
        return {purpose: {"Authorization": "Bearer " + mac(key, purpose + "/" + context), "Device-Id": DEVICE}
                for purpose in ("voice", "battery")}

    async def connect(self, tickets):
        robot = await self.client.ws_connect("/xiaozhi/ws", headers=tickets["voice"])
        await robot.send_json({"type": "hello", "transport": "websocket", "version": 3,
                               "audio_params": {"format": "opus", "channels": 1, "sample_rate": 16000}})
        self.assertEqual((await robot.receive_json(timeout=2))["type"], "hello")
        return robot

    async def test_pair_persist_connect_and_revoke(self):
        self.assertEqual((await self.client.post("/admin/api/pairings")).status, 401)
        bad = await self.client.post("/admin/api/pairings", json={"code": KEY + "oops"}, headers=ADMIN)
        self.assertEqual(bad.status, 400)
        identity = await self.pair()
        await self.pair()  # retrying is idempotent
        file = self.admin.discovery.file
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(Discovery("robot-secret", file).paired(), [identity])
        status = await self.client.get("/admin/api/status", headers=ADMIN)
        self.assertNotIn(KEY, await status.text())
        tickets = await self.challenge(KEY)
        robot = await self.connect(tickets)
        with self.assertRaises(WSServerHandshakeError):
            await self.client.ws_connect("/xiaozhi/ws", headers=tickets["voice"])
        pending = await self.challenge(KEY)
        path = "/admin/api/pairings/" + identity
        self.assertEqual((await self.client.delete(path)).status, 401)
        removal = asyncio.create_task(self.client.delete(path, headers=ADMIN))
        self.assertEqual((await robot.receive(timeout=2)).type, WSMsgType.CLOSE)
        self.assertEqual((await removal).status, 200)
        self.assertEqual(Discovery("robot-secret", file).paired(), [])
        self.assertEqual((await self.client.get("/xiaozhi/ws", headers=pending["voice"])).status, 401)

    async def test_restart_preserves_pairing_but_invalidates_old_tickets(self):
        identity = await self.pair()
        old = await self.challenge(KEY)
        await self.client.close()
        await self.start_bridge()
        self.assertEqual(self.admin.discovery.paired(), [identity])
        self.assertEqual((await self.client.get("/xiaozhi/ws", headers=old["voice"])).status, 401)
        self.assertEqual((await self.client.get("/xiaozhi/battery/21", headers=old["battery"])).status, 401)
        fresh = await self.challenge(KEY)
        robot = await self.connect(fresh)
        await robot.close()

    async def test_malformed_discovery_does_not_issue_credentials(self):
        headers = {"StackChan-Key": mac("robot-secret", "stackchan-id")[:16],
                   "StackChan-Nonce": NONCE, "Device-Id": DEVICE}
        for invalid in ({"Device-Id": "a" * 17}, {"Device-Id": ":" * 17},
                        {"StackChan-Nonce": NONCE[:-1]}, {"StackChan-Key": "unknown"}):
            response = await self.client.post("/xiaozhi/discover", headers=headers | invalid)
            self.assertEqual(response.status, 404, invalid)
        self.assertFalse(self.admin.discovery.tickets)

    async def test_voice_and_battery_tickets_expire_independently(self):
        with mock.patch("stackchan.discovery.time") as clock:
            clock.monotonic.return_value = 0
            tickets = await self.challenge("robot-secret")
            clock.monotonic.return_value = 30
            self.assertEqual((await self.client.get("/xiaozhi/ws", headers=tickets["voice"])).status, 401)
            # Level 21 is outside the warning range, so a valid ticket reaches validation without speaking.
            battery = "/xiaozhi/battery/21"
            self.assertEqual((await self.client.get(battery, headers=tickets["battery"])).status, 400)
            clock.monotonic.return_value = 86400
            self.assertEqual((await self.client.get(battery, headers=tickets["battery"])).status, 401)

    async def test_manual_token_discovery_and_credential_scope(self):
        tickets = await self.challenge("robot-secret")
        self.assertNotEqual(tickets, await self.challenge("robot-secret"))
        for headers in tickets.values():
            self.assertEqual((await self.client.get("/admin/api/status", headers=headers)).status, 401)
        battery = "/xiaozhi/battery/21"
        self.assertEqual((await self.client.get(battery, headers=tickets["voice"])).status, 401)
        self.assertEqual((await self.client.get(battery, headers=tickets["battery"])).status, 400)
        for headers in [tickets["battery"], {**tickets["voice"], "Device-Id": "other"}]:
            self.assertEqual((await self.client.get("/xiaozhi/ws", headers=headers)).status, 401)
        self.assertEqual((await self.client.post("/xiaozhi/discover")).status, 404)
        self.assertEqual((await self.client.get("/xiaozhi/ota/robot-secret")).status, 200)

    async def test_bonjour_advertises_only_the_port_and_withdraws_on_shutdown(self):
        started = asyncio.Event()
        stopped = asyncio.Event()
        process = mock.Mock(returncode=None, terminate=stopped.set)

        async def wait():
            started.set()
            await stopped.wait()

        process.wait = wait
        with mock.patch("asyncio.create_subprocess_exec", return_value=process) as launch:
            task = asyncio.create_task(advertise(17890))
            await asyncio.wait_for(started.wait(), 2)
            self.assertEqual(launch.call_args.args, ("/usr/bin/dns-sd", "-R", "StackChan", "_stackchan._tcp",
                                                     "local.", "17890", "v=1"))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(stopped.is_set())
