"""The Memory tab's API: the people StackChan knows, and their voices, recorded through a robot's mic."""

from aiohttp import web

from .http import json_body, problem


BASE = "/admin/api/memory"
PERSON = BASE + r"/people/{id:\d+}"
GONE = "That person is no longer in Memory. Reload the page."


class Memory:
    def __init__(self, people):
        self.people = people

    def register(self, app, authorize, backend):
        self.backend = backend
        self.records = hasattr(backend, "voice_sample")  # Local records voices; Realtime has no voiceprints
        app.router.add_get(BASE + "/people", authorize(self.list_people))
        app.router.add_post(BASE + "/people", authorize(self.save))
        app.router.add_put(PERSON, authorize(self.save))
        app.router.add_delete(PERSON, authorize(self.delete))
        app.router.add_post(PERSON + "/voice", authorize(self.record_voice))
        app.router.add_delete(BASE + "/listening", authorize(self.stop_listening))

    async def list_people(self, request):
        return web.json_response({"people": self.people.all(), "recording": self.records})

    async def save(self, request):
        """Add someone, or edit the person the path names, from the page's {"name", "notes"}."""
        body = await json_body(request)
        name, notes = body.get("name"), body.get("notes", "")
        if not isinstance(name, str) or not isinstance(notes, str):
            return problem(400, 'Send the person as {"name": ..., "notes": ...}, both text.')
        try:
            if "id" in request.match_info:
                person = self.people.update(int(request.match_info["id"]), name, notes)
            else:
                person = self.people.add(name, notes)
        except ValueError as exc:
            return problem(400, str(exc))
        return web.json_response({"person": person}) if person else problem(404, GONE)

    async def delete(self, request):
        if not self.people.delete(int(request.match_info["id"])):
            return problem(404, GONE)
        return web.json_response({})

    async def record_voice(self, request):
        """Record the sentence the page shows, read aloud to a robot, as a sample of this person's voice. ?replace=1
        starts their voice over from it, so a new recording drops the old voice only once it has a sample."""
        person_id = int(request.match_info["id"])
        if not self.records:
            return problem(409, "Voices are recorded in Local mode, and this bridge runs Realtime. "
                                "Restart it without --realtime to record one.")
        if self.people.get(person_id) is None:
            return problem(404, GONE)
        try:
            sample = await self.backend.voice_sample()
        except TimeoutError as exc:  # no robot listening, or nobody spoke
            return problem(504, str(exc))
        except ValueError as exc:  # too little speech
            return problem(422, str(exc))
        if sample is None:  # the page stopped recording, or a newer recording took over
            return problem(409, "Stopped recording.", stopped=True)
        vector, speech = sample
        samples = self.people.add_voice(person_id, vector, replace=request.query.get("replace") == "1")
        if samples is None:  # deleted while StackChan listened
            return problem(404, GONE)
        return web.json_response({"samples": samples, "speech": round(speech, 1)})

    async def stop_listening(self, request):
        if self.records:
            self.backend.stop_listening()
        return web.json_response({})
