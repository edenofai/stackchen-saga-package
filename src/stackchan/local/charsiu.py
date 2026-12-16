"""Time English mouth shapes against Fish Audio's waveform with Charsiu Tiny on MLX."""

import hashlib
import io
import logging
import pickle
import re
import zipfile
from collections import OrderedDict
from itertools import groupby, pairwise
from unicodedata import name, normalize

import numpy as np

from .. import visemes
from ..audio import MIC_RATE, RATE


MODEL = "charsiu/en_w2v2_tiny_fc_10ms"
REVISION = "8272e6ec07582696d212c2b15bdd271c92ae64ee"
SHA256 = "a5b59d8cc3c548382dbc38c48d537b0bb520b9a67d2fafef2afee7740f9ce0c7"
STEP = RATE // 100  # one prediction every 10 ms
HOP = MIC_RATE // 100  # 160 samples at the encoder's 16 kHz input
PAD = (400 - HOP) // 2  # center the encoder's 25 ms receptive field on a 10 ms slot

# Misaki symbols grouped in charsiu/tokenizer_en_cmu order. Class 0 is silence.
# Keep the original symbols for drawing: e.g. both ə and ʌ score as AH but look different.
PHONES = ("", "ŋ", "f", "m", "æ", "ɹr", "u", "n", "i", "W", "v", "ʊ", "OQ", "ɑa", "ɜɚ", "h",
          "z", "k", "ʧ", "w", "A", "ʒ", "t", "ɛ", "j", "əʌɐᵊ", "b", "p", "θ", "ð", "ɔ", "ɡ",
          "l", "ʤ", "Y", "ʃ", "dTɾ", "I", "s", "ɪᵻ")
PHONE_ID = {symbol: index for index, group in enumerate(PHONES) for symbol in group}
CLOSURE_IDS = [PHONE_ID[symbol] for symbol in "pbm"]


def weights(root):
    """Read only the pinned float32 checkpoint. Upstream ships a PyTorch zip, not safetensors."""
    from huggingface_hub import hf_hub_download

    folder = root / MODEL.split("/")[-1]
    path = folder / "pytorch_model.bin"
    if not path.is_file():
        logging.info("Downloading %s to %s", MODEL, folder)
        hf_hub_download(MODEL, path.name, revision=REVISION, local_dir=folder)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError(f"Unexpected Charsiu checkpoint: {path}")

    # This checkpoint stores each contiguous tensor separately. Only resolve its three known
    # pickle globals, without importing torch or executing arbitrary checkpoint code.
    def tensor(key, offset, shape, stride, *unused):
        values = np.frombuffer(archive.read(f"archive/data/{key}"), dtype="<f4").reshape(shape)
        if offset or values.strides != tuple(s * values.itemsize for s in stride):
            raise ValueError("Expected a contiguous Charsiu tensor")
        return values

    class Reader(pickle.Unpickler):
        def find_class(self, module, name):
            return {("collections", "OrderedDict"): OrderedDict, ("torch", "FloatStorage"): "float32",
                    ("torch._utils", "_rebuild_tensor_v2"): tensor}[module, name]

        def persistent_load(self, storage):
            if storage[:2] != ("storage", "float32"):
                raise ValueError("Expected float32 Charsiu weights")
            return storage[2]

    with zipfile.ZipFile(io.BytesIO(data)) as archive, archive.open("archive/data.pkl") as metadata:
        return Reader(metadata).load()


def _merge_runs(runs):
    return [(pose, sum(length for _, length in group)) for pose, group in groupby(runs, key=lambda run: run[0])]


def _smooth_runs(runs):
    """Keep short dips in a Fish sentence from becoming separate mouth movements."""
    runs = _merge_runs(runs)
    smoothed = runs.copy()
    for i in range(1, len(runs) - 1):
        pose, length = runs[i]
        if pose == visemes.REST and length < visemes.SLOT:
            minimum = visemes.NARROW
        elif pose == visemes.NARROW and length <= 3 * visemes.SLOT // 2:
            minimum = visemes.EE
        else:
            continue
        # Carry the surrounding speech through brief dips. Give the next vowel a head start.
        before, after = runs[i - 1][0], runs[i + 1][0]
        if after >= minimum:
            smoothed[i] = (after, length)
        elif before >= minimum:
            smoothed[i] = (before, length)
    return _merge_runs(smoothed)


def align(scores, symbols, samples):
    """Find the best ordered path through the requested sounds, leaving acoustic pauses in place."""
    if not symbols or len(scores) != (samples + STEP - 1) // STEP or not np.isfinite(scores).all():
        return None
    predictions = scores.argmax(axis=1)
    speech = np.flatnonzero(predictions != 0)
    if len(speech) < len(symbols):
        return None

    # Each speech frame either continues the current sound or starts the next one.
    # Store only that decision per cell; two score rows suffice for the forward pass.
    columns = np.array([PHONE_ID[s] for s in symbols])
    best = np.full(len(symbols), -np.inf, dtype=np.float32)
    best[0] = scores[speech[0], columns[0]]
    previous = np.empty_like(best)
    previous[0] = -np.inf
    advanced = np.empty((len(speech), len(symbols)), dtype=bool)
    advanced[0] = False
    for i, frame in enumerate(speech[1:], 1):
        previous[1:] = best[:-1]
        np.greater(previous, best, out=advanced[i])
        np.maximum(previous, best, out=best)
        best += scores[frame, columns]

    # Trace back from the final sound. A frame skipped as silence stays at rest (-1).
    path = np.full(len(scores), -1, dtype=int)
    sound = len(symbols) - 1
    for i in range(len(speech) - 1, -1, -1):
        path[speech[i]] = sound
        if advanced[i, sound]:
            sound -= 1

    closures = np.isin(predictions, CLOSURE_IDS)
    runs = []
    changes = (np.flatnonzero(np.diff(path)) + 1).tolist()
    for start, end in pairwise([0, *changes, len(path)]):
        index = path[start]
        length = min(end * STEP, samples) - start * STEP
        if index < 0:
            runs.append((visemes.REST, length))
        elif index > 0 and columns[index] in CLOSURE_IDS and not closures[start:end].any():
            # A forced path assigns every phone time, even where the audio suggests no lip closure.
            runs.append((visemes.NARROW, length))
        else:
            runs.extend(visemes.sound_runs(symbols[index], length))
    return _smooth_runs(runs)


class Charsiu:
    def __init__(self, root):
        import mlx.core as mx
        from misaki import en, espeak
        from mlx_audio.stt.models.wav2vec import Model, ModelConfig

        config = ModelConfig(hidden_size=384, num_hidden_layers=6, num_attention_heads=6,
                             conv_stride=(5, 2, 2, 2, 2, 2, 1), vocab_size=42)
        self.encoder = Model(config)
        params = {name: mx.array(value) for name, value in weights(root).items()}
        self.head = params.pop("lm_head.weight").T
        self.bias = params.pop("lm_head.bias")
        self.encoder.load_weights(list(self.encoder.sanitize(params).items()))
        self.encoder.eval()
        self.g2p = en.G2P(fallback=espeak.EspeakFallback(british=False))

    def _symbols(self, text):
        spoken = normalize("NFKC", re.sub(r"\[[^\]]*\]|<\|speaker:\d+\|>", " ", text))
        # English G2P can pronounce the Unicode names of letters from other scripts.
        if any(c.isalpha() and not name(c, "").startswith("LATIN ") for c in spoken):
            return []
        phonemes, _ = self.g2p(spoken)
        if "❓" in phonemes:
            return []
        # Charsiu uses one ER class for each of these r-colored vowels.
        phonemes = phonemes.replace("ɜɹ", "ɜ").replace("əɹ", "ɚ")
        return [symbol for symbol in phonemes if symbol in PHONE_ID]

    def runs(self, text, audio):
        """Return pose durations in 24 kHz samples, or None for the volume fallback."""
        import mlx.core as mx
        from scipy.signal import resample_poly

        symbols = self._symbols(text)
        frames = (len(audio) + STEP - 1) // STEP
        if not symbols or len(symbols) > frames:
            return None
        x = resample_poly(audio, MIC_RATE, RATE)
        variance = x.var()
        if not np.isfinite(variance) or variance < 1e-7:  # skip invalid audio and near silence
            return None
        x = (x - x.mean()) / np.sqrt(variance + 1e-7)
        x = np.pad(x, (PAD, PAD + frames * HOP - len(x)))
        hidden = self.encoder(mx.array(x[None, :]), output_hidden_states=False).last_hidden_state
        scores = np.asarray(hidden[0] @ self.head + self.bias)
        return align(scores, symbols, len(audio))
