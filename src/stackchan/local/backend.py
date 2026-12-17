"""Local speech pipeline: WebRTC VAD -> Qwen3-ASR -> LangChain agent -> Kokoro or Fish Audio."""

import asyncio
import contextlib
import logging
import re
import time

from aiohttp import ClientError
from langchain_core.exceptions import ModelError
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from openai import APIError

from .. import llm
from ..audio import MIC_RATE
from ..prompts import heard, stamped, with_people
from ..settings import settings
from ..status import announce, row
from ..tools import Toolbox, dismiss_show
from . import agent, charsiu, search, speaker
from .sentences import split
from .speech import model_name
from .vad import Endpointer


STEPS = 24  # agent graph steps per reply: a summary check, a model call and a tool round each, so about eight calls
# The firmware sleeps once it has been idle this many seconds with no session open. A robot away this long has
# (on battery) slept, and its next connection, from a tap or the wake word, starts a new, blank conversation.
SLEEP = 300

LEVEL_PLACEHOLDER = "<battery_level>"
LEVEL_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
               "sixteen seventeen eighteen nineteen twenty").split()  # the firmware only asks at 20% or less
NUMBER_WORDS = "|".join([*LEVEL_WORDS, "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
                         "hundred", "thousand", "point", "minus", "negative"])
PERCENTAGE = re.compile(
    rf"(?<!\w)(-?\d+(?:[.,]\d+)*|(?:{NUMBER_WORDS})(?:[ -]+(?:and[ -]+)?(?:{NUMBER_WORDS}))*)"
    r"\s*(?:per ?cent\b|%)", re.IGNORECASE,
)
SENTENCE_END = re.compile(r"[!?\n]|\.(?!\d)")


def fill_battery_level(level, line):
    opening = SENTENCE_END.split(line, maxsplit=1)[0]
    if line.count(LEVEL_PLACEHOLDER) != 1 or LEVEL_PLACEHOLDER not in opening or PERCENTAGE.search(opening):
        raise ValueError("The reminder must use the battery placeholder once in the opening sentence")
    return line.replace(LEVEL_PLACEHOLDER, f"{LEVEL_WORDS[level]} percent")


def loaded(seconds):
    return None if seconds is None else f"Loaded in {seconds:.1f}s"


class Local:
    def __init__(self, speech, prompts, memory_path, people):
        self.speech, self.prompts, self.memory_path, self.people = speech, prompts, memory_path, people
        self.recorder = speaker.Recorder()
        self.stack = contextlib.AsyncExitStack()
        self.search = self.search_provider = None  # the search callable, and the provider it actually uses
        self.search_setting = None  # the provider self.search was made for
        self.models = llm.ModelCatalog()

    def current_search(self):
        """Rebuild the search tool only when its provider changes."""
        if settings.tools.search_provider != self.search_setting:
            self.search_setting = settings.tools.search_provider
            self.search, self.search_provider = search.make_search(self.search_setting)
        return self.search

    async def start(self):
        self.memory = await self.stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(self.memory_path)))
        # Per robot: how many conversations it has started, and when it was last connected.
        await self.memory.conn.execute(
            "CREATE TABLE IF NOT EXISTS robots (device TEXT PRIMARY KEY, wakes INTEGER NOT NULL, seen REAL NOT NULL)")
        await self.speech.load()

    async def stop(self):
        await self.stack.aclose()

    async def voice_sample(self):
        """(voiceprint, seconds of speech) of a sentence read to a robot, recorded for the Memory page: None if
        stop_listening() ended the recording. TimeoutError and ValueError say what went wrong in words the page shows."""
        pcm = await self.recorder.record()
        if pcm is None:
            return None
        vector, speech = await self.speech.voiceprint(pcm, least=speaker.ENROLL_SPEECH)
        logging.info("Recorded a voice sample: %.1fs of speech in %.1fs of audio", speech, len(pcm) / 2 / MIC_RATE)
        if vector is None:
            raise ValueError(f"StackChan heard {speech:.1f} seconds of speech and needs {speaker.ENROLL_SPEECH:g}. "
                             "Read the whole sentence without stopping.")
        return vector, speech

    def stop_listening(self):
        self.recorder.stop()

    async def preview_voice(self, tts, voice, language="english"):
        """Synthesize a short voice sample for Settings without keeping two TTS models loaded."""
        return await self.speech.preview(tts, voice, language)

    async def battery_speech(self, facts, level):
        """Return the line as the model wrote it, placeholder and all, since it comes back as the line to retire.
        The model never sees a percentage: given the level, or a past line with one, it wrote numbers in place of
        the placeholder in up to a third of replies, some of them wrong."""
        self.prompts.reload()
        instructions = (self.prompts["low-battery"]
                        + f"\nWrite {LEVEL_PLACEHOLDER} exactly once in the opening sentence in place of the whole "
                          f"battery percentage, including the unit. Example: I only have {LEVEL_PLACEHOLDER} battery left.")
        async with agent.chat_model(settings.llm) as chat:
            reply = await chat.ainvoke([SystemMessage(instructions), HumanMessage(facts)])  # no history or tools
        line = reply.text.strip()
        pcm, _ = await self.speech.synthesize(fill_battery_level(level, line), "english", mouth_cues=False)
        return line, pcm

    async def describe(self):
        """The rows Home shows about this backend."""
        if settings.tools.search_web:
            self.current_search()
            fallback = self.search_provider != self.search_setting  # Tavily chosen without its key
            search_row = row("Web search", search.LABELS[self.search_provider],
                             "TAVILY_API_KEY is not set in .env" if fallback else None, problem=fallback)
        else:
            search_row = row("Web search", "Disabled")
        ready = self.speech.ready
        lip_sync = [row("Lip-sync", model_name(charsiu.MODEL), loaded(ready["lipsync"]))] if "lipsync" in ready else []
        return [await self.model_row(),
                row("Speech recognition", model_name(settings.speech.asr), loaded(ready.get("asr"))),
                row("Speech synthesis", model_name(settings.speech.tts), loaded(ready.get("tts"))),
                *lip_sync,
                row("Voice recognition", model_name(speaker.MODEL), loaded(ready.get("voice"))),
                search_row]

    async def model_row(self):
        """Check the current selection against the same list the model picker offers."""
        config = settings.llm
        try:
            listed = await self.models.list(config.provider, config.base_url)
        except llm.ModelError as exc:
            return row("Language model", config.model, str(exc), problem=True)
        source = config.base_url if config.provider == "local" else llm.CLOUD[config.provider].label
        if config.model not in listed:
            return row("Language model", config.model, f"{source} doesn't list it", problem=True)
        return row("Language model", config.model, source)

    async def session(self, device):
        config = settings.llm
        logging.info("Device %s connected to local speech with %s", device.id, config.model)
        thread = await self.wake(device.id)
        try:
            async with agent.chat_model(config) as chat:
                await Conversation(self, device, thread, chat).run()
        finally:
            await self.leave(device.id)

    async def wake(self, device_id):
        """Return the robot's conversation thread: a new, blank one if it has been away long enough to sleep."""
        async with self.memory.lock:
            async with self.memory.conn.execute("SELECT wakes, seen FROM robots WHERE device = ?",
                                                (device_id,)) as rows:
                wakes, seen = await rows.fetchone() or (0, 0.0)
            if time.time() - seen >= SLEEP:
                wakes += 1
                logging.info("Starting conversation %d with device %s", wakes, device_id)
            await self.memory.conn.execute("INSERT OR REPLACE INTO robots VALUES (?, ?, ?)",
                                           (device_id, wakes, time.time()))
            await self.memory.conn.commit()
        return f"{device_id}#{wakes}"

    async def leave(self, device_id):
        """The firmware's sleep countdown starts when the session ends."""
        async with self.memory.lock:
            await self.memory.conn.execute("UPDATE robots SET seen = ? WHERE device = ?", (time.time(), device_id))
            await self.memory.conn.commit()


class Conversation:
    def __init__(self, backend, device, thread, chat):
        self.backend, self.device, self.chat = backend, device, chat
        backend.prompts.reload()  # prompts edited since the last conversation apply from this one
        enabled = settings.tools
        lookup = backend.current_search() if enabled.search_web else None
        self.toolbox = Toolbox(device, lookup, enabled=enabled)
        self.photo = agent.Photo(self.toolbox)
        self.system = with_people(backend.prompts["personality"], backend.people.all())
        self.summary = agent.summarizer(self.chat, backend.prompts["memory-summary"])
        # A conversation lasts until the robot sleeps, so it survives reconnects and bridge restarts. One message's
        # tool calls run together, though movements and the photo take turns, in order, in the Toolbox.
        self.config = {"configurable": {"thread_id": thread}, "recursion_limit": STEPS}
        self.vad = Endpointer()
        self.reply = None
        device.turn_busy = lambda: self.reply is not None or bool(self.vad.speech)

    def agent(self):
        return agent.build(self.chat, self.toolbox, self.photo, self.system, self.backend.memory, self.summary)

    async def run(self):
        discovery = asyncio.create_task(self.device.discover())
        try:
            async for kind, data in self.device.events():
                if kind == "listen":
                    self.vad.reset(manual=data == "manual")
                elif kind == "abort":
                    await self.cancel()
                elif kind == "wake":  # the wake word is the user's first line, so StackChan greets back
                    self.reply = asyncio.create_task(self.answer(data, time.perf_counter(), self.reply))
                elif not self.device.speaking:  # the mic is ignored while StackChan talks
                    if kind == "audio" and self.backend.recorder.hear(self.device.id, data):
                        self.vad.reset(self.vad.manual)  # a voice sample for the Memory page is no turn
                        self.device.note_activity()
                        continue
                    utterance = self.vad.feed(data) if kind == "audio" else self.vad.flush()
                    if utterance or self.vad.speech:
                        self.device.note_activity()
                    if utterance:  # answered in order, even if the previous turn is still being transcribed
                        self.reply = asyncio.create_task(self.answer(utterance, time.perf_counter(), self.reply))
        finally:
            discovery.cancel()
            await asyncio.gather(discovery, return_exceptions=True)
            await self.cancel()

    async def cancel(self):
        reply = self.reply
        if reply:
            reply.cancel()
            await asyncio.gather(reply, return_exceptions=True)
            self.reply = None
        try:
            await dismiss_show(self.toolbox)
            await self.device.stop()
        finally:
            if reply:
                await agent.close_interrupted_calls(self.agent(), self.config)

    async def answer(self, utterance, heard_at, previous=None):
        """Reply to an utterance's PCM, or to the words of the English wake word, which the robot recognized."""
        try:
            if previous:
                await asyncio.gather(previous, return_exceptions=True)
            name, sure = None, False
            if isinstance(utterance, str):
                text, language = utterance, "english"
            else:
                text, language = await self.backend.speech.transcribe(utterance)
                if not text:
                    logging.info("Heard no words in %.1fs of audio", len(utterance) / 2 / MIC_RATE)
                    return
                # The audio length shows how long the turn stayed open, which "First audio" doesn't count.
                logging.info("Heard (%s, %.1fs of audio, ASR %.2fs): %s", language or "?", len(utterance) / 2 / MIC_RATE,
                             time.perf_counter() - heard_at, text)
                name, sure = await self.recognize(utterance)
            self.toolbox.begin_turn()
            voiced = asyncio.Queue()
            thinking = asyncio.create_task(self.think(text, language, voiced, name, sure))
            try:
                spoken = []
                while (item := await voiced.get()) is not None:
                    sentence, pcm, cues = item
                    if not spoken:
                        logging.info("First audio %.2fs after speech ended", time.perf_counter() - heard_at)
                    spoken.append(sentence)
                    await self.toolbox.speaking()
                    if settings.speech.show_speech_bubble:
                        await self.device.send("tts", state="sentence_start", text=sentence)
                    await self.device.play(pcm, cues=cues)
                await thinking
            finally:  # wait for LangGraph to save what finished, so an abort can close the rest
                thinking.cancel()
                await asyncio.gather(thinking, return_exceptions=True)
            await self.device.play(b"", flush=True)
            if spoken:
                logging.info("Replied: %s", " ".join(spoken))
            await self.device.stop()
        except (ModelError, APIError, ClientError, ConnectionError, TimeoutError) as exc:
            logging.warning("Language model request failed: %s", str(exc) or type(exc).__name__)
            await self.device.stop()
        except Exception:  # keep the session alive for the next turn
            logging.exception("Local reply failed")
            await self.device.stop()
        finally:
            if self.reply is asyncio.current_task():
                self.reply = None

    async def recognize(self, pcm):
        """Who said it, as (name, sure). With no voices in Memory there is nobody to match, so no voiceprint."""
        names, voices = self.backend.people.voices()
        if not names:
            return None, False
        vector, _ = await self.backend.speech.voiceprint(pcm)
        return (None, False) if vector is None else speaker.identify(vector, names, voices)

    async def think(self, text, language, voiced, name, sure):
        """Run the agent for one turn, voicing each finished model message or, in its place, its speak() text.
        Once a message calls stay_quiet, nothing more is voiced this turn."""
        speech, lines = self.backend.speech, asyncio.Queue()

        async def voice():  # in its own task: LangGraph only starts a tool step once the stream is read again
            while (sentence := await lines.get()) is not None:
                pcm, cues = await speech.synthesize(sentence, language, mouth_cues=self.device.visemes)
                await voiced.put((sentence, pcm, cues))

        async def say(words):
            if not self.device.speaking:  # show what was heard and start the reply, even with no words yet
                await self.device.send("stt", text=text)
                await self.device.start_speaking()
            for sentence in split(words):
                lines.put_nowait(sentence)

        voicer = asyncio.create_task(voice())
        try:
            quiet = False
            calls = {}  # the model's tool calls by id, to log each with the result that comes back
            said = HumanMessage(stamped(heard(text, name, sure), self.device.local_now()))
            # Subscribing to "messages" keeps the model requests streamed. Only whole messages from "updates" are
            # read, so no speech can start before a stay_quiet call arrives.
            async for mode, update in self.agent().astream({"messages": [said]}, self.config,
                                                            stream_mode=["messages", "updates"]):
                if mode != "updates":
                    continue
                if "model" in update:
                    reply = update["model"]["messages"][-1]
                    # A malformed call still shows what the model meant: silence, or speak() in place of its text.
                    names = {call.get("name") for call in [*reply.tool_calls, *reply.invalid_tool_calls]}
                    calls.update((call["id"], call) for call in [*reply.tool_calls, *reply.invalid_tool_calls])
                    quiet = quiet or "stay_quiet" in names  # it silences the turn's tool follow-ups too
                    # A message with only tool calls starts the reply as well, showing what was heard while they run.
                    if not quiet and "speak" not in names and (reply.text or reply.tool_calls):
                        await say(reply.text)
                for result in update.get("tools", {}).get("messages", []):
                    item = agent.tool_row(calls.get(result.tool_call_id), result)
                    if item["problem"] or result.name != "speak":  # its words are logged as the reply, as "Heard" is
                        announce(item)
                    if not quiet and result.name == "speak" and result.status != "error":
                        await say(result.text)
            lines.put_nowait(None)
            await voicer
        finally:
            voicer.cancel()
            voiced.put_nowait(None)
