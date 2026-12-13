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
        """backend records voices if it has voice_sample(), as Local does."""
        self.backend = backend
        app.router.add_get(BASE + "/people", authorize(self.list_people))
        app.router.add_post(BASE + "/people", authorize(self.add))
        app.router.add_put(PERSON, authorize(self.edit))
        app.router.add_delete(PERSON, authorize(self.delete))
        app.router.add_post(PERSON + "/voice", authorize(self.record_voice))
        app.router.add_delete(PERSON + "/voice", authorize(self.forget_voice))
        app.router.add_delete(BASE + "/listening", authorize(self.stop_listening))

    async def list_people(self, request):
        return web.json_response({"people": self.people.all(), "recording": hasattr(self.backend, "voice_sample")})

    async def add(self, request):
        return await self.save(request)

    async def edit(self, request):
        return await self.save(request, int(request.match_info["id"]))

    async def save(self, request, person_id=None):
        """Add someone, or edit the person with person_id, from the page's {"name", "notes"}."""
        body = await json_body(request)
        name, notes = body.get("name"), body.get("notes", "")
        if not isinstance(name, str) or not isinstance(notes, str):
            return problem(400, 'Send the person as {"name": ..., "notes": ...}, both text.')
        # Before the name is checked, so editing someone already deleted doesn't report a clash with another name.
        if person_id is not None and self.people.get(person_id) is None:
            return problem(404, GONE)
        try:
            person = self.people.add(name, notes) if person_id is None else self.people.update(person_id, name, notes)
        except ValueError as exc:
            return problem(400, str(exc))
        return web.json_response({"person": person})

    async def delete(self, request):
        if not self.people.delete(int(request.match_info["id"])):
            return problem(404, GONE)
        return web.json_response({})

    async def record_voice(self, request):
        """Add the next utterance a robot hears to this person's voice; the page shows a sentence to read aloud."""
        person_id = int(request.match_info["id"])
        if not hasattr(self.backend, "voice_sample"):
            return problem(409, "Voices are recorded in Local mode, and this bridge runs Realtime. "
                                "Restart it without --realtime to record one.")
        if self.people.get(person_id) is None:
            return problem(404, GONE)
        try:
            vector = await self.backend.voice_sample()
        except TimeoutError:
            return problem(504, "StackChan heard nothing. Wake it, then read the sentence aloud.")
        except ValueError as exc:  # too little speech in the clip, in a sentence the page shows
            return problem(422, str(exc))
        if vector is None:  # the page stopped listening, or a newer recording took over
            return problem(409, "Stopped listening before anyone spoke.", stopped=True)
        samples = self.people.add_voice(person_id, vector)
        if samples is None:  # deleted while StackChan listened
            return problem(404, GONE)
        return web.json_response({"samples": samples})

    async def forget_voice(self, request):
        if not self.people.clear_voice(int(request.match_info["id"])):
            return problem(404, GONE)
        return web.json_response({})

    async def stop_listening(self, request):
        if hasattr(self.backend, "stop_listening"):
            self.backend.stop_listening()
        return web.json_response({})
