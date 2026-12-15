"""Who is speaking: ECAPA-TDNN voiceprints of an utterance, compared with the voices of the people in Memory."""

import asyncio
import logging

import numpy as np
import webrtcvad

from ..audio import MIC_RATE
from .vad import FRAME_BYTES, Endpointer


MODEL = "aufklarer/SpeechBrain-ECAPA-VoxCeleb-20M-MLX"  # unit-length 192-value voiceprints
# The user's tiers of cosine similarity: from CERTAIN a voice is named, from LIKELY it only sounds like someone.
CERTAIN = 0.70
LIKELY = 0.40
MIN_SPEECH = 0.8  # seconds of voiced speech a turn needs to be recognized
ENROLL_SPEECH = 3.0  # ... and a voice sample needs
# All four await measurement with real voices on the robot's mic; so far only synthetic voices have tested them.

# A recording, as in Eva's record_void.py: it waits this long for speech to start, ends after this much quiet once
# speech has started, and lasts at most this long.
WAIT = 10
PAUSE_MS = 1500
LONGEST = 15


def speech_only(pcm):
    """16 kHz int16 PCM -> float32 audio of only the 30 ms frames WebRTC VAD hears speech in, so pauses and room noise
    do not color the voiceprint."""
    vad = webrtcvad.Vad(2)  # as aggressive as the endpointer
    frames = (pcm[start:start + FRAME_BYTES] for start in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES))
    voiced = b"".join(frame for frame in frames if vad.is_speech(frame, MIC_RATE))
    return np.frombuffer(voiced, "<i2").astype(np.float32) / 32768


def identify(vector, names, voices):
    """The closest voice as (name, sure): sure from CERTAIN, a likely guess from LIKELY, else (None, False)."""
    scores = voices @ vector
    best = int(np.argmax(scores))
    name = names[best] if scores[best] >= LIKELY else None
    sure = bool(scores[best] >= CERTAIN)
    # Every score goes in the log, for tuning the tiers.
    logging.info("Voice %s: %s", ", ".join(f"{who} {score:.2f}" for who, score in zip(names, scores)),
                 f"{name}, sure" if sure else f"{name}, likely" if name else "unknown")
    return name, sure


class Recorder:
    """Records a voice sample from a robot's mic when the Memory page asks, with an endpointer of its own: the
    conversation's ends a turn after under a second of quiet, so it can cut a read sentence at a breath."""

    def __init__(self):
        self.done = None  # the running recording's future, resolved with its PCM

    async def record(self):
        """The recorded PCM, or None if stop() or a newer record() ended it. TimeoutError, in words the page shows, if
        no robot was listening or nobody spoke within WAIT seconds."""
        self.stop()
        self.done = done = asyncio.get_running_loop().create_future()
        self.vad, self.robot = Endpointer(end_ms=PAUSE_MS, max_s=LONGEST), None
        logging.info("Recording a voice sample")
        try:
            async with asyncio.timeout(WAIT) as self.limit:
                return await done
        except TimeoutError:
            reason = ("StackChan heard no speech. Read the sentence aloud, close to it." if self.robot else
                      "StackChan isn't listening. Wake it, wait for its greeting, then press Record.")
            logging.info("No voice sample: %s", reason)
            raise TimeoutError(reason) from None
        finally:
            if self.done is done:
                self.done = None

    def hear(self, robot, pcm):
        """Give the recording a robot's mic audio; False if none is running for that robot, so the audio is a turn's.
        The first robot heard is the one recorded."""
        if self.done is None or self.done.done() or self.robot not in (None, robot):
            return False
        self.robot, started = robot, bool(self.vad.speech)
        sample = self.vad.feed(pcm)
        if sample:
            self.done.set_result(sample)
        elif self.vad.speech and not started:  # someone began reading: give them until the end of the sentence
            self.limit.reschedule(asyncio.get_running_loop().time() + LONGEST + 1)
        return True

    def stop(self):
        """End a running record(), which returns None."""
        if self.done is not None and not self.done.done():
            self.done.set_result(None)
