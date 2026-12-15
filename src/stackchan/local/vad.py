"""Cut 16 kHz microphone PCM into utterances with WebRTC voice activity detection."""

from collections import deque

import webrtcvad

from ..audio import MIC_RATE

FRAME_MS = 30  # WebRTC VAD takes 10, 20 or 30 ms frames
FRAME_BYTES = MIC_RATE * FRAME_MS // 1000 * 2


class Endpointer:
    def __init__(self, aggressiveness=2, start_ms=180, end_ms=950, preroll_ms=300, max_s=60):
        self.vad = webrtcvad.Vad(aggressiveness)  # 0-3; 3 filters out the most non-speech
        self.start_frames = start_ms // FRAME_MS
        self.end_frames = end_ms // FRAME_MS
        self.max_bytes = max_s * MIC_RATE * 2
        self.preroll = deque(maxlen=preroll_ms // FRAME_MS)
        self.reset()

    def reset(self, manual=False):
        """Start a new turn. Manual (push-to-talk) turns end only on flush()."""
        self.manual = manual
        self.pending = bytearray()
        self.speech = bytearray()
        self.preroll.clear()
        self.voiced = self.silent = 0

    def feed(self, pcm):
        """Add microphone PCM. Returns a finished utterance, or None while the turn continues."""
        self.pending.extend(pcm)
        while len(self.pending) >= FRAME_BYTES:
            frame = bytes(self.pending[:FRAME_BYTES])
            del self.pending[:FRAME_BYTES]
            if self.manual:
                self.speech.extend(frame)
            elif not self.speech:
                self.preroll.append(frame)
                self.voiced = self.voiced + 1 if self.vad.is_speech(frame, MIC_RATE) else 0
                if self.voiced >= self.start_frames:
                    self.speech.extend(b"".join(self.preroll))
            else:
                self.speech.extend(frame)
                self.silent = 0 if self.vad.is_speech(frame, MIC_RATE) else self.silent + 1
                if self.silent >= self.end_frames:
                    return self.flush()
            if len(self.speech) >= self.max_bytes:
                return self.flush()
        return None

    def flush(self):
        """End the turn now, returning any speech heard so far."""
        speech = bytes(self.speech)
        self.reset(self.manual)
        return speech or None
