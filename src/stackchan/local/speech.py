"""On-device speech with mlx-audio: Qwen3-ASR transcribes, Kokoro or Fish Audio speaks, ECAPA-TDNN tells voices apart."""

import asyncio
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .. import visemes
from ..audio import MIC_RATE, RATE
from ..settings import settings
from . import speaker
from .sentences import HAN


FISH_GAIN = 2.0  # soft-clip boost via tanh(), matching fish-studio's playback level
FISH_PARAMS = {"temperature": 0.7, "top_p": 0.7, "top_k": 30, "max_tokens": 2048, "speed": 1.0}


def model_name(repo):
    """The Hugging Face repo's name without its owner."""
    return repo.rsplit("/", 1)[-1]


def local_model(repo, root):
    """Return models/<name>, downloading the Hugging Face repo there on first use."""
    path = root / model_name(repo)
    if not (path / "config.json").exists() or not any(path.glob("*.safetensors")):
        from huggingface_hub import snapshot_download
        logging.info("Downloading %s to %s", repo, path)
        snapshot_download(repo, local_dir=path, ignore_patterns=["samples/*", "*.pt", "*.wav", "*.md"])
    return path


def kokoro_voice(text, language):
    """Pick the voice, and with it Kokoro's G2P, from the reply text, else the language the user spoke, else English."""
    voices = settings.speech.voices.model_dump()
    return voices["mandarin"] if HAN.search(text) else voices.get(language, voices["english"])


def resample(audio, orig_rate, target_rate):
    """Resample 1-D float32 audio between sample rates with a polyphase FIR filter."""
    if orig_rate == target_rate or not len(audio):
        return audio
    from scipy.signal import resample_poly
    factor = math.gcd(orig_rate, target_rate)
    return resample_poly(audio, target_rate // factor, orig_rate // factor).astype(np.float32, copy=False)


def loudness(audio):
    """Mouth cues from volume alone, for audio whose phoneme timing does not add up: open wherever it is loud."""
    slots = [audio[start:start + visemes.SLOT] for start in range(0, len(audio), visemes.SLOT)]
    return [(visemes.SCHWA if np.sqrt(np.mean(slot ** 2)) > 0.02 else visemes.REST, len(slot)) for slot in slots]


class Speech:
    def __init__(self, root, voices=None):
        self.root = Path(root)
        self.voices = Path(voices) if voices is not None else self.root / "voices"
        # MLX streams belong to the thread that made them, so every model call runs on one thread.
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="mlx")
        self.ready = {}  # "asr", "tts" and "voice": seconds each took to load and warm up
        self._cloning = False  # set at load(): Fish Audio S2 Pro clones reference clips; Kokoro uses built-in voices
        self._ref_cache = {}  # voice -> ((wav_mtime_ns, txt_mtime_ns), (prompt_texts, prompt_tokens))

    async def run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.pool, fn, *args)

    async def load(self):
        await self.run(self._load)

    async def transcribe(self, pcm):
        """16 kHz int16 PCM -> (text, lowercase language name)."""
        return await self.run(self._transcribe, pcm)

    async def synthesize(self, text, language, *, mouth_cues=True):
        """Return 24 kHz PCM and, when requested, mouth cues as (pose, samples) runs."""
        return await self.run(self._synthesize, text, language, mouth_cues)

    async def voiceprint(self, pcm, least=speaker.MIN_SPEECH):
        """16 kHz int16 PCM -> (a unit-length voiceprint of its speech, or None under least seconds; seconds of speech)."""
        return await self.run(self._voiceprint, pcm, least)

    def _load(self):
        import jieba
        from mlx_audio.codec.models.ecapa_tdnn.speaker import EcapaSpeakerEmbeddingExtractor
        from mlx_audio.stt import load as load_asr
        from mlx_audio.tts import load as load_tts

        # Kokoro's espeak fallback logs a note per unknown word and resets its level, so detach it instead.
        logging.getLogger("phonemizer").propagate = False
        jieba.setLogLevel(logging.WARNING)  # Kokoro's Mandarin G2P prints its dictionary loading twice otherwise
        asr, tts = local_model(settings.speech.asr, self.root), local_model(settings.speech.tts, self.root)
        voice = local_model(speaker.MODEL, self.root)
        # Each model is warmed up as it loads, compiling kernels and Kokoro's English and Mandarin G2P, so the first
        # turn is fast.
        started = time.perf_counter()
        self.asr = load_asr(str(asr))
        self._transcribe(bytes(MIC_RATE))
        self.ready["asr"] = time.perf_counter() - started
        started = time.perf_counter()
        self.tts = load_tts(str(tts))
        self._cloning = hasattr(self.tts, "_prepare_reference_prompt")
        if self._cloning:
            self._synthesize("Hi.", "english", mouth_cues=False)
        else:
            self._synthesize("Hello.", "english")
            self._synthesize("你好。", "chinese")
        self.ready["tts"] = time.perf_counter() - started
        started = time.perf_counter()
        self.voice = EcapaSpeakerEmbeddingExtractor.from_pretrained(voice)
        np.asarray(self.voice.encode(np.zeros(MIC_RATE, np.float32)))
        self.ready["voice"] = time.perf_counter() - started

    def _transcribe(self, pcm):
        audio = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
        result = self.asr.generate(audio)
        # Qwen3-ASR reports one language per audio chunk, None where it heard no speech.
        languages = result.language if isinstance(result.language, list) else [result.language]
        return result.text.strip(), next((lang for lang in languages if lang), "").lower()

    def _voiceprint(self, pcm, least):
        audio = speaker.speech_only(pcm)
        seconds = len(audio) / MIC_RATE
        if seconds < least:
            return None, seconds
        return np.asarray(self.voice.encode(audio), np.float32), seconds

    def _reference_prompt(self, voice):
        """Encode and cache (prompt_texts, prompt_tokens) for a models/voices/<name>.{wav,txt} pair."""
        wav, txt = self.voices / f"{voice}.wav", self.voices / f"{voice}.txt"
        if not wav.exists() or not txt.exists():
            logging.warning("Fish voice %r not found in %s; using default voice", voice, self.voices)
            return None
        stamp = (wav.stat().st_mtime_ns, txt.stat().st_mtime_ns)
        if (cached := self._ref_cache.get(voice)) and cached[0] == stamp:
            return cached[1]
        import mlx.core as mx
        from mlx_audio.audio_io import read as read_audio

        target_sr = getattr(self.tts, "sample_rate", None) or 44100
        audio, sr = read_audio(wav, dtype="float32", nchannels=1)
        ref_audio = mx.array(resample(audio.ravel(), sr, target_sr))
        prompt = self.tts._prepare_reference_prompt(ref_audio, txt.read_text(encoding="utf-8").strip())
        if prompt[1]:
            mx.eval(*prompt[1])
        self._ref_cache[voice] = (stamp, prompt)
        return prompt

    def _synthesize(self, text, language, mouth_cues=True):
        if self._cloning:
            return self._synthesize_fish(text, mouth_cues)
        return self._synthesize_kokoro(text, language, mouth_cues)

    def _synthesize_kokoro(self, text, language, mouth_cues=True):
        import mlx.core as mx

        voice = kokoro_voice(text, language)
        audio, cues = [], []
        try:
            # tts.generate() runs this same pipeline but drops the durations lip-sync needs.
            for part in self.tts._get_pipeline(voice[0])(text, voice=voice):
                sound = np.clip(np.asarray(part.audio[0], np.float32), -1, 1)
                audio.append(sound)
                if mouth_cues:
                    timed = visemes.runs(getattr(part, "phonemes", None), getattr(part, "pred_dur", None),
                                          self.tts.vocab, len(sound))
                    if timed is None:
                        logging.warning("Kokoro timing unavailable for %r; moving the mouth by volume", text)
                        timed = loudness(sound)
                    cues.extend(timed)
                mx.clear_cache()
        except Exception:  # one unpronounceable sentence must not end the reply
            logging.exception("Kokoro could not voice %r", text)
            return b"", []
        if not audio:
            return b"", []
        return (np.concatenate(audio) * 32767).astype("<i2").tobytes(), cues

    def _synthesize_fish(self, text, mouth_cues=True):
        import mlx.core as mx

        kwargs = {"text": text, **FISH_PARAMS}
        orig = self.tts._prepare_reference_prompt
        audio, cues = [], []
        try:
            voice = settings.speech.fish_voice
            cached = self._reference_prompt(voice) if voice else None
            if cached is not None:
                # Inject the cached reference prompt so generate() skips codec.encode.
                self.tts._prepare_reference_prompt = lambda *a, **k: cached
                kwargs["ref_audio"] = mx.zeros((1,), dtype=mx.float32)
                kwargs["ref_text"] = cached[0][0] if cached[0] else ""
            for part in self.tts.generate(**kwargs):
                raw = np.asarray(part.audio, dtype=np.float32).ravel()
                if not len(raw):
                    continue
                sr = getattr(part, "sample_rate", None) or getattr(self.tts, "sample_rate", None) or RATE
                sound = np.tanh(resample(raw, sr, RATE) * FISH_GAIN)
                audio.append(sound)
                if mouth_cues:
                    cues.extend(loudness(sound))
                mx.clear_cache()
        except Exception:  # one unpronounceable sentence must not end the reply
            logging.exception("Fish Audio could not voice %r", text)
            return b"", []
        finally:
            self.tts._prepare_reference_prompt = orig
        if not audio:
            return b"", []
        return (np.concatenate(audio) * 32767).astype("<i2").tobytes(), cues
