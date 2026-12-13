import asyncio
import unittest

import numpy as np
from aiohttp import ClientSession, web

from stackchan.admin import Admin
from stackchan.prompts import HEARD
from stackchan.server import make_app
from support import Backend, Listener, make_people, make_prompts


PEOPLE = "/admin/api/memory/people"
LISTENING = "/admin/api/memory/listening"
AUTH = {"Authorization": "Bearer robot-secret"}
VOICE = np.array([1, 0, 0], np.float32)
SAMPLE = (VOICE, 4.24)  # a voiceprint, and its seconds of speech


class MemoryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.prompts = make_prompts(self)
        self.people = make_people(self)
        self.listener = Listener()
        self.client = await self.serve(self.listener)

    async def serve(self, backend):
        # TestServer enables disconnect cancellation even when the bridge hasn't opted in.
        runner = web.AppRunner(make_app("robot-secret", backend, Admin(self.prompts, self.people)))
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        return await self.enterAsyncContext(ClientSession(base_url=f"http://127.0.0.1:{runner.addresses[0][1]}"))

    async def api(self, method, path, body=None, client=None):
        response = await (client or self.client).request(method, path, json=body, headers=AUTH)
        return response.status, await response.json()

    async def add(self, name, notes=""):
        return (await self.api("POST", PEOPLE, {"name": name, "notes": notes}))[1]["person"]["id"]

    async def recording(self, person_id, query=""):
        """A request for a voice sample, handed back once StackChan listens for it."""
        request = asyncio.create_task(self.api("POST", f"{PEOPLE}/{person_id}/voice{query}"))
        await asyncio.wait_for(self.listener.waiting.wait(), 5)
        return request

    async def test_add_edit_delete(self):
        self.assertEqual(await self.api("GET", PEOPLE), (200, {"people": [], "recording": True}))
        status, body = await self.api("POST", PEOPLE, {"name": " Anna ", "notes": "Jeffrey's sister."})
        self.assertEqual(status, 200)
        anna = body["person"]
        self.assertEqual({key: anna[key] for key in ("name", "notes", "samples")},
                         {"name": "Anna", "notes": "Jeffrey's sister.", "samples": 0})
        status, body = await self.api("POST", PEOPLE, {"name": "Jeffrey"})  # notes may be left out
        self.assertEqual((status, body["person"]["notes"]), (200, ""))
        jeffrey = body["person"]
        self.assertEqual(await self.api("GET", PEOPLE), (200, {"people": [anna, jeffrey], "recording": True}))

        for bad in ({}, {"name": 3}, {"name": "Bo", "notes": None}):
            self.assertEqual(await self.api("POST", PEOPLE, bad),
                             (400, {"error": 'Send the person as {"name": ..., "notes": ...}, both text.'}))
        self.assertEqual(await self.api("POST", PEOPLE, {"name": "  "}),
                         (400, {"error": "Give a name of 1 to 40 characters."}))
        self.assertEqual(await self.api("POST", PEOPLE, {"name": "anna"}),
                         (400, {"error": "There is already someone called anna."}))
        response = await self.client.post(PEOPLE, data="{", headers=AUTH)
        self.assertEqual((response.status, await response.json()), (400, {"error": "Send JSON"}))

        path = f"{PEOPLE}/{anna['id']}"
        status, body = await self.api("PUT", path, {"name": "Annie", "notes": "Visits on Sundays."})
        self.assertEqual((status, body), (200, {"person": {**anna, "name": "Annie", "notes": "Visits on Sundays."}}))
        self.assertEqual(await self.api("PUT", path, {"name": "JEFFREY", "notes": ""}),
                         (400, {"error": "There is already someone called JEFFREY."}))
        self.assertEqual((await self.api("PUT", path, {"name": "Annie", "notes": 5}))[0], 400)
        self.assertEqual(await self.api("DELETE", path), (200, {}))
        self.assertEqual([person["name"] for person in self.people.all()], ["Jeffrey"])

        gone = (404, {"error": "That person is no longer in Memory. Reload the page."})
        self.assertEqual(await self.api("DELETE", path), gone)
        self.assertEqual(await self.api("PUT", path, {"name": "Jeffrey"}), gone)  # not a clash with Jeffrey's name
        self.assertEqual((await self.client.delete(f"{PEOPLE}/anna", headers=AUTH)).status, 404)

    async def test_record_and_replace_a_voice(self):
        anna = await self.add("Anna")
        for samples in (1, 2):
            request = await self.recording(anna)
            self.listener.hear(SAMPLE)
            self.assertEqual(await request, (200, {"samples": samples, "speech": 4.2}))
        self.assertEqual(self.people.voices()[0], ["Anna"])
        request = await self.recording(anna, "?replace=1")  # a new recording's first sample
        self.listener.hear(SAMPLE)
        self.assertEqual(await request, (200, {"samples": 1, "speech": 4.2}))
        self.assertEqual(self.people.get(anna)["samples"], 1)

    async def test_recording_fails_in_words_the_page_shows(self):
        anna = await self.add("Anna")
        request = await self.recording(anna)
        asleep = "StackChan isn't listening. Wake it, wait for its greeting, then press Record."
        self.listener.hear(TimeoutError(asleep))
        self.assertEqual(await request, (504, {"error": asleep}))

        too_short = "StackChan heard 1.2 seconds of speech and needs 3. Read the whole sentence without stopping."
        request = await self.recording(anna, "?replace=1")
        self.listener.hear(ValueError(too_short))
        self.assertEqual(await request, (422, {"error": too_short}))
        self.assertEqual(self.people.get(anna)["samples"], 0)

    async def test_stop_listening(self):
        anna = await self.add("Anna")
        request = await self.recording(anna)
        self.assertEqual(await self.api("DELETE", LISTENING), (200, {}))
        status, body = await request
        self.assertEqual((status, body.get("stopped")), (409, True))
        self.assertTrue(body["error"])
        self.assertEqual(self.people.get(anna)["samples"], 0)
        self.assertEqual(await self.api("DELETE", LISTENING), (200, {}))  # nothing to stop

    async def test_disconnect_cancels_recording_without_a_stop_request(self):
        anna = await self.add("Anna")
        request = await self.recording(anna)
        self.addCleanup(self.listener.stop_listening)
        request.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await request
        await asyncio.wait([self.listener.heard], timeout=2)
        self.assertTrue(self.listener.heard.cancelled())
        self.assertEqual(self.people.get(anna)["samples"], 0)

    async def test_person_deleted_while_listening(self):
        self.assertEqual((await self.api("POST", f"{PEOPLE}/99/voice"))[0], 404)
        self.assertIsNone(self.listener.heard)  # answered without listening
        anna = await self.add("Anna")
        request = await self.recording(anna)
        self.assertEqual(await self.api("DELETE", f"{PEOPLE}/{anna}"), (200, {}))
        self.listener.hear(SAMPLE)
        self.assertEqual((await request)[0], 404)
        self.assertEqual(self.people.all(), [])

    async def test_bridge_that_cannot_record(self):
        realtime = await self.serve(Backend())
        anna = await self.add("Anna")
        status, body = await self.api("GET", PEOPLE, client=realtime)
        self.assertEqual((status, body["recording"], len(body["people"])), (200, False, 1))
        status, body = await self.api("POST", f"{PEOPLE}/{anna}/voice", client=realtime)
        self.assertEqual(status, 409)
        self.assertIn("Local mode", body["error"])
        self.assertNotIn("stopped", body)
        self.assertEqual(await self.api("DELETE", LISTENING, client=realtime), (200, {}))

    async def test_local_preview_names_the_people(self):
        await self.add("Anna", "Jeffrey's sister.")
        _, local = await self.api("GET", "/admin/api/preview?backend=local")
        self.assertEqual(local["system"], f"Test prompt\n\nPeople you know:\n- Anna: Jeffrey's sister.\n\n{HEARD}")
        _, realtime = await self.api("GET", "/admin/api/preview?backend=realtime")
        self.assertEqual(realtime["system"], "Test prompt")


if __name__ == "__main__":
    unittest.main()
