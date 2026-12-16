import asyncio
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from aiohttp.test_utils import TestClient, TestServer
from yarl import URL

from stackchan.audio import Audio, FRAME_BYTES, MIC_RATE
from stackchan.server import make_app
from tools.record_stackchan import Recorder, align_audio, compose


class RecordingTest(unittest.IsolatedAsyncioTestCase):
    def test_audio_backfills_bursts_and_preserves_gaps(self):
        frame = b"\x01\x00" * (MIC_RATE // 10)
        pcm, covered = align_audio([(0.1, frame), (0.5, frame), (0.5, frame)], 0.5)
        self.assertEqual(pcm, frame + bytes(len(frame) * 2) + frame * 2)
        self.assertAlmostEqual(covered, 0.3)

    async def test_unsupported_firmware_never_falls_back_to_a_photo(self):
        async def events():
            yield "audio", bytes(1920)
            await asyncio.Event().wait()

        device = Mock(events=events, discover=AsyncMock(), call_tool=AsyncMock(side_effect=ValueError("Unknown tool")))
        device.camera.capability = {"url": "http://bridge/xiaozhi/vision/test"}
        with self.assertRaisesRegex(RuntimeError, "CONFIG_STACKCHAN_CAMERA_BENCHMARK"):
            await Recorder(None, 10, 0).capture(device)
        device.call_tool.assert_awaited_once_with("self.camera.benchmark", seconds=10, fps=0)
        device.camera.take_photo.assert_not_called()

    async def test_recording_over_websocket_and_http(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        backend = Recorder(folder, 1, 2)
        app = make_app("secret", backend)
        app.router.add_post("/xiaozhi/benchmark/{session}", backend.frame)
        client = await self.enterAsyncContext(TestClient(TestServer(app)))
        ws = await client.ws_connect("/xiaozhi/ws", headers={"Authorization": "Bearer secret"})
        await ws.send_json({"type": "hello", "transport": "websocket", "version": 3,
                            "features": {"mcp": True}, "audio_params": {"format": "opus", "channels": 1}})
        self.assertEqual((await ws.receive_json())["type"], "hello")
        await ws.send_json({"type": "listen", "state": "start"})
        packet = Audio(3).encode(bytes(FRAME_BYTES))
        await ws.send_bytes(packet)
        async with asyncio.timeout(5):
            for method in ("initialize", "tools/list", "tools/call"):
                rpc = (await ws.receive_json())["payload"]
                self.assertEqual(rpc["method"], method)
                if method == "initialize":
                    vision = rpc["params"]["capabilities"]["vision"]
                    result = {}
                elif method == "tools/list":
                    result = {"tools": []}  # user-only tool
                else:
                    self.assertEqual(rpc["params"], {"name": "self.camera.benchmark",
                                                     "arguments": {"seconds": 1, "fps": 2}})
                    result = {"content": [{"text": "true"}]}
                await ws.send_json({"type": "mcp", "payload": {"id": rpc["id"], "result": result}})
            path = URL(vision["url"]).path
            self.assertTrue(path.startswith("/xiaozhi/benchmark/"))
            headers = {"Content-Type": "image/jpeg", "X-Frame-Us": "30000"}
            jpeg = b"\xff\xd8\xffimage\xff\xd9"
            self.assertEqual((await client.post(path, data=jpeg, headers=headers)).status, 401)
            headers["Authorization"] = "Bearer " + vision["token"]
            self.assertEqual((await client.post(path, data=b"oops", headers=headers)).status, 400)
            self.assertEqual((await client.post(path, data=jpeg, headers=headers)).status, 204)
            self.assertEqual((await client.post(path, data=jpeg, headers=headers)).status, 409)
            for i in range(8):
                await asyncio.sleep(0.11)
                await ws.send_bytes(packet)
                if i == 3:
                    headers["X-Frame-Us"] = "530000"
                    self.assertEqual((await client.post(path, data=jpeg, headers=headers)).status, 204)
            report, pcm = await backend.result
        self.assertEqual(report["frames"], 2)
        self.assertEqual(report["fps"], 2)
        self.assertEqual(report["frames_per_second"], [2])
        self.assertAlmostEqual(report["median_interval"], 0.5)
        self.assertGreater(report["mic_seconds"], 0.8)
        self.assertEqual(len(pcm), MIC_RATE * 2)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg and ffprobe")
    def test_mp4_has_both_tracks_and_holds_frames_for_measured_intervals(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for i, color in enumerate(("black", "white", "black")):
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=64x48",
                            "-frames:v", "1", str(folder / f"{i}.jpg")], check=True)
        report = {"seconds": 1.2, "shots": [{"time": 0.1}, {"time": 0.4}, {"time": 0.9}]}
        compose(folder, report, bytes(round(1.2 * MIC_RATE) * 2))
        clip = str(folder / "clip.mp4")
        streams = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_streams", "-of", "json", clip]))["streams"]
        self.assertEqual({stream["codec_name"] for stream in streams}, {"h264", "aac"})
        for stream in streams:
            self.assertAlmostEqual(float(stream["duration"]), 1.2, delta=0.04)
        pixels = subprocess.check_output(["ffmpeg", "-v", "error", "-i", clip, "-vf", "scale=1:1",
                                          "-pix_fmt", "gray", "-f", "rawvideo", "-"])
        self.assertLess(pixels[8], 20)
        self.assertGreater(pixels[11], 230)
        self.assertGreater(pixels[21], 230)
        self.assertLess(pixels[24], 20)
