"""One-shot local bridge to benchmark StackChan JPEG uploads with the microphone running."""

import argparse
import asyncio
import hmac
import json
import os
import shutil
import statistics
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from aiohttp import web

from stackchan.audio import MIC_RATE
from stackchan.camera import MAX_JPEG
from stackchan.discovery import advertise
from stackchan.server import make_app
from stackchan.settings import FILE, settings


def align_audio(packets, seconds):
    """Backfill bursts from their arrival times, keeping long gaps silent instead of shortening the clip."""
    end = round(seconds * MIC_RATE)
    audio = bytearray(end * 2)
    covered = 0
    for received, pcm in reversed(packets):
        # Adjacent Opus packets are continuous even when Wi-Fi bunches them together.
        arrival = round(received * MIC_RATE)
        if end - arrival > MIC_RATE // 10:
            end = arrival
        start = end - len(pcm) // 2
        if end <= 0:
            break
        audio[max(0, start) * 2:end * 2] = pcm[max(0, -start) * 2:]
        covered += end - max(0, start)
        end = start
    return audio, covered / MIC_RATE


def compose(folder, report, pcm):
    """Hold each image to the next frame timestamp, including the first and last partial intervals."""
    shots = report["shots"]
    times = [shot["time"] for shot in shots]
    times[0] = 0
    times.append(report["seconds"])
    with (folder / "frames.txt").open("w") as manifest:
        for i, (start, end) in enumerate(zip(times, times[1:])):
            print(f"file {i}.jpg\nduration {end - start:.6f}", file=manifest)
        # The concat demuxer needs a final timestamp to honor the last duration.
        print(f"file {len(shots) - 1}.jpg", file=manifest)
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-f", "concat", "-i", "frames.txt",
        "-f", "s16le", "-ar", str(MIC_RATE), "-ac", "1", "-i", "pipe:0",
        "-t", str(report["seconds"]), "-vf", "fps=25,pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", "clip.mp4",
    ], input=pcm, cwd=folder, check=True, timeout=120)


class Recorder:
    """Use the first authenticated session only. No speech models, conversation history or admin console."""

    def __init__(self, folder, seconds, fps):
        self.folder, self.seconds, self.fps = folder, seconds, fps
        self.shots = []
        self.device = None
        self.started = asyncio.Event()
        self.result = asyncio.get_running_loop().create_future()

    async def start(self):
        pass

    async def stop(self):
        pass

    async def describe(self):
        return []

    async def battery_speech(self, facts, level):
        raise web.HTTPServiceUnavailable()

    async def frame(self, request):
        device = self.device
        if device is None or request.match_info["session"] != device.session_id:
            raise web.HTTPNotFound()
        expected = "Bearer " + device.camera.capability["token"]
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected.encode()):
            raise web.HTTPUnauthorized()
        if request.content_type != "image/jpeg":
            raise web.HTTPUnsupportedMediaType()
        stamp = request.headers.get("X-Frame-Us", "")
        if not stamp.isascii() or not stamp.isdigit() or len(stamp) > 8:
            raise web.HTTPBadRequest()
        timestamp = int(stamp) / 1_000_000
        async with asyncio.timeout(3):
            jpeg = await request.read()
        if len(jpeg) > MAX_JPEG or not jpeg.startswith(b"\xff\xd8\xff") or not jpeg.endswith(b"\xff\xd9"):
            raise web.HTTPBadRequest()
        if (self.device is None or timestamp >= self.seconds or len(self.shots) >= self.seconds * 20
                or (self.shots and timestamp <= self.shots[-1]["time"])):
            raise web.HTTPConflict()
        (self.folder / f"{len(self.shots)}.jpg").write_bytes(jpeg)
        self.shots.append({"time": timestamp, "bytes": len(jpeg)})
        return web.Response(status=204)

    async def capture(self, device):
        loop = asyncio.get_running_loop()
        packets = []
        mic = asyncio.Event()
        device.camera.capability["url"] = device.camera.capability["url"].replace("/vision/", "/benchmark/")

        async def receive():
            async for kind, data in device.events():
                if kind == "audio":
                    mic.set()
                    packets.append((loop.time(), data))
                elif kind in ("stop", "abort"):
                    break
            raise RuntimeError("StackChan stopped listening or disconnected during the test")

        async def benchmark():
            await device.discover()
            await asyncio.wait_for(mic.wait(), 10)
            self.device = device
            sent = loop.time()
            try:
                accepted = await device.call_tool("self.camera.benchmark", seconds=self.seconds, fps=self.fps)
            except ValueError as exc:
                raise RuntimeError(f"Check CONFIG_STACKCHAN_CAMERA_BENCHMARK and the listening state ({exc})") from exc
            if accepted is not True:
                raise RuntimeError("StackChan did not start the camera benchmark")
            # Estimate the clock offset from the command round trip. JPEG arrival jitter
            # does not move frames on the movie timeline.
            start = (sent + loop.time()) / 2
            print("Recording camera and microphone…", flush=True)
            await asyncio.sleep(max(0, start + self.seconds - loop.time()) + 0.25)
            return start

        reader = asyncio.create_task(receive())
        timer = asyncio.create_task(benchmark())
        try:
            done, _ = await asyncio.wait([reader, timer], return_when=asyncio.FIRST_COMPLETED)
            if reader in done:
                reader.result()
            start = timer.result()
        finally:
            self.device = None
            reader.cancel()
            timer.cancel()
            await asyncio.gather(reader, timer, return_exceptions=True)

        if not self.shots:
            raise RuntimeError("No JPEGs arrived from the camera benchmark")
        audio = [(at - start, data) for at, data in packets if start <= at <= start + self.seconds]
        pcm, covered = align_audio(audio, self.seconds)
        if not covered:
            raise RuntimeError("No microphone audio arrived during capture")
        gaps = [b["time"] - a["time"] for a, b in zip(self.shots, self.shots[1:])]
        counts = [0] * self.seconds
        for shot in self.shots:
            counts[int(shot["time"])] += 1
        return {"frames": len(self.shots), "seconds": self.seconds, "target_fps": self.fps,
                "frames_per_second": counts,
                "fps": len(self.shots) / self.seconds, "mic_seconds": covered,
                "median_interval": statistics.median(gaps) if gaps else None,
                "max_interval": max(gaps, default=None), "shots": self.shots}, pcm

    async def session(self, device):
        if self.started.is_set():
            return
        self.started.set()
        try:
            result = await self.capture(device)
        except Exception as exc:
            self.result.set_exception(exc)
        except asyncio.CancelledError:
            self.result.cancel()
            raise
        else:
            self.result.set_result(result)


async def record(token, folder, seconds, fps):
    backend = Recorder(folder, seconds, fps)
    app = make_app(token, backend, pairings_file=FILE.with_name("bridge-pairings.json"))
    app.router.add_post("/xiaozhi/benchmark/{session}", backend.frame)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, settings.server.host, settings.server.port).start()
        registration = asyncio.create_task(advertise(settings.server.port))
        try:
            print("Ready. Tap StackChan in AI.AGENT within 120 seconds.", flush=True)
            await asyncio.wait_for(backend.started.wait(), 120)
            return await backend.result
        finally:
            registration.cancel()
            await asyncio.gather(registration, return_exceptions=True)
    finally:
        await runner.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=10, help="1–60 seconds (default 10)")
    parser.add_argument("--fps", type=int, default=2, help="1–20 frames/s, or 0 for unpaced capture (default 2)")
    args = parser.parse_args()
    if not 0 <= args.fps <= 20:
        parser.error("--fps must be between 0 and 20")
    if not 1 <= args.seconds <= 60:
        parser.error("--seconds must be between 1 and 60")
    token = os.environ.get("STACKCHAN_TOKEN")
    if not token or not shutil.which("ffmpeg"):
        parser.error("Set STACKCHAN_TOKEN and install ffmpeg as described in README.md")
    root = Path("recordings")
    root.mkdir(mode=0o700, exist_ok=True)
    name = datetime.now().strftime("stackchan-%Y%m%d-%H%M%S-%f")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        try:
            report, pcm = asyncio.run(record(token, folder, args.seconds, args.fps))
        except TimeoutError:
            parser.exit(1, "Timed out waiting for StackChan, its microphone or camera.\n")
        except (OSError, ValueError, RuntimeError) as exc:
            parser.exit(1, f"Recording failed: {exc}\n")
        print(f"{report['frames']} frames in {report['seconds']} s = {report['fps']:.2f} fps"
              f" | mic {report['mic_seconds']:.3f} s")
        print(f"Frames in each second: {report['frames_per_second']}")
        if args.fps and report["frames"] < args.seconds * args.fps:
            print(f"Below target of {args.seconds * args.fps} frames. Check gaps in the timing report.")
        if report["max_interval"] is not None:
            print(f"Frame intervals: median {report['median_interval']:.3f} s, longest {report['max_interval']:.3f} s")
        report_path = root / f"{name}.json"
        report_path.write_text(json.dumps(report, indent=2) + "\n")
        print(report_path)
        compose(folder, report, pcm)
        video = root / f"{name}.mp4"
        (folder / "clip.mp4").replace(video)
        print(video)


if __name__ == "__main__":
    main()
