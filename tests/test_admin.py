import asyncio
import io
import json
import logging
import os
import re
import unittest
import wave
from unittest import mock
from urllib.parse import urlencode

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from stackchan import llm
from stackchan.admin import Admin
from stackchan.audio import RATE
from stackchan.device import Device
from stackchan.local.speech import VoiceReferenceError
from stackchan.server import make_app
from stackchan.settings import FISH_MODEL, TTS_MODELS, SettingsFile, settings
from stackchan.status import INFO, STATUS, Log, Robots, announce, row
from stackchan.tools import HEAD
from support import Backend, copy_settings, make_people, make_prompts


class AdminTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.prompts = make_prompts(self)
        self.settings_file = copy_settings(self)
        self.log = Log()
        self.running = settings.model_copy(deep=True)  # a save updates it, so each test gets its own
        self.backend = Backend()
        self.admin = Admin(self.prompts, make_people(self), SettingsFile(self.settings_file),
                           log=self.log, running=self.running)
        self.client = TestClient(TestServer(make_app("robot-secret", self.backend, self.admin)))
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
                             ("POST", "/admin/api/speech/test"),
                             ("GET", "/admin/api/memory/people"), ("POST", "/admin/api/memory/people"),
                             ("PUT", "/admin/api/memory/people/1"), ("DELETE", "/admin/api/memory/people/1"),
                             ("POST", "/admin/api/memory/people/1/voice"),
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
        self.assertEqual(body["bridge"], [row("Language model", "test-model")])  # settings.json gets a row only when it needs one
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
        self.assertEqual(list(catalog), ["personality", "memory-summary", "low-battery"])
        personality = catalog["personality"]
        self.assertEqual((personality["text"], personality["file"]), ("Test prompt", "personality.md"))

        path = "/admin/api/prompts/personality"
        self.assertEqual((await self.api("PUT", path, {"text": "Be brief."}))[0], 428)  # no If-Match
        status, body, etag = await self.api("PUT", path, {"text": "Be brief."}, personality["etag"])
        self.assertEqual((status, body["etag"]), (200, etag))
        self.assertEqual(self.prompts.file("personality").read_text(encoding="utf-8"), "Be brief.\n")
        self.assertEqual(self.prompts["personality"], "Be brief.")
        self.assertEqual((await self.api("PUT", path, {"text": "Again."}, personality["etag"]))[0], 412)

        summary = catalog["memory-summary"]
        status, body, _ = await self.api("PUT", "/admin/api/prompts/memory-summary",
                                         {"text": "Summarize."}, summary["etag"])
        self.assertEqual(status, 400)
        self.assertEqual(body["errors"], [{"path": "memory-summary",
                                           "message": "Keep {messages}: StackChan fills it in."}])
        self.assertEqual((await self.api("PUT", "/admin/api/prompts/tools/show_emotion", {"text": "x"}, '"x"'))[0], 404)
        self.assertEqual((await self.api("PUT", path, {"words": "x"}, etag))[0], 400)

    async def test_preview_lists_active_prompt_and_tools(self):
        path = "/admin/api/preview"
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": ""}):
            status, preview, _ = await self.api("GET", path)
        self.assertEqual(status, 200)
        self.assertEqual(set(preview), {"system", "tools"})
        self.assertEqual(preview["system"], self.prompts["personality"])
        self.assertEqual([tool["name"] for tool in preview["tools"]],
                         ["express", "sleep", "search_web", "turn_head", "take_photo", "show", "speak", "stay_quiet"])
        self.assertTrue(all(tool["description"].strip() for tool in preview["tools"]))
        self.running.tools = self.running.tools.model_copy(update={"search_web": False})
        _, quiet, _ = await self.api("GET", path)
        self.assertEqual(quiet["system"], preview["system"])
        self.assertNotIn("search_web", [tool["name"] for tool in quiet["tools"]])

    async def test_edit_settings(self):
        status, body, etag = await self.api("GET", "/admin/api/settings")
        self.assertEqual(status, 200)
        sections = {"server", "llm", "speech", "tools"}
        self.assertEqual(set(body["data"]), sections)
        self.assertEqual(set(body["schema"]["properties"]), sections | {"$schema"})
        self.assertEqual(body["schema"]["title"], "StackChan settings")
        self.assertFalse(body["restart_needed"])
        data = body["data"]

        data["server"]["port"] = 12801
        data["llm"]["reasoning"] = "medium"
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
        self.assertEqual((saved["server"]["port"], saved["llm"]["reasoning"]), (12801, "medium"))
        # Reasoning and voices apply on their next use. The port and speech models wait for a restart.
        self.assertEqual((self.running.llm.reasoning, self.running.speech.voices.english), ("medium", "af_heart"))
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

    async def test_fish_tts_and_voices_in_admin_settings(self):
        voices = self.settings_file.parent / "models/voices"
        voices.mkdir(parents=True)
        (voices / "sample.wav").write_bytes(b"")
        (voices / "sample.txt").write_text("hello", encoding="utf-8")
        (voices / "incomplete.wav").write_bytes(b"")
        path = "/admin/api/settings"
        _, body, tag = await self.api("GET", path)
        self.assertEqual(body["fish_voices"], ["sample"])
        options = body["schema"]["$defs"]["Speech"]["properties"]["tts"]["examples"]
        self.assertEqual(options, ["mlx-community/Kokoro-82M-bf16", "mlx-community/fish-audio-s2-pro-8bit"])
        # Changing fish_voice applies live without a restart; switching the TTS model waits for a restart.
        body["data"]["speech"]["fish_voice"] = "sample"
        self.assertEqual((await self.api("PUT", path, {"data": body["data"]}, tag))[0], 200)
        self.assertEqual(self.running.speech.fish_voice, "sample")
        _, body, tag = await self.api("GET", path)
        self.assertFalse(body["restart_needed"])

        other = next(model for model in options if model != self.running.speech.tts)
        body["data"]["speech"]["tts"] = other
        self.assertEqual((await self.api("PUT", path, {"data": body["data"]}, tag))[0], 200)
        _, body, _ = await self.api("GET", path)
        self.assertEqual(body["data"]["speech"]["tts"], other)
        self.assertEqual(self.running.speech.tts, settings.speech.tts)
        self.assertTrue(body["restart_needed"])

    async def test_voice_preview_endpoint(self):
        voices = self.settings_file.parent / "models/voices"
        voices.mkdir(parents=True)
        (voices / "sample.wav").write_bytes(b"")
        (voices / "sample.txt").write_text("hello", encoding="utf-8")
        headers = {"Authorization": "Bearer robot-secret"}

        # Kokoro preview returns 24 kHz mono 16-bit WAV audio.
        resp = await self.client.post("/admin/api/speech/test", headers=headers,
                                      json={"tts": TTS_MODELS[0], "voice": "zf_xiaobei", "language": "mandarin"})
        self.assertEqual((resp.status, resp.content_type), (200, "audio/wav"))
        with wave.open(io.BytesIO(await resp.read()), "rb") as clip:
            self.assertEqual((clip.getnchannels(), clip.getsampwidth(), clip.getframerate()), (1, 2, RATE))
        self.assertEqual(self.backend.previews[-1], (TTS_MODELS[0], "zf_xiaobei", "mandarin"))

        # Fish Audio preview works for both the default voice and a reference voice.
        for voice in ("", "sample"):
            resp = await self.client.post("/admin/api/speech/test", headers=headers,
                                          json={"tts": FISH_MODEL, "voice": voice})
            self.assertEqual((resp.status, resp.content_type), (200, "audio/wav"))
            self.assertEqual(self.backend.previews[-1], (FISH_MODEL, voice, "english"))

        error = VoiceReferenceError("Could not use the reference recording and transcript for “sample”.")
        with mock.patch.object(self.backend, "preview_voice", side_effect=error), self.assertLogs(level="WARNING"):
            status, body, _ = await self.api("POST", "/admin/api/speech/test", {"tts": FISH_MODEL, "voice": "sample"})
        self.assertEqual((status, body), (422, {"error": str(error)}))

        # Reject invalid models, voices, languages, paths, and missing reference clips.
        for bad in ({"tts": "unknown/model", "voice": "af_bella"},
                    {"tts": TTS_MODELS[0], "voice": "af_bella", "language": "french"},
                    {"tts": TTS_MODELS[0], "voice": "not_a_voice", "language": "english"},
                    {"tts": TTS_MODELS[0], "voice": "af_bella", "language": "klingon"},
                    {"tts": FISH_MODEL, "voice": "../escape"},
                    {"tts": FISH_MODEL, "voice": "missing"}):
            status, _, _ = await self.api("POST", "/admin/api/speech/test", bad)
            self.assertEqual(status, 400, bad)

        # Overlapping preview requests get 409 instead of piling up on the MLX worker.
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_preview(tts, voice, language="english"):
            started.set()
            await release.wait()
            return self.backend.preview_pcm

        with mock.patch.object(self.backend, "preview_voice", side_effect=slow_preview):
            first = asyncio.create_task(self.client.post(
                "/admin/api/speech/test", headers=headers, json={"tts": FISH_MODEL, "voice": ""}))
            await started.wait()
            status, _, _ = await self.api("POST", "/admin/api/speech/test", {"tts": FISH_MODEL, "voice": ""})
            self.assertEqual(status, 409)
            release.set()
            self.assertEqual((await first).status, 200)

    async def test_cancelled_preview_keeps_the_slot_until_synthesis_finishes(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_preview(*args):
            started.set()
            await release.wait()
            return self.backend.preview_pcm

        payload = {"tts": FISH_MODEL, "voice": ""}
        request = mock.Mock(json=mock.AsyncMock(return_value=payload))
        with mock.patch.object(self.backend, "preview_voice", side_effect=slow_preview):
            handler = asyncio.create_task(self.admin.test_speech(request))
            await started.wait()
            synthesis = self.admin._speech_test
            try:
                handler.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await handler
                status, _, _ = await self.api("POST", "/admin/api/speech/test", payload)
                self.assertEqual(status, 409)
            finally:
                release.set()
            self.assertEqual((await synthesis).status, 200)
        self.assertEqual((await self.admin.test_speech(request)).status, 200)

    async def test_tools_setting_updates_preview_without_restart(self):
        path = "/admin/api/settings"
        _, body, tag = await self.api("GET", path)
        self.assertEqual(set(body["data"]["tools"]), {"show", "take_photo", "search_web", "search_provider"})
        body["data"]["tools"]["take_photo"] = False
        status, _, _ = await self.api("PUT", path, {"data": body["data"]}, tag)
        self.assertEqual(status, 200)
        self.assertFalse(self.running.tools.take_photo)

        _, after, tag = await self.api("GET", path)
        self.assertFalse(after["restart_needed"])

        status, preview, _ = await self.api("GET", "/admin/api/preview")
        self.assertEqual(status, 200)
        self.assertEqual([tool["name"] for tool in preview["tools"]],
                         ["express", "sleep", "search_web", "turn_head", "show", "speak", "stay_quiet"])
        expression = preview["tools"][0]["parameters"]["properties"]
        self.assertEqual(set(expression), {"emotion", "gesture"})
        self.assertIn("happy", expression["emotion"]["enum"])

        after["data"]["tools"]["search_web"] = False
        self.assertEqual((await self.api("PUT", path, {"data": after["data"]}, tag))[0], 200)
        _, preview, _ = await self.api("GET", "/admin/api/preview")
        self.assertEqual([tool["name"] for tool in preview["tools"]],
                         ["express", "sleep", "turn_head", "show", "speak", "stay_quiet"])
        expression = preview["tools"][0]["parameters"]["properties"]
        self.assertEqual(set(expression), {"emotion", "gesture"})
        self.assertEqual(expression["gesture"]["enum"], ["nod", "shake_head"])

    async def test_missing_tavily_key_does_not_block_saves(self):
        """Without TAVILY_API_KEY, the bridge searches with DuckDuckGo and Home says so; saving settings still works."""
        path = "/admin/api/settings"
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": "tvly-test"}):
            _, body, tag = await self.api("GET", path)
            self.assertTrue(body["tavily_available"])
            data = body["data"]
            data["tools"]["search_provider"] = "tavily"
            status, _, tag = await self.api("PUT", path, {"data": data}, tag)
            self.assertEqual(status, 200)

        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": ""}):  # the bridge restarted without the key
            _, body, tag = await self.api("GET", path)
            self.assertFalse(body["tavily_available"])
            data = body["data"]
            self.assertEqual(data["tools"]["search_provider"], "tavily")
            data["speech"]["show_speech_bubble"] = not data["speech"]["show_speech_bubble"]  # an unrelated edit
            status, _, tag = await self.api("PUT", path, {"data": data}, tag)
            self.assertEqual(status, 200)
            data["speech"]["voices"]["french"] = "af_bella"  # only real problems stop a save
            status, error, _ = await self.api("PUT", path, {"data": data}, tag)
            self.assertEqual(status, 400)
            self.assertEqual(error["errors"], [
                {"path": "speech.voices.french", "message": "af_bella is not a French voice"}])

    async def test_openai_models_use_fixed_endpoint_and_cloud_key(self):
        requests = 0

        async def models(request):
            nonlocal requests
            requests += 1
            if request.headers.get("Authorization") != "Bearer cloud-key":
                return web.json_response({"error": "private upstream details"}, status=401)
            ids = ["o3-mini", "text-embedding-3-small", "gpt-4o-realtime-preview", "gpt-4.1-mini",
                   "gpt-image-1", "gpt-4o-mini-transcribe", "gpt-5", "whisper-1"]
            return web.json_response({"data": [{"id": model} for model in ids]})

        server = web.Application()
        server.router.add_get("/v1/models", models)
        upstream = TestServer(server)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        self.enterContext(mock.patch.dict(llm.CLOUD, openai=llm.CLOUD["openai"]._replace(url=str(upstream.make_url("/v1")))))
        self.enterContext(mock.patch.dict(os.environ, {"OPENAI_API_KEY": "cloud-key", "LLM_API_KEY": "local-key"}))
        path = "/admin/api/models?provider=openai&url=http://127.0.0.1:9/v1"
        for _, body, _ in await asyncio.gather(self.api("GET", path), self.api("GET", path)):
            self.assertEqual(body["models"], ["gpt-4.1-mini", "gpt-5", "o3-mini"])
            self.assertNotIn("gpt-4.1-mini", body["reasoning"])
            self.assertEqual(body["reasoning"]["gpt-5"], ["minimal", "low", "medium", "high"])
            self.assertEqual(body["reasoning"]["o3-mini"], ["low", "medium", "high"])
        self.assertEqual(requests, 1)
        for key in ("wrong-secret", ""):
            os.environ["OPENAI_API_KEY"] = key
            status, body, _ = await self.api("GET", path)
            self.assertEqual((status, body["models"]), (200, []))
            self.assertIn("OPENAI_API_KEY", body["error"])
            self.assertNotIn("wrong-secret", body["error"])
            self.assertNotIn("private upstream details", body["error"])

    async def test_claude_and_gemini_model_lists(self):
        async def claude(request):
            self.assertEqual(request.headers["Authorization"], "Bearer claude-key")
            self.assertIn("anthropic-version", request.headers)
            if request.query.get("after_id") == "claude-a":
                return web.json_response({"data": [{"id": "claude-b"}], "has_more": False})
            return web.json_response({"data": [{"id": "claude-a"}], "has_more": True, "last_id": "claude-a"})

        async def gemini(request):
            self.assertEqual(request.headers["x-goog-api-key"], "gemini-key")
            self.assertNotIn("Authorization", request.headers)
            if request.query.get("pageToken") == "next":
                return web.json_response({"models": [{"name": "models/gemini-pro",
                                                      "supportedGenerationMethods": ["generateContent"]}]})
            return web.json_response({"nextPageToken": "next", "models": [
                {"name": "models/gemini-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-embedding", "supportedGenerationMethods": ["embedContent"]},
                {"name": "models/gemini-flash-image", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-flash-tts", "supportedGenerationMethods": ["generateContent"]},
            ]})

        server = web.Application()
        server.router.add_get("/v1/models", claude)
        server.router.add_get("/v1beta/models", gemini)
        upstream = TestServer(server)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        for provider, key, expected in [("anthropic", "claude-key", ["claude-a", "claude-b"]),
                                        ("gemini", "gemini-key", ["gemini-flash", "gemini-pro"])]:
            cloud = llm.CLOUD[provider]._replace(url=str(upstream.make_url("")).rstrip("/"))
            path = f"/admin/api/models?provider={provider}&url=http://127.0.0.1:9/v1"
            with mock.patch.dict(llm.CLOUD, {provider: cloud}), mock.patch.dict(os.environ, {cloud.key_env: ""}):
                self.assertIn(cloud.key_env, (await self.api("GET", path))[1]["error"])
                os.environ[cloud.key_env] = key
                self.assertEqual((await self.api("GET", path))[1]["models"], expected)

    async def test_repeated_model_cursor_stops_without_caching_partial_results(self):
        requests = []

        async def models(request):
            requests.append(request.query.get("after_id"))
            if len(requests) <= 2:
                return web.json_response({"data": [{"id": "a"}], "has_more": True, "last_id": "a"})
            return web.json_response({"data": [{"id": "b"}], "has_more": False})

        server = web.Application()
        server.router.add_get("/v1/models", models)
        async with TestServer(server) as upstream:
            cloud = llm.CLOUD["anthropic"]._replace(url=str(upstream.make_url("")).rstrip("/"))
            with mock.patch.dict(llm.CLOUD, anthropic=cloud), mock.patch.dict(os.environ, ANTHROPIC_API_KEY="key"):
                path = "/admin/api/models?provider=anthropic"
                self.assertEqual((await self.api("GET", path))[1]["models"], [])
                self.assertEqual(requests, [None, "a"])
                self.assertEqual((await self.api("GET", path))[1]["models"], ["b"])

    async def test_bad_model_list_request_is_not_reported_as_denied_access(self):
        async def models(request):
            return web.json_response({"error": "private upstream details"}, status=400)

        server = web.Application()
        server.router.add_get("/v1/models", models)
        async with TestServer(server) as upstream:
            url = str(upstream.make_url("")).rstrip("/")
            with self.assertRaisesRegex(llm.ModelError, "HTTP 400") as error:
                await llm._fetch_models("anthropic", url, "key")
            self.assertNotIn("denied access", str(error.exception))
            self.assertNotIn("private upstream details", str(error.exception))

    async def test_empty_local_list_is_retryable_and_success_expires(self):
        ids = []

        async def models(request):
            return web.json_response({"data": [{"id": model} for model in ids]})

        server = web.Application()
        server.router.add_get("/v1/models", models)
        upstream = TestServer(server)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        path = "/admin/api/models?" + urlencode({"url": str(upstream.make_url("/v1"))})
        _, body, _ = await self.api("GET", path)
        self.assertIn("no models", body["error"])
        with mock.patch.dict(llm.LIST_TTL, local=0):
            ids.append("local-model")
            self.assertEqual((await self.api("GET", path))[1], {"models": ids})
        ids.append("another-model")
        self.assertEqual((await self.api("GET", path))[1], {"models": ids})

    async def test_new_model_server_does_not_wait_for_the_previous_one(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def fetch(provider, url, key):
            if url == "http://slow":
                started.set()
                await release.wait()
            return [url]

        catalog = llm.ModelCatalog()
        with mock.patch.object(llm, "_fetch_models", side_effect=fetch) as request:
            async with asyncio.timeout(2), asyncio.TaskGroup() as tasks:
                tasks.create_task(catalog.list("local", "http://slow"))
                await started.wait()
                self.assertEqual(await catalog.list("local", "http://new"), ["http://new"])
                release.set()
            self.assertEqual(await catalog.list("local", "http://new"), ["http://new"])
            self.assertEqual(request.await_count, 2)

    async def test_switch_to_openai_keeps_local_settings(self):
        path = "/admin/api/settings"
        _, body, tag = await self.api("GET", path)
        data = body["data"]
        data["llm"].update(provider="local", local_model="test-local")
        status, _, tag = await self.api("PUT", path, {"data": data}, tag)
        self.assertEqual(status, 200)
        local = self.running.llm.model
        data["llm"].update(provider="openai", openai_model="gpt-5-mini", openai_reasoning="minimal")
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            status, error, _ = await self.api("PUT", path, {"data": data}, tag)
            self.assertEqual(status, 400)
            self.assertIn("OPENAI_API_KEY", error["errors"][0]["message"])
            self.assertEqual(self.running.llm.model, local)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "cloud-key"}):
            self.assertEqual((await self.api("PUT", path, {"data": data}, tag))[0], 200)
            self.assertEqual(self.running.llm.model, "gpt-5-mini")
            _, body, tag = await self.api("GET", path)
            self.assertFalse(body["restart_needed"])
            self.assertNotIn("cloud-key", json.dumps(body))
        data["llm"]["provider"] = "local"
        self.assertEqual((await self.api("PUT", path, {"data": data}, tag))[0], 200)
        self.assertEqual(self.running.llm.model, local)
        self.assertEqual(self.running.llm.openai_model, "gpt-5-mini")
        self.assertEqual(self.running.llm.openai_reasoning, "minimal")
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            _, offline, _ = await self.api("GET", "/admin/api/models?provider=openai")
            self.assertIn("minimal", offline["reasoning"]["gpt-5-mini"])
            _, draft, _ = await self.api("GET", "/admin/api/models?provider=openai&model=gpt-6-luna")
            self.assertEqual(draft["models"], [])
            self.assertIn("none", draft["reasoning"]["gpt-6-luna"])

    async def test_models(self):
        self.enterContext(mock.patch.dict(os.environ, {"LLM_API_KEY": "local-key", "OPENAI_API_KEY": "cloud-key"}))

        async def redirect(request):
            raise web.HTTPTemporaryRedirect("/v1/models/")

        async def models(request):
            self.assertEqual(request.headers["Authorization"], "Bearer local-key")
            return web.json_response({"object": "list", "data": [
                {"id": "qwen/qwen3.6-35b-a3b", "object": "model"}, {"id": "plain-llm", "object": "model"}]})

        server = web.Application()
        server.router.add_get("/v1/models", redirect)
        server.router.add_get("/v1/models/", models)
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
                         ["INFO:root:Language model: test-model",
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
