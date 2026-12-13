"""Who is speaking: ECAPA-TDNN voiceprints of an utterance, compared with the voices of the people in Memory."""

import asyncio
import logging

import numpy as np
import webrtcvad

from .vad import FRAME_BYTES, RATE


MODEL = "aufklarer/SpeechBrain-ECAPA-VoxCeleb-20M-MLX"  # unit-length 192-value voiceprints
# The user's tiers of cosine similarity: from CERTAIN a voice is named, from LIKELY it only sounds like someone.
CERTAIN = 0.70
LIKELY = 0.40
MIN_SPEECH = 0.8  # seconds of voiced speech a turn needs to be recognized
ENROLL_SPEECH = 3.0  # ... and a voice sample needs
# All four await measurement with real voices on the robot's mic; so far only synthetic voices have tested them.


def speech_only(pcm):
    """16 kHz int16 PCM -> float32 audio of only the 30 ms frames WebRTC VAD hears speech in, so pauses and room noise
    do not color the voiceprint."""
    vad = webrtcvad.Vad(2)  # as aggressive as the endpointer
    frames = (pcm[start:start + FRAME_BYTES] for start in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES))
    voiced = b"".join(frame for frame in frames if vad.is_speech(frame, RATE))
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


class Sampler:
    """Lets the Memory page take the next utterance a robot hears as a voice sample, in place of a turn."""

    def __init__(self):
        self.waiter = None

    async def next(self, seconds):
        """The next utterance's PCM, or None if stop() or a newer next() ended the wait. TimeoutError if none came."""
        self.stop()  # a request the page left behind gives way to this one
        self.waiter = waiter = asyncio.get_running_loop().create_future()
        try:
            return await asyncio.wait_for(waiter, seconds)
        finally:
            if self.waiter is waiter:
                self.waiter = None

    def take(self, pcm):
        """Hand an utterance to a waiting next(); False if nothing waits for one."""
        if self.waiter is None or self.waiter.done():
            return False
        self.waiter.set_result(pcm)
        self.waiter = None
        return True

    def stop(self):
        """End a waiting next(), which returns None."""
        if self.waiter is not None and not self.waiter.done():
            self.waiter.set_result(None)
        self.waiter = None
