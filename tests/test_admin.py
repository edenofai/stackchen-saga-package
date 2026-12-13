import asyncio
import json
import logging
import os
import re
import unittest
from unittest import mock
from urllib.parse import urlencode

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from stackchan import llm
from stackchan.admin import Admin
from stackchan.device import Device
from stackchan.server import make_app
from stackchan.settings import SettingsFile, settings
from stackchan.status import INFO, STATUS, Log, Robots, announce, row
from stackchan.tools import HEAD
from support import Backend, copy_settings, make_people, make_prompts


class AdminTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.prompts = make_prompts(self)
        self.settings_file = copy_settings(self)
        self.log = Log()
        self.running = settings.model_copy(deep=True)  # a save updates it, so each test gets its own
        self.client = TestClient(TestServer(make_app("robot-secret", Backend(), Admin(
            self.prompts, make_people(self), SettingsFile(self.settings_file), log=self.log, running=self.running))))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def api(self, method, path, body=None, etag=None, token="robot-secret"):
        headers = {"Authorization": f"Bearer {token}", **({"If-Match": etag} if etag else {})}
        response = await self.client.request(method, path, json=body, headers=headers)
        return response.status, await response.json(), response.headers.get("ETag")

    async def test_page_is_open_but_the_api_needs_the_token(self):
        page = await self.client.get("/admin")
        self.assertEqual(page.status, 200)
        html = await page.text()
        self.assertIn("<title>Stackchan Saga Console</title>", html)
        self.assertIn('<span class="brand-name">Stackchan Saga Console</span>', html)
        # Everything the page links, and every module its scripts import, with a type the browser accepts.
        kinds = {"css": "text/css", "js": "text/javascript", "webp": "image/webp"}
        pending, seen = re.findall(r'(?:href|src)="(/admin/[^"]+)"', html) + ["/admin/banner.webp"], set()
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            asset = await self.client.get(path)
            self.assertEqual((asset.status, asset.content_type), (200, kinds[path.rsplit(".", 1)[-1]]), path)
            if path.endswith(".js"):
                folder = path.rsplit("/", 1)[0]
                pending += [f"{folder}/{name}" for name in re.findall(r'from "\./([\w-]+\.js)"', await asset.text())]
        self.assertIn("/admin/js/settings.js", seen)
        self.assertIn("/admin/js/memory.js", seen)
        self.assertEqual((await self.client.get("/admin/settings.py")).status, 404)
        for method, path in [("GET", "/admin/api/status"), ("GET", "/admin/api/prompts"),
                             ("PUT", "/admin/api/prompts/personality"),
                             ("GET", "/admin/api/preview"), ("GET", "/admin/api/settings"),
                             ("PUT", "/admin/api/settings"), ("GET", "/admin/api/models"),
                             ("GET", "/admin/api/memory/people"), ("POST", "/admin/api/memory/people"),
                             ("PUT", "/admin/api/memory/people/1"), ("DELETE", "/admin/api/memory/people/1"),
                             ("POST", "/admin/api/memory/people/1/voice"),
                             ("DELETE", "/admin/api/memory/people/1/voice"),
                             ("DELETE", "/admin/api/memory/listening")]:
            for token in ("", "wrong"):
                self.assertEqual((await self.api(method, path, {}, token=token))[0], 401, (method, path, token))

    async def test_home_status(self):
        logger = logging.getLogger("stackchan.test-home")
        logger.addHandler(self.log)
        self.addCleanup(logger.removeHandler, self.log)
        logger.setLevel(logging.DEBUG)
        logger.debug("Not kept")
        logger.info("Heard (english): hello")
        status, body, _ = await self.api("GET", "/admin/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(body["bridge"], [row("Mode", "Test")])  # settings.json gets a row only when it needs one
        self.assertEqual(body["robots"], [])
        self.assertLessEqual(body["started"], body["now"])
        self.assertEqual([(line["level"], line["text"]) for line in body["log"]], [("info", "Heard (english): hello")])

        logger.warning("Timed out waiting for the device camera")
        _, body, _ = await self.api("GET", f"/admin/api/status?after={body['log'][-1]['id']}")
        self.assertEqual([(line["level"], line["text"]) for line in body["log"]],
                         [("warning", "Timed out waiting for the device camera")])
        self.assertEqual((await self.api("GET", "/admin/api/status?after=x"))[0], 400)

        data = json.loads(self.settings_file.read_text(encoding="utf-8"))
        data["server"]["port"] += 1
        self.settings_file.write_text(json.dumps(data), encoding="utf-8")
        _, body, _ = await self.api("GET", "/admin/api/status")
        self.assertEqual(body["bridge"][-1], row("settings.json", "Changed since the bridge started",
                                                 "Restart the bridge to apply it", problem=True))

        self.settings_file.write_text("{", encoding="utf-8")  # broken by hand while the bridge runs
        status, body, _ = await self.api("GET", "/admin/api/settings")
        self.assertEqual(status, 500)
        self.assertTrue(body["error"].startswith("Can't read settings.json ("), body["error"])
        _, body, _ = await self.api("GET", "/admin/api/status")
        self.assertEqual(body["bridge"][-1]["value"], "Unreadable")

    async def test_edit_a_prompt(self):
        status, body, _ = await self.api("GET", "/admin/api/prompts")
        self.assertEqual(status, 200)
        catalog = {entry["name"]: entry for entry in body["prompts"]}
        self.assertEqual(list(catalog), ["personality", "local/memory-summary", "system/low-battery"])
        personality = catalog["personality"]
        self.assertEqual((personality["text"], personality["file"]), ("Test prompt", "personality.md"))

        path = "/admin/api/prompts/personality"
        self.assertEqual((await self.api("PUT", path, {"text": "Be brief."}))[0], 428)  # no If-Match
        status, body, etag = await self.api("PUT", path, {"text": "Be brief."}, personality["etag"])
        self.assertEqual((status, body["etag"]), (200, etag))
        self.assertEqual(self.prompts.file("personality").read_text(encoding="utf-8"), "Be brief.\n")
        self.assertEqual(self.prompts["personality"], "Be brief.")
        self.assertEqual((await self.api("PUT", path, {"text": "Again."}, personality["etag"]))[0], 412)

        summary = catalog["local/memory-summary"]
        status, body, _ = await self.api("PUT", "/admin/api/prompts/local/memory-summary",
                                         {"text": "Summarize."}, summary["etag"])
        self.assertEqual(status, 400)
        self.assertEqual(body["errors"], [{"path": "local/memory-summary",
                                           "message": "Keep {messages}: StackChan fills it in."}])
        self.assertEqual((await self.api("PUT", "/admin/api/prompts/tools/show_emotion", {"text": "x"}, '"x"'))[0], 404)
        self.assertEqual((await self.api("PUT", path, {"words": "x"}, etag))[0], 400)

    async def test_preview_matches_each_backend(self):
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": ""}):
            status, local, _ = await self.api("GET", "/admin/api/preview?backend=local")
        self.assertEqual(status, 200)
        self.assertTrue(local["search"])
        self.assertEqual(local["system"], self.prompts["personality"])
        self.assertEqual([tool["name"] for tool in local["tools"]],
                         ["express", "end_conversation", "search_web", "turn_head", "take_photo", "speak", "stay_quiet"])
        self.assertTrue(all(tool["description"].strip() for tool in local["tools"]))
        _, local_quiet, _ = await self.api("GET", "/admin/api/preview?backend=local&search=0")
        self.assertEqual(local_quiet["system"], local["system"])
        self.assertNotIn("search_web", [tool["name"] for tool in local_quiet["tools"]])

        _, realtime, _ = await self.api("GET", "/admin/api/preview?backend=realtime")
        self.assertTrue(realtime["search"])
        self.assertEqual(realtime["system"], self.prompts["personality"])
        self.assertEqual(realtime["tools"], [tool for tool in local["tools"] if tool["name"] != "speak"])
        _, quiet, _ = await self.api("GET", "/admin/api/preview?backend=realtime&search=0")
        self.assertNotIn("search_web", [tool["name"] for tool in quiet["tools"]])
        self.assertEqual((await self.api("GET", "/admin/api/preview?backend=other"))[0], 400)

    async def test_edit_settings(self):
        status, body, etag = await self.api("GET", "/admin/api/settings")
        self.assertEqual(status, 200)
        self.assertNotIn("$schema", body["data"])
        self.assertEqual(body["schema"]["title"], "StackChan settings")
        self.assertFalse(body["restart_needed"])
        data = body["data"]

        data["server"]["port"] = 12801
        data["realtime"]["voice"] = "cedar"
        data["speech"].update(asr="mlx-community/Qwen3-ASR-test", tts="mlx-community/Kokoro-test")
        data["speech"]["voices"]["english"] = "af_heart"
        data["speech"]["voices"]["french"] = "af_bella"
        status, body, _ = await self.api("PUT", "/admin/api/settings", {"data": data}, etag)
        self.assertEqual(status, 400)
        self.assertEqual(body["errors"], [{"path": "speech.voices.french", "message": "af_bella is not a French voice"}])

        data["speech"]["voices"]["french"] = "ff_siwis"
        status, body, new_etag = await self.api("PUT", "/admin/api/settings", {"data": data}, etag)
        self.assertEqual((status, body["etag"]), (200, new_etag))
        saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["$schema"], "./settings.schema.json")
        self.assertEqual((saved["server"]["port"], saved["realtime"]["voice"]), (12801, "cedar"))
        # The voices apply from their next use; the port and the speech models wait for a restart.
        self.assertEqual((self.running.realtime.voice, self.running.speech.voices.english), ("cedar", "af_heart"))
        self.assertEqual((self.running.server.port, self.running.speech.asr, self.running.speech.tts),
                         (settings.server.port, settings.speech.asr, settings.speech.tts))
        _, body, _ = await self.api("GET", "/admin/api/settings")
        self.assertTrue(body["restart_needed"])
        self.assertEqual((await self.api("PUT", "/admin/api/settings", {"data": data}, etag))[0], 412)

    async def test_speech_bubble_in_older_settings(self):
        self.running.speech.show_speech_bubble = False
        data = json.loads(self.settings_file.read_text(encoding="utf-8"))
        data["speech"].pop("show_speech_bubble", None)
        self.settings_file.write_text(json.dumps(data), encoding="utf-8")
        path = "/admin/api/settings"
        _, body, tag = await self.api("GET", path)
        self.assertIs(body["data"]["speech"]["show_speech_bubble"], False)
        self.assertFalse(body["restart_needed"])
        for enabled in (True, False):
            body["data"]["speech"]["show_speech_bubble"] = enabled
            self.assertEqual((await self.api("PUT", path, {"data": body["data"]}, tag))[0], 200)
            _, body, tag = await self.api("GET", path)
            self.assertIs(body["data"]["speech"]["show_speech_bubble"], enabled)
            self.assertIs(self.running.speech.show_speech_bubble, enabled)  # applied without a restart
            self.assertFalse(body["restart_needed"])

    async def test_tools_setting_updates_preview_without_restart(self):
        path = "/admin/api/settings"
        _, body, tag = await self.api("GET", path)
        body["data"]["tools"]["gestures"] = False
        body["data"]["tools"]["take_photo"] = False
        status, _, _ = await self.api("PUT", path, {"data": body["data"]}, tag)
        self.assertEqual(status, 200)
        self.assertFalse(self.running.tools.gestures)
        self.assertFalse(self.running.tools.take_photo)

        _, after, tag = await self.api("GET", path)
        self.assertFalse(after["restart_needed"])

        status, preview, _ = await self.api("GET", "/admin/api/preview?backend=local")
        self.assertEqual(status, 200)
        self.assertEqual([tool["name"] for tool in preview["tools"]],
                         ["express", "end_conversation", "search_web", "turn_head", "speak", "stay_quiet"])
        expression = preview["tools"][0]["parameters"]["properties"]
        self.assertEqual(set(expression), {"emotion"})
        self.assertIn("happy", expression["emotion"]["enum"])

        after["data"]["tools"].update(gestures=True, show_emotion=False, look=False)
        self.assertEqual((await self.api("PUT", path, {"data": after["data"]}, tag))[0], 200)
        _, preview, _ = await self.api("GET", "/admin/api/preview?backend=realtime")
        self.assertEqual([tool["name"] for tool in preview["tools"]],
                         ["express", "end_conversation", "search_web", "stay_quiet"])
        expression = preview["tools"][0]["parameters"]["properties"]
        self.assertEqual(set(expression), {"gesture"})
        self.assertEqual(expression["gesture"]["enum"], ["nod", "shake_head"])

    async def test_missing_tavily_key_does_not_block_saves(self):
        """Without TAVILY_API_KEY, Local searches with DuckDuckGo and Home says so; saving settings still works."""
        path = "/admin/api/settings"
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": "tvly-test"}):
            _, body, tag = await self.api("GET", path)
            self.assertTrue(body["tavily_available"])
            data = body["data"]
            data["local"]["web_search"] = "tavily"
            status, _, tag = await self.api("PUT", path, {"data": data}, tag)
            self.assertEqual(status, 200)

        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": ""}):  # the bridge restarted without the key
            _, body, tag = await self.api("GET", path)
            self.assertFalse(body["tavily_available"])
            data = body["data"]
            self.assertEqual(data["local"]["web_search"], "tavily")
            data["speech"]["show_speech_bubble"] = not data["speech"]["show_speech_bubble"]  # an unrelated edit
            status, _, tag = await self.api("PUT", path, {"data": data}, tag)
            self.assertEqual(status, 200)
            data["speech"]["voices"]["french"] = "af_bella"  # only real problems stop a save
            status, error, _ = await self.api("PUT", path, {"data": data}, tag)
            self.assertEqual(status, 400)
            self.assertEqual(error["errors"], [
                {"path": "speech.voices.french", "message": "af_bella is not a French voice"}])

    async def test_models(self):
        async def models(request):
            self.assertEqual(request.headers["Authorization"], f"Bearer {llm.KEY}")
            return web.json_response({"object": "list", "data": [
                {"id": "qwen/qwen3.6-35b-a3b", "object": "model"}, {"id": "plain-llm", "object": "model"}]})

        server = web.Application()
        server.router.add_get("/v1/models", models)
        upstream = TestServer(server)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        base_url = str(upstream.make_url("/v1"))
        for url in (base_url, base_url + "/"):  # the base URL as typed, before it is saved
            body = (await self.api("GET", "/admin/api/models?" + urlencode({"url": url})))[1]
            self.assertEqual(body, {"models": ["qwen/qwen3.6-35b-a3b", "plain-llm"]})
        for url in ("http://127.0.0.1:9/v1", str(upstream.make_url("")), "127.0.0.1:1234/v1", ""):
            body = (await self.api("GET", "/admin/api/models?" + urlencode({"url": url})))[1]
            self.assertEqual(body["models"], [])  # the page explains instead of failing
            self.assertIn(f"No OpenAI-compatible server answers at {url}.", body["error"])


class StartupLinesTest(unittest.IsolatedAsyncioTestCase):
    async def test_every_part_reports_in_one_format(self):
        with self.assertLogs(level="INFO") as logs:
            client = TestClient(TestServer(make_app("robot-secret", Backend())))
            await client.start_server()
            await client.close()
            announce(row("Language model", "qwen", "No answer from http://127.0.0.1:9/v1", problem=True))
        self.assertEqual([line for line in logs.output if ":root:" in line],  # asyncio notes the server closing
                         ["INFO:root:Mode: Test",
                          "WARNING:root:Language model: qwen — No answer from http://127.0.0.1:9/v1"])


class RobotsTest(unittest.IsolatedAsyncioTestCase):
    async def test_reads_what_the_firmware_reports(self):
        reports = {
            STATUS: {"audio_speaker": {"volume": 70}, "screen": {"brightness": 80},
                     "battery": {"level": 78, "charging": True},
                     "network": {"type": "wifi", "ssid": "Home", "signal": "strong"}, "chip": {"temperature": 41.6}},
            INFO: {"mac_address": "7c:4f:ad:af:51:b0", "application": {"name": "xiaozhi", "version": "2.5.2"},
                   "board": {"name": "m5stack-stack-chan", "ip": "192.168.1.30", "rssi": -52}},
        }
        calls = []

        async def rpc(method, params, timeout=5):
            calls.append((method, params["name"]))
            return {"content": [{"type": "text", "text": json.dumps(reports[params["name"]])}], "isError": False}

        robots = Robots()
        device = Device(None, {"version": 3}, "http://bridge/xiaozhi/vision", device_id="7c:4f:ad:af:51:b0")
        device.rpc, device.tools = rpc, {STATUS, HEAD}
        robots.connected(device)
        watch = asyncio.create_task(robots.watch(device))
        await asyncio.sleep(0)
        self.assertEqual(calls, [])  # nothing is read before the robot's tools are known
        device.discovered.set()
        for _ in range(5):
            await asyncio.sleep(0)
        watch.cancel()
        self.assertEqual(calls, [("tools/call", INFO), ("tools/call", STATUS)])
        [robot] = robots.report()
        self.assertTrue(robot["connected"])
        self.assertEqual({key: robot[key] for key in ("id", "firmware", "board", "ip", "battery", "charging", "volume",
                                                     "wifi", "signal", "temperature", "tools", "reports")}, {
            "id": "7c:4f:ad:af:51:b0", "firmware": "2.5.2", "board": "m5stack-stack-chan", "ip": "192.168.1.30",
            "battery": 78, "charging": True, "volume": 70, "wifi": "Home", "signal": "strong", "temperature": 41.6,
            "tools": ["head"], "reports": True})

        robots.left(device)
        [robot] = robots.report()
        self.assertFalse(robot["connected"])
        self.assertEqual(robot["battery"], 78)  # the last reading stays for Home
        self.assertNotIn("session", robot)

    async def test_other_firmware_is_left_alone(self):
        robots = Robots()
        device = Device(None, {"version": 3}, "http://bridge/xiaozhi/vision")
        device.rpc = mock.AsyncMock()
        robots.connected(device)
        device.discovered.set()
        await robots.watch(device)  # returns at once: no self.get_device_status to call
        device.rpc.assert_not_called()
        self.assertEqual(robots.report()[0]["reports"], False)


if __name__ == "__main__":
    unittest.main()
