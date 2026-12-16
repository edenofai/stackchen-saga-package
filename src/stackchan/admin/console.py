"""The /admin page: edit prompts, settings and the people StackChan knows in a browser. Its API takes the robot's
token as a bearer token."""

import asyncio
import logging
import os
import time
from pathlib import Path

from aiohttp import web

from .. import llm
from ..audio import wav_bytes
from ..local.speech import VoiceReferenceError
from ..prompts import REGISTRY, with_people
from ..settings import (CODES, PATHS, TTS_MODELS, Conflict, Invalid, SettingsFile, fish_voice_name, kokoro, list_voices,
                        schema, settings, validate)
from ..status import Log, row
from ..tools import ALL_DEVICE_TOOLS, tool_specs
from .http import json_body, problem
from .memory import Memory


WEB = Path(__file__).with_name("web")
# The README's banner, served from the project folder.
BANNER = Path(__file__).resolve().parents[3] / "docs" / "banners" / "pocket-kaiju-hero.webp"
# The page's stylesheets and modules, by their path under /admin/, and the banner. FileResponse types them from
# Python's built-in table, not the system's, so modules always get the JavaScript type they need to load.
FILES = {**{path.relative_to(WEB).as_posix(): path for path in WEB.rglob("*") if path.suffix in (".css", ".js")},
         "banner.webp": BANNER}


class Admin:
    def __init__(self, prompts, people, settings_file=None, log=None, running=None):
        """people: the store the Memory tab edits. running: the settings the bridge runs with, which a save updates."""
        self.prompts, self.people = prompts, people
        self.settings_file = settings_file or SettingsFile()
        self.running = running or settings
        self.log = log or Log()  # main() also hands it every log record
        self.started = time.time()
        self._speech_test = None

    def register(self, app, authorized, backend, robots, discovery, sockets):
        """authorized(request) is the bridge's check that a request carries its token."""
        self.backend, self.robots = backend, robots
        self.discovery, self.sockets = discovery, sockets

        def authorize(handler):
            async def checked(request):
                if not authorized(request):
                    return problem(401, "Wrong or missing token")
                return await handler(request)
            return checked

        app.router.add_get("/admin", self.page)
        app.router.add_get("/admin/", self.page)
        for name in FILES:
            app.router.add_get(f"/admin/{name}", self.asset)
        app.router.add_get("/admin/api/status", authorize(self.status))
        app.router.add_post("/admin/api/pairings", authorize(self.pair))
        app.router.add_delete("/admin/api/pairings/{identity}", authorize(self.forget))
        app.router.add_get("/admin/api/prompts", authorize(self.list_prompts))
        app.router.add_put("/admin/api/prompts/{name:.+}", authorize(self.save_prompt))
        app.router.add_get("/admin/api/preview", authorize(self.preview))
        app.router.add_get("/admin/api/settings", authorize(self.read_settings))
        app.router.add_put("/admin/api/settings", authorize(self.save_settings))
        app.router.add_get("/admin/api/models", authorize(self.models))
        app.router.add_post("/admin/api/speech/test", authorize(self.test_speech))
        Memory(self.people).register(app, authorize, backend)

    async def page(self, request):
        return web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    async def asset(self, request):  # FileResponse answers 404 itself when the file is missing
        return web.FileResponse(FILES[request.path.removeprefix("/admin/")], headers={"Cache-Control": "no-cache"})

    async def status(self, request):
        """Home: the running bridge, the robots it has seen, and the log lines numbered above ?after=."""
        try:
            after = int(request.query.get("after", "0"))
        except ValueError:
            return problem(400, "after must be a log line number")
        bridge = [*await self.backend.describe(), *self.settings_rows()]
        return web.json_response({"now": time.time(), "started": self.started, "bridge": bridge,
                                  "robots": self.robots.report(), "pairings": self.discovery.paired(),
                                  "log": self.log.since(after)})

    async def pair(self, request):
        try:
            self.discovery.pair((await json_body(request)).get("code"))
        except ValueError as exc:
            return problem(400, str(exc))
        except OSError:
            return problem(500, "Could not save the pairing")
        return web.json_response({"pairings": self.discovery.paired()})

    async def forget(self, request):
        identity = request.match_info["identity"]
        try:
            self.discovery.forget(identity)
        except ValueError as exc:
            return problem(404, str(exc))
        except OSError:
            return problem(500, "Could not remove the pairing")
        await asyncio.gather(*(ws.close() for ws, pairing in self.sockets.items() if pairing == identity))
        return web.json_response({"pairings": self.discovery.paired()})

    def settings_rows(self):
        """A warning row when settings.json differs from what the bridge runs with, else no row."""
        try:
            data, _ = self.settings_file.read()
        except (OSError, ValueError):
            return [row("settings.json", "Unreadable", "Fix it before the bridge next starts", problem=True)]
        if self.restart_needed(data):
            return [row("settings.json", "Changed since the bridge started", "Restart the bridge to apply it",
                        problem=True)]
        return []

    def restart_needed(self, data):
        return data != self.running.model_dump(mode="json")

    async def list_prompts(self, request):
        return web.json_response({"prompts": self.prompts.catalog()})

    async def save_prompt(self, request):
        name = request.match_info["name"]
        if name not in REGISTRY:
            return problem(404, f"No prompt named {name}")
        body = await json_body(request)
        if not isinstance(body.get("text"), str):
            return problem(400, "Send the prompt as {\"text\": ...}")
        return saved(lambda if_match: self.prompts.save(name, body["text"], if_match), request)

    async def preview(self, request):
        """The system prompt and tools the agent uses with Saga firmware, including the people in Memory."""
        self.prompts.reload()
        return web.json_response({
            "system": with_people(self.prompts["personality"], self.people.all()),
            "tools": tool_specs(device_tools=ALL_DEVICE_TOOLS, enabled=self.running.tools),
        })

    async def read_settings(self, request):
        try:
            data, tag = self.settings_file.read()
        except (OSError, ValueError) as exc:
            return problem(500, f"Can't read settings.json ({exc}). Fix the file, then try again.")
        # After a save only the settings that wait for a restart can differ, unless the file was edited by hand.
        return web.json_response({"data": data, "schema": schema(), "restart_needed": self.restart_needed(data),
                                  "tavily_available": bool(os.environ.get("TAVILY_API_KEY")),
                                  "fish_voices": list_voices(self.settings_file.file.parent / PATHS["voices"])},
                                 headers={"ETag": tag})

    async def save_settings(self, request):
        body = await json_body(request)
        if not isinstance(body.get("data"), dict):
            return problem(400, "Send the settings as {\"data\": {...}}")

        def save(if_match):
            validated = validate(body["data"])
            config = validated.llm
            if config.provider != self.running.llm.provider:
                try:
                    llm.endpoint(config.provider, config.base_url)
                except llm.ModelError as exc:
                    raise Invalid([{"path": "llm.provider", "message": str(exc)}]) from None
            tag = self.settings_file.save(validated, if_match)
            self.running.apply(validated)
            return tag

        return saved(save, request)

    async def models(self, request):
        """List models for the draft provider. Only Local uses the draft URL."""
        provider = request.query.get("provider", "local")
        try:
            listed = await self.backend.models.list(provider, request.query.get("url", ""))
            result = {"models": listed}
        except llm.ModelError as exc:
            result = {"models": [], "error": str(exc)}
        if provider in llm.CLOUD:
            # Include the saved model even when discovery is offline.
            saved_model = getattr(self.running.llm, f"{provider}_model")
            result["reasoning"] = await asyncio.to_thread(llm.reasoning_choices, provider,
                                                         [*result["models"], saved_model])
        return web.json_response(result)

    async def test_speech(self, request):
        """Generate a short WAV sample for the draft TTS model and voice."""
        body = await json_body(request)
        tts, voice = body.get("tts"), body.get("voice")
        language = body.get("language", "english")
        if not isinstance(tts, str) or (tts not in TTS_MODELS and tts != self.running.speech.tts):
            return problem(400, "Choose a supported speech synthesis model.")
        if not isinstance(voice, str):
            return problem(400, "Choose a voice to test.")
        if tts.rsplit("/", 1)[-1].lower().startswith(("fish-", "fish_")):
            try:
                voice = fish_voice_name(voice)
            except ValueError as exc:
                return problem(400, str(exc))
            if voice and voice not in list_voices(self.settings_file.file.parent / PATHS["voices"]):
                return problem(400, f"Missing reference files for “{voice}” in models/voices/.")
            language = "english"
        else:
            if not isinstance(language, str) or language not in CODES:
                return problem(400, "Choose a supported language.")
            if voice not in kokoro(language) and voice != getattr(self.running.speech.voices, language):
                return problem(400, f"{voice} is not a valid {language} voice.")
        if self._speech_test is not None:
            return problem(409, "Wait for the current voice test to finish.")
        # aiohttp cancels disconnected handlers. Keep the slot occupied until the MLX worker finishes.
        self._speech_test = asyncio.create_task(self._speech_sample(tts, voice, language))
        return await asyncio.shield(self._speech_test)

    async def _speech_sample(self, tts, voice, language):
        try:
            pcm = await self.backend.preview_voice(tts, voice, language)
            if not pcm:
                raise ValueError("Speech synthesis returned no audio")
            return web.Response(body=wav_bytes(pcm), content_type="audio/wav",
                                headers={"Cache-Control": "no-store"})
        except VoiceReferenceError as exc:
            logging.warning("%s (%s)", exc, exc.__cause__)
            return problem(422, str(exc))
        except Exception:
            logging.exception("Could not generate a voice sample")
            return problem(500, "Could not generate a voice sample. Check the bridge log.")
        finally:
            self._speech_test = None


def saved(save, request):
    """Run save(if_match) under HTTP's optimistic concurrency: 428 without If-Match, 412 if the file moved on."""
    if_match = request.headers.get("If-Match")
    if not if_match:
        return problem(428, "Send If-Match with the ETag you last read")
    try:
        tag = save(if_match)
    except Invalid as exc:
        return problem(400, "Not saved: fix the highlighted fields", errors=exc.errors)
    except Conflict:
        return problem(412, "The file changed since you opened it")
    return web.json_response({"etag": tag}, headers={"ETag": tag})
