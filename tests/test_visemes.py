import json
import struct
import sys
import unittest
import wave
from types import SimpleNamespace
from unittest import mock

import numpy as np
import opuslib_next as opus

from stackchan.audio import Audio, FRAME_BYTES, RATE, SAMPLES
from stackchan.device import Device
from stackchan.local.speech import FISH_GAIN, PREVIEW_TEXT, Speech, VoiceReferenceError, local_model
from stackchan.settings import FISH_MODEL, TTS_MODELS, settings
from stackchan.visemes import (AFTER, AH, BEFORE, CLOSED, EARLY, EE, GLIDES, NARROW, OO, REST, SCHWA, SLOT, SOUNDS,
                               UNIT, frame, runs)
from support import ROOT, temp_folder


# Kokoro's own output for "Peekaboo!" in af_bella: its phonemes, and a duration for each plus one at either end.
PEEKABOO = "pˈikəbˌu!", [17, 2, 2, 3, 3, 2, 2, 3, 15, 9, 1]
VOCAB = set(SOUNDS) | set(GLIDES) | set(BEFORE) | set(AFTER)


def timed(phonemes, durations, vocab=VOCAB):
    return runs(phonemes, durations, vocab, sum(durations) * UNIT)


def placed(runs, first=0):
    """Runs as the (pose, first, last) spans that frame() reads."""
    out = []
    for pose, samples in runs:
        out.append((pose, first, first + samples))
        first += samples
    return out


class SpansTest(unittest.TestCase):
    def test_each_sound_gets_its_pose_and_time(self):
        # The stress marks' time goes to the vowels after them, and the silence at both ends is rest. Every
        # pose moves EARLY ahead: Kokoro's audio runs that far ahead of its durations.
        self.assertEqual(timed(*PEEKABOO), [
            (REST, 17 * UNIT - EARLY), (CLOSED, 2 * UNIT), (EE, 5 * UNIT), (NARROW, 3 * UNIT), (SCHWA, 2 * UNIT),
            (CLOSED, 2 * UNIT), (OO, 18 * UNIT), (REST, 10 * UNIT + EARLY)])

    def test_a_break_between_words_belongs_to_the_next_word(self):
        # Before a P, B or M the break is where the lips are shut: Kokoro's audio is quiet there, and the B's own
        # 25 ms is mostly its release.
        self.assertEqual(timed("pi bu", [4, 1, 2, 3, 1, 3, 1]), [
            (REST, 4 * UNIT - EARLY), (CLOSED, UNIT), (EE, 2 * UNIT), (CLOSED, 4 * UNIT), (OO, 3 * UNIT),
            (REST, UNIT + EARLY)])

    def test_a_pause_is_rest(self):
        paused = [(REST, 4 * UNIT - EARLY), (CLOSED, UNIT), (EE, 2 * UNIT), (REST, 4 * UNIT), (CLOSED, UNIT),
                  (OO, 3 * UNIT), (REST, UNIT + EARLY)]
        self.assertEqual(timed("pi bu", [4, 1, 2, 4, 1, 3, 1]), paused)  # longer than a break between words
        self.assertEqual(timed("pi, bu", [4, 1, 2, 2, 2, 1, 3, 1]), paused)  # the comma and the space together
        self.assertEqual(timed(" pi", [4, 1, 1, 1, 1]), [  # no word before it
            (REST, 5 * UNIT - EARLY), (CLOSED, UNIT), (EE, UNIT), (REST, UNIT + EARLY)])

    def test_mandarin_tones_and_aspiration_lengthen_their_sound(self):
        self.assertEqual(timed("tʰu↘", [4, 1, 2, 6, 3, 5]), [
            (REST, 4 * UNIT - EARLY), (NARROW, 3 * UNIT), (OO, 9 * UNIT), (REST, 5 * UNIT + EARLY)])

    def test_a_diphthong_glides_between_two_poses(self):
        self.assertEqual(timed("bˈI", [1, 2, 1, 4, 1]), [
            (CLOSED, 2 * UNIT), (AH, 5 * UNIT // 2), (EE, 5 * UNIT - 5 * UNIT // 2), (REST, 2 * UNIT)])

    def test_symbols_kokoro_drops_have_no_duration(self):
        # Kokoro's vocabulary has ɡ (U+0261) but not the ASCII g, so "go" reaches it as "o".
        # Silence shorter than the 45 ms the poses move ahead gives them all it has.
        self.assertEqual(timed("go", [1, 3, 1]), [(SOUNDS["o"], 3 * UNIT), (REST, 2 * UNIT)])

    def test_timing_that_does_not_add_up_is_refused(self):
        phonemes, durations = PEEKABOO
        self.assertIsNone(runs(phonemes, durations[:-1], VOCAB, sum(durations) * UNIT))
        self.assertIsNone(runs(phonemes, durations, VOCAB, sum(durations) * UNIT + 1))
        for malformed in (None, 3, [[1, 1, 1]], [1.0, 1.0, 1.0], [3, -1, 1]):
            with self.subTest(durations=malformed):
                self.assertIsNone(runs("p", malformed, VOCAB, 3 * UNIT))

    def test_every_symbol_kokoro_can_speak_has_a_pose(self):
        config = ROOT / "models/Kokoro-82M-bf16/config.json"
        if not config.exists():
            self.skipTest("Kokoro has not been downloaded")
        self.assertEqual(set(json.loads(config.read_text(encoding="utf-8"))["vocab"]), VOCAB)


class SynthesisTest(unittest.TestCase):
    def test_missing_timing_preserves_pcm_and_other_parts_phonemes(self):
        voiced = np.full((1, 3 * UNIT), 0.25, dtype=np.float32)
        gap = np.zeros((1, 2 * SLOT), dtype=np.float32)
        gap[0, SLOT:] = -0.5
        parts = [SimpleNamespace(audio=voiced, phonemes="p", pred_dur=np.array([1, 1, 1])),
                 SimpleNamespace(audio=gap, phonemes="i", pred_dur=None),
                 SimpleNamespace(audio=voiced, phonemes="i", pred_dur=np.array([1, 1, 1]))]
        speech = Speech(ROOT)
        self.addCleanup(speech.pool.shutdown)
        speech.tts = mock.Mock(vocab=VOCAB)
        speech.tts_model = settings.speech.tts
        speech.tts._get_pipeline.return_value.return_value = parts
        mlx = SimpleNamespace(core=mock.Mock())
        with mock.patch.dict("sys.modules", {"mlx": mlx, "mlx.core": mlx.core}), self.assertLogs(level="WARNING"):
            pcm, cues = speech._synthesize("Peekaboo!", "english")
        with mock.patch.dict("sys.modules", {"mlx": mlx, "mlx.core": mlx.core}), mock.patch(
                "stackchan.local.speech.visemes.runs") as timing:
            self.assertEqual(speech._synthesize("Peekaboo!", "english", mouth_cues=False), (pcm, []))
            timing.assert_not_called()
        expected = np.concatenate([part.audio[0] for part in parts])
        self.assertEqual(pcm, (expected * 32767).astype("<i2").tobytes())
        self.assertEqual(cues, [(CLOSED, UNIT), (REST, 2 * UNIT),
                                (REST, SLOT), (SCHWA, SLOT),
                                (EE, UNIT), (REST, 2 * UNIT)])

    def test_fish_download_resumes_if_either_set_of_weights_is_missing(self):
        root = temp_folder(self)
        folder = root / FISH_MODEL.split("/")[-1]
        folder.mkdir()
        for name in ("config.json", "tokenizer.json", "tokenizer_config.json", "codec.safetensors", "model.safetensors"):
            (folder / name).touch()
        with mock.patch("huggingface_hub.snapshot_download") as download:
            self.assertEqual(local_model(FISH_MODEL, root), folder)
            download.assert_not_called()
            for name in ("codec.safetensors", "model.safetensors", "tokenizer.json"):
                with self.subTest(name=name):
                    (folder / name).unlink()
                    local_model(FISH_MODEL, root)
                    download.assert_called_once()
                    download.reset_mock()
                    (folder / name).touch()


class FakeFish:
    model_type = "fish_speech"
    sample_rate = 44100

    def __init__(self):
        self.prepared = []
        self.prompts = []
        self.texts = []

    def _prepare_reference_prompt(self, ref_audio, ref_text):
        if ref_audio is None:
            return [], []
        self.prepared.append((len(ref_audio), ref_text))
        return [ref_text], [np.array([[1, 2]], dtype=np.int32)]

    def generate(self, text, max_tokens, ref_audio=None, ref_text=None):
        self.texts.append(text)
        self.prompts.append(self._prepare_reference_prompt(ref_audio, ref_text))
        raw = np.concatenate([np.zeros(4410, dtype=np.float32), np.full(4410, 0.25, dtype=np.float32)])
        yield SimpleNamespace(audio=raw, sample_rate=self.sample_rate)


class FishSynthesisTest(unittest.TestCase):
    def setUp(self):
        self.speech = Speech(temp_folder(self))
        self.addCleanup(self.speech.pool.shutdown)
        self.fish = self.speech.tts = FakeFish()
        self.speech.tts_model = FISH_MODEL
        core = SimpleNamespace(array=np.asarray, eval=mock.Mock(), clear_cache=mock.Mock())
        # Restoring all of sys.modules would unload native SciPy modules imported during synthesis.
        for name, module in (("mlx", SimpleNamespace(core=core)), ("mlx.core", core)):
            if name in sys.modules:
                self.addCleanup(sys.modules.__setitem__, name, sys.modules[name])
            else:
                self.addCleanup(sys.modules.pop, name)
            sys.modules[name] = module
        self.enterContext(mock.patch.object(settings.speech, "fish_voice", "sample"))
        self.enterContext(mock.patch.object(settings.speech, "tts", FISH_MODEL))
        self.speech.voices.mkdir()
        self.wav = self.speech.voices / "sample.wav"
        self.txt = self.speech.voices / "sample.txt"
        with wave.open(str(self.wav), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(np.zeros(1600 * 2, dtype="<i2").tobytes())
        self.txt.write_text("Reference transcript.\n", encoding="utf-8")

    def test_default_voice_resamples_and_tracks_loudness(self):
        settings.speech.fish_voice = ""
        pcm, cues = self.speech._synthesize("Hello.", "english")
        samples = np.frombuffer(pcm, "<i2")
        self.assertEqual(len(samples), RATE // 5)
        self.assertEqual(samples[RATE // 20], 0)
        self.assertAlmostEqual(samples[3 * RATE // 20] / 32767, np.tanh(0.25 * FISH_GAIN), places=3)
        self.assertEqual(sum(length for _, length in cues), len(samples))
        self.assertIn(REST, [pose for pose, _ in cues])
        self.assertIn(SCHWA, [pose for pose, _ in cues])
        self.assertEqual(self.speech._synthesize("Hello.", "english", mouth_cues=False), (pcm, []))
        self.assertEqual(self.fish.prepared, [])

    def test_reuses_reference_until_transcript_changes(self):
        self.speech._synthesize("First line.", "english")
        self.speech._synthesize("Second line.", "english")
        self.assertEqual(self.fish.prepared, [(4410, "Reference transcript.")])
        self.assertEqual(self.fish.prompts[-1][0], ["Reference transcript."])
        self.txt.write_text("Updated.", encoding="utf-8")
        self.speech._synthesize("Third line.", "english")
        self.assertEqual(self.fish.prompts[-1][0], ["Updated."])

    def test_unusable_reference_keeps_speaking_with_default_voice(self):
        self.speech._synthesize("Before.", "english")
        self.assertEqual(self.fish.prompts[-1][0], ["Reference transcript."])
        for file, bad in ((self.txt, b"\xff"), (self.txt, b"\n"), (self.wav, b"bad audio"), (self.wav, None)):
            with self.subTest(file=file.name, data=bad), self.assertLogs(level="WARNING"):
                if bad is None:
                    file.unlink()
                else:
                    file.write_bytes(bad)
                pcm, _ = self.speech._synthesize("Fallback.", "english")
                self.assertTrue(pcm)
                self.assertEqual(self.fish.prompts[-1], ([], []))
                with self.assertRaises(VoiceReferenceError):
                    self.speech._preview(FISH_MODEL, "sample")
                self.assertEqual(self.fish.texts[-1], "Fallback.")
            self.txt.write_text("Restored.", encoding="utf-8")

    def test_error_restores_reference_hook(self):
        original = self.fish._prepare_reference_prompt
        with (mock.patch.object(self.fish, "generate", side_effect=RuntimeError("boom")),
              self.assertLogs(level="ERROR")):
            self.assertEqual(self.speech._synthesize("Broken.", "english"), (b"", []))
        self.assertEqual(self.fish._prepare_reference_prompt, original)

    def test_preview_keeps_only_one_tts_model_loaded(self):
        kokoro_repo = TTS_MODELS[0]
        core = sys.modules["mlx.core"]
        spoken_kokoro = []

        class FakeKokoro:
            vocab = VOCAB

            def __init__(self):
                self._pipelines = {"a": object()}

            def _get_pipeline(self, code):
                def run(text, voice):
                    spoken_kokoro.append((code, text, voice))
                    return [SimpleNamespace(audio=np.full((1, 480), 0.2, dtype=np.float32))]
                return run

        initial_kokoro = FakeKokoro()
        reloaded_kokoro = FakeKokoro()
        loaded_fish = FakeFish()
        self.speech.tts = initial_kokoro
        self.speech.tts_model = kokoro_repo

        load_events = []

        def fake_load(path):
            # Previous model and its caches must already be released before loading the next one.
            self.assertIsNone(self.speech.tts)
            self.assertIsNone(self.speech._reference)
            self.assertGreater(core.clear_cache.call_count, 0)
            load_events.append(path)
            return loaded_fish if "fish" in path else reloaded_kokoro

        tts_module = "mlx_audio.tts"
        if tts_module in sys.modules:
            self.addCleanup(sys.modules.__setitem__, tts_module, sys.modules[tts_module])
        else:
            self.addCleanup(sys.modules.pop, tts_module)
        sys.modules[tts_module] = SimpleNamespace(load=fake_load)

        with (mock.patch("stackchan.local.speech.local_model", side_effect=lambda repo, root: root / repo.split("/")[-1]),
              mock.patch.object(settings.speech, "tts", kokoro_repo)):
            # Swap Kokoro -> Fish for preview with reference clip.
            pcm = self.speech._preview(FISH_MODEL, "sample", "english")
            self.assertTrue(pcm)
            self.assertEqual(initial_kokoro._pipelines, {})
            self.assertIs(self.speech.tts, loaded_fish)
            self.assertEqual(self.speech.tts_model, FISH_MODEL)
            self.assertEqual(loaded_fish.texts[-1], PREVIEW_TEXT["english"])
            self.assertEqual(loaded_fish.prompts[-1][0], ["Reference transcript."])

            # Previewing default Fish voice reuses loaded Fish without reloading or changing settings.
            pcm_default = self.speech._preview(FISH_MODEL, "", "english")
            self.assertTrue(pcm_default)
            self.assertEqual(len(load_events), 1)
            self.assertEqual(loaded_fish.prompts[-1], ([], []))
            self.assertEqual(settings.speech.fish_voice, "sample")

            # Swap Fish -> Kokoro for Mandarin preview.
            pcm_zh = self.speech._preview(kokoro_repo, "zf_xiaobei", "mandarin")
            self.assertTrue(pcm_zh)
            self.assertEqual(len(load_events), 2)
            self.assertIs(self.speech.tts, reloaded_kokoro)
            self.assertEqual(spoken_kokoro[-1], ("z", PREVIEW_TEXT["mandarin"], "zf_xiaobei"))

            # If a preview left Fish loaded, normal synthesize swaps back to settings.speech.tts.
            self.speech._preview(FISH_MODEL, "", "english")
            self.assertIs(self.speech.tts, loaded_fish)
            self.speech._synthesize("Back to Kokoro.", "english", mouth_cues=False)
            self.assertIs(self.speech.tts, reloaded_kokoro)
            self.assertEqual(self.speech.tts_model, kokoro_repo)


class FrameTest(unittest.TestCase):
    def test_peekaboo_is_the_reviewed_sequence(self):
        cues = placed(timed(*PEEKABOO))
        words = [frame(cues, start) for start in range(0, cues[-1][2], SAMPLES)]
        self.assertEqual([f"{word:04x}" for word in words], [
            "0000", "0000", "0000", "0013", "0332", "0271", "0555", "0555", "0555", "0550", "0000", "0000", "0000"])

    def test_a_brief_closure_always_shows_once(self):
        vowel = 10 * SLOT
        for offset in range(0, SAMPLES + SLOT, 120):  # a 25 ms closure slid across slot and frame edges
            cues = placed([(AH, vowel + offset), (CLOSED, UNIT), (AH, vowel)])
            shown = [frame(cues, start) >> shift & 0xF
                     for start in range(0, 2 * vowel + SAMPLES, SAMPLES) for shift in (8, 4, 0)]
            self.assertEqual(shown.count(CLOSED), 1, offset)
            self.assertEqual(shown.index(CLOSED), (vowel + offset + UNIT // 2) // SLOT, offset)

    def test_audio_without_cues_is_at_rest(self):
        self.assertEqual(frame(placed([(OO, SLOT + 1)]), 0), 0x0500)  # one sample does not fill the second slot
        self.assertEqual(frame([], 0), 0)


class Socket:
    closed = False

    def __init__(self):
        self.packets = []

    async def send_json(self, data):
        pass

    async def send_bytes(self, data):
        self.packets.append(data)


class DeviceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(mock.patch.multiple(Device, LEAD=1e9, SETTLE=0))  # send without pacing

    def device(self):
        socket = Socket()
        hello = {"version": 3, "features": {"saga_viseme_v1": True}}
        return Device(socket, hello, "http://bridge/xiaozhi/vision"), socket

    @staticmethod
    def words(socket):
        return [packet[4:6].hex() for packet in socket.packets]

    async def test_cues_do_not_depend_on_how_the_audio_arrives(self):
        runs = timed(*PEEKABOO)
        samples = sum(length for _, length in runs)
        whole, socket = self.device()
        await whole.play(bytes(samples * 2), flush=True, cues=runs)
        expected = self.words(socket)
        self.assertEqual(expected[3:7], ["0013", "0332", "0271", "0555"])
        self.assertEqual(len(expected), -(-samples // SAMPLES))  # the last, partial frame is padded out at rest

        pieces, socket = self.device()
        for run in runs:  # one sound at a time, as short sentences would arrive
            await pieces.play(bytes(run[1] * 2), cues=[run])
        await pieces.play(b"", flush=True)
        self.assertEqual(self.words(socket), expected)

    async def test_the_cue_word_leads_the_opus_data(self):
        device, socket = self.device()
        await device.play(bytes(FRAME_BYTES), cues=[(CLOSED, SLOT), (EE, SLOT), (OO, SLOT)])
        kind, _, size = struct.unpack("!BBH", socket.packets[0][:4])
        self.assertEqual((kind, size, socket.packets[0][4:6]), (0, len(socket.packets[0]) - 4, b"\x01\x35"))
        self.assertEqual(len(opus.Decoder(RATE, 1).decode(socket.packets[0][6:], SAMPLES)), FRAME_BYTES)
        for version, header in ((1, 0), (2, 16)):
            self.assertEqual(Audio(version).encode(bytes(FRAME_BYTES), 0x0135)[header:header + 2], b"\x01\x35")

    async def test_an_interrupted_reply_leaves_no_cues_behind(self):
        device, socket = self.device()
        await device.play(bytes(SLOT * 2), cues=[(OO, SLOT)])  # too short to send
        await device.stop()
        await device.play(bytes(FRAME_BYTES))
        self.assertEqual(self.words(socket), ["0000"])

    async def test_a_robot_without_lip_sync_gets_plain_opus(self):
        socket = Socket()
        device = Device(socket, {"version": 3, "features": {"mcp": True}}, "http://bridge/xiaozhi/vision")
        await device.play(bytes(FRAME_BYTES), cues=[(OO, SAMPLES)])
        self.assertEqual(len(opus.Decoder(RATE, 1).decode(socket.packets[0][4:], SAMPLES)), FRAME_BYTES)
