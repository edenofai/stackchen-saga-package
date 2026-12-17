"""On-device speech with mlx-audio: Qwen3-ASR transcribes, Kokoro or Fish Audio speaks, ECAPA-TDNN tells voices apart."""

import asyncio
import gc
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import numpy as np

from .. import visemes
from ..audio import MIC_RATE, RATE
from ..settings import FISH_MODEL, settings
from . import speaker
from .charsiu import Charsiu
from .sentences import HAN


FISH_GAIN = 2.0
FISH_FILES = ("config.json", "model.safetensors", "codec.safetensors", "tokenizer.json", "tokenizer_config.json")
PREVIEW_TEXT = {
    "english": "Hi, I am Adam, how are you today?",
    "mandarin": "你好，我是亚当，你今天怎么样？",
    "spanish": "Hola, soy Adam, ¿cómo estás hoy?",
    "french": "Bonjour, je suis Adam, comment vas-tu aujourd'hui ?",
    "italian": "Ciao, sono Adam, come stai oggi?",
    "portuguese": "Olá, eu sou o Adam, como você está hoje?",
}


def model_name(repo):
    """The Hugging Face repo's name without its owner."""
    return repo.rsplit("/", 1)[-1]


def local_model(repo, root):
    """Return models/<name>, downloading the Hugging Face repo there on first use."""
    path = root / model_name(repo)
    if repo == FISH_MODEL:
        # An interrupted download can leave just the codec or just the language model.
        ready = all((path / name).is_file() for name in FISH_FILES)
    else:
        ready = (path / "config.json").is_file() and any(path.glob("*.safetensors"))
    if not ready:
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
    return resample_poly(audio, target_rate, orig_rate)


def loudness(audio):
    """Open the mouth on loud slots when the model provides no usable phoneme timing."""
    slots = (audio[start:start + visemes.SLOT] for start in range(0, len(audio), visemes.SLOT))
    return [(visemes.SCHWA if np.sqrt(np.mean(slot ** 2)) > 0.02 else visemes.REST, len(slot)) for slot in slots]


class VoiceReferenceError(ValueError):
    """The selected Fish Audio reference could not be encoded."""


class Speech:
    def __init__(self, root, voices=None):
        self.root = Path(root)
        self.voices = Path(voices) if voices is not None else self.root / "voices"
        # MLX streams belong to the thread that made them, so every model call runs on one thread.
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="mlx")
        self.ready = {}  # "asr", "tts", "voice" and, with Fish, "lipsync": seconds each took to load and warm up
        self.tts = None
        self.tts_model = None  # repo currently loaded in self.tts; at most one TTS model stays loaded
        self._reference = None  # (cache key, encoded prompt) for the last voice
        self._aligner = None  # loaded once at Fish startup, independent of TTS preview swaps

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

    async def preview(self, tts, voice, language="english"):
        """Return 24 kHz PCM for a short voice sample, swapping TTS models cleanly if needed."""
        return await self.run(self._preview, tts, voice, language)

    async def voiceprint(self, pcm, least=speaker.MIN_SPEECH):
        """16 kHz int16 PCM -> (a unit-length voiceprint of its speech, or None under least seconds; seconds of speech)."""
        return await self.run(self._voiceprint, pcm, least)

    def _unload_tts(self):
        """Release the loaded TTS model and MLX buffers so only one TTS model stays in memory."""
        if hasattr(self.tts, "_pipelines"):
            self.tts._pipelines.clear()
        self.tts = None
        self.tts_model = None
        self._reference = None
        gc.collect()
        import mlx.core as mx
        mx.clear_cache()

    def _load_tts(self, repo, *, warmup=False):
        from mlx_audio.tts import load as load_tts

        path = local_model(repo, self.root)
        started = time.perf_counter()
        if self.tts is not None:
            logging.info("Switching speech synthesis model to %s", model_name(repo))
            self._unload_tts()
        self.tts = load_tts(str(path))
        self.tts_model = repo
        if warmup:
            if self._is_fish:
                aligning = time.perf_counter()
                try:
                    self._aligner = Charsiu(self.root)
                    self.ready["lipsync"] = time.perf_counter() - aligning
                except Exception as exc:
                    logging.warning("Could not load Charsiu (%s). Moving the mouth by volume.", exc)
                self._voice("Hi.", "english")
            else:
                self._voice("Hello.", "english", mouth_cues=False)
                self._voice("你好。", "mandarin", mouth_cues=False)
            # Charsiu's load time has a row of its own.
            self.ready["tts"] = time.perf_counter() - started - self.ready.get("lipsync", 0)

    def _load(self):
        import jieba
        from mlx_audio.codec.models.ecapa_tdnn.speaker import EcapaSpeakerEmbeddingExtractor
        from mlx_audio.stt import load as load_asr

        # Kokoro's espeak fallback logs a note per unknown word and resets its level, so detach it instead.
        logging.getLogger("phonemizer").propagate = False
        jieba.setLogLevel(logging.WARNING)  # Kokoro's Mandarin G2P prints its dictionary loading twice otherwise
        asr = local_model(settings.speech.asr, self.root)
        voice = local_model(speaker.MODEL, self.root)
        # Warm up model kernels and speech front ends before the first turn.
        started = time.perf_counter()
        self.asr = load_asr(str(asr))
        self._transcribe(bytes(MIC_RATE))
        self.ready["asr"] = time.perf_counter() - started
        self._load_tts(settings.speech.tts, warmup=True)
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

    @property
    def _is_fish(self):
        return getattr(self.tts, "model_type", None) == "fish_speech"

    def _reference_prompt(self, voice):
        """Reuse the encoded reference until the voice or either file changes."""
        import mlx.core as mx
        from mlx_audio.audio_io import read as read_audio

        wav, txt = self.voices / f"{voice}.wav", self.voices / f"{voice}.txt"
        try:
            key = (voice, wav.stat().st_mtime_ns, txt.stat().st_mtime_ns)
            if self._reference and self._reference[0] == key:
                return self._reference[1]
            transcript = txt.read_text(encoding="utf-8").strip()
            if not transcript:
                raise ValueError("empty transcript")
            audio, sr = read_audio(wav, dtype="float32", nchannels=1)
            if not audio.size:
                raise ValueError("empty recording")
            ref_audio = mx.array(resample(audio.ravel(), sr, self.tts.sample_rate))
            prompt = self.tts._prepare_reference_prompt(ref_audio, transcript)
            if not prompt[1] or not all(tokens.size for tokens in prompt[1]):
                raise ValueError("recording is too short to encode")
            mx.eval(*prompt[1])
        except Exception as exc:
            raise VoiceReferenceError(f"Could not use the reference recording and transcript for “{voice}”.") from exc
        self._reference = key, prompt
        return prompt

    def _fish_parts(self, text, voice=None):
        preview = voice is not None
        voice = voice if preview else settings.speech.fish_voice
        prompt = None
        if voice:
            try:
                prompt = self._reference_prompt(voice)
            except VoiceReferenceError as exc:
                if preview:
                    raise
                logging.warning("%s (%s) Using the default voice.", exc, exc.__cause__)
        # mlx-audio calls this hook even without ref_audio and has no argument for pre-encoded tokens.
        # Generation runs on the single MLX worker, so the override is private to this sentence.
        if prompt:
            self.tts._prepare_reference_prompt = lambda *args, **kwargs: prompt
        try:
            for part in self.tts.generate(text=text, max_tokens=2048):
                raw = np.asarray(part.audio, np.float32).ravel()
                if raw.size:
                    yield np.tanh(resample(raw, part.sample_rate, RATE) * FISH_GAIN), None
        finally:
            if prompt:
                del self.tts._prepare_reference_prompt

    def _kokoro_parts(self, text, language, mouth_cues, voice=None):
        # Kokoro's generate() drops the durations lip-sync needs.
        voice = kokoro_voice(text, language) if voice is None else voice
        for part in self.tts._get_pipeline(voice[0])(text, voice=voice):
            sound = np.clip(np.asarray(part.audio[0], np.float32), -1, 1)
            timed = None
            if mouth_cues:
                timed = visemes.runs(getattr(part, "phonemes", None), getattr(part, "pred_dur", None),
                                     self.tts.vocab, len(sound))
                if timed is None:
                    logging.warning("Kokoro timing unavailable for %r. Moving the mouth by volume.", text)
            yield sound, timed

    def _fish_cues(self, text, language, samples):
        if self._aligner is not None and language == "english":
            try:
                timed = self._aligner.runs(text, samples)
                if timed:
                    return timed
            except Exception as exc:
                logging.warning("Charsiu alignment failed (%s). Moving the mouth by volume.", exc)
        return loudness(samples)

    def _voice(self, text, language, mouth_cues=True, voice=None):
        import mlx.core as mx

        fish = self._is_fish
        parts = self._fish_parts(text, voice) if fish else self._kokoro_parts(text, language, mouth_cues, voice)
        audio, cues = [], []
        try:
            with closing(parts):
                for sound, timed in parts:
                    audio.append(sound)
                    if mouth_cues and not fish:
                        cues.extend(timed if timed is not None else loudness(sound))
                    mx.clear_cache()
        except VoiceReferenceError:
            raise
        except Exception:  # one unpronounceable sentence must not end the reply
            logging.exception("%s could not voice %r", "Fish Audio" if fish else "Kokoro", text)
            return b"", []
        if not audio:
            return b"", []
        samples = audio[0] if len(audio) == 1 else np.concatenate(audio)
        if mouth_cues and fish:
            # Fish can split a sentence across several results without giving us each part's text.
            cues = self._fish_cues(text, language, samples)
        return (samples * 32767).astype("<i2").tobytes(), cues

    def _synthesize(self, text, language, mouth_cues=True):
        if self.tts_model != settings.speech.tts:
            self._load_tts(settings.speech.tts)
        return self._voice(text, language, mouth_cues)

    def _preview(self, tts, voice, language="english"):
        if self.tts_model != tts:
            self._load_tts(tts)
        text = PREVIEW_TEXT["english"] if self._is_fish else PREVIEW_TEXT[language]
        pcm, _ = self._voice(text, language, mouth_cues=False, voice=voice)
        return pcm
