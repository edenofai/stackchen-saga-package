# StackChan Saga Package

![StackChan, The Local Agent Saga. A smiling robot towers over a keycap city at sunset.](docs/banners/pocket-kaiju-hero.webp)

**StackChan Saga** brings "Adam" to the M5Stack StackChan running 1.6.2. The package includes custom firmware, a local AI bridge for **AI.AGENT**, and a web admin console.

Choose [ChatGPT, Claude, Gemini, or a local model](#supported-language-models) for conversation. Speech recognition, speech synthesis, speaker recognition, and SQLite memory run on your Mac.

[Meet Adam](#the-stackchan-saga) · [Power up](#chapter-1-power-up) · [Start the bridge](#chapter-2-start-the-bridge) · [Connect the robot](#chapter-3-make-contact) · [Tune Adam](#chapter-4-tune-adam) · [For contributors](#for-contributors)

## The StackChan Saga

https://github.com/user-attachments/assets/76682e56-db35-48f5-949a-95ec7cb754d5

The firmware handles Adam’s face and movements. The bridge on your computer handles the conversation.

### The bridge

- **Flexible language models.** Works with local OpenAI-compatible servers (LM Studio, Ollama, oMLX) as well as ChatGPT, Claude, and Gemini, with per-provider model and reasoning settings.
- **Local speech models on Apple Silicon.** Runs Qwen3-ASR (`0.6B` or `1.7B`) for speech recognition and either Kokoro (fast, six-language voices with phonetic lip-sync) or Fish Audio S2 Pro (expressive synthesis with optional voice cloning from `models/voices/`), with in-browser voice previews.
- **Speaker recognition and people memory.** Uses ECAPA-TDNN voiceprints to recognize who’s speaking and recall the notes you keep about them. Samples record through the robot’s microphone, and the bridge saves only the voiceprints in `people.sqlite`.
- **Persistent conversation memory.** Saves per-robot history in `memory.sqlite` across reconnects and bridge restarts, resumes if you return within five minutes, and summarizes older turns once a conversation grows long so replies stay quick.
- **Robot behavior and optional tools.** Adam can show emotions and go to sleep by default, and turn his head and gesture when the firmware supports it. Enable or disable camera photos and live web search independently.
- **Built-in web admin console.** Open `/admin` to monitor robot connection, battery, Wi-Fi, and live logs; edit prompts and inspect the assembled system prompt and tools; manage people and record voices; and tune servers, models, voices, speech bubbles, and tools live.

### The firmware

#### Saga patch v0.1

The first Saga firmware release introduced these features.

- **Faster, smoother movement.** Head motion steps up from a 120 ms loop to a steady 20 ms clock, plus a gentle nod for “yes” and a graceful head shake for “absolutely not.”
- **A new amber expression set.** Honey-amber eyes and animated lids let Adam grin, sulk, blink, and look away while he thinks.
- **Phonetic lip-sync.** Kokoro supplies its own phoneme timings. For English replies from Fish Audio, Charsiu Tiny matches the sounds to the generated audio. Ask Adam to say “banana” and watch his mouth form the word.
- **Steady speech while moving.** Audio stays ahead of motion and display work, so he can look around mid-joke and still land the punchline.
- **Low-battery attitude.** At 20%, 10%, and 5%, Adam pulls a sad face and asks for the charger with a frankly unnecessary remark.
- **Voice wake-up and steadier photos.** The bridge can give a spoken greeting on voice wake. The camera waits for head movement to settle before taking a photo.

#### Saga patch v0.2

Saga v0.2 builds on the first release. The current source also includes Adam’s standby and wake animations.

- **Reworked amber expressions.** Thinking glances up, Tired’s lids droop and recover, and Neutral glances to either side. A blink marks most changes of expression.
- **Sleep and wake.** Adam’s eyes close as soon as he enters standby. His face rises and falls gently, and he makes small head turns now and then. The “Zzz…” bubble appears only in power saving. On wake, the Tired face shows six dots (`......`) while the bridge connects.
- **Bridge discovery.** Adam finds a paired Mac with Bonjour and verifies it on wake. Both paired and manual connections retry after 5, 10, and 30 seconds.
- **Robot-local time.** The firmware shares the robot’s time zone so the bridge can be hosted anywhere.

To build and install Saga on your StackChan, follow the [firmware build guide](firmware/README.md).

## Set up StackChan Saga

![Adam turns toward a red origami crane on a lamp-lit workbench.](docs/banners/saga-firmware.webp)

### Chapter 1. Power up

On an Apple Silicon Mac with Homebrew, run this once. The bridge requires Python 3.13 or newer; these commands use Python 3.14 in a project virtual environment.

```sh
brew install uv opus ffmpeg
git clone https://github.com/edenofai/stackchen-saga-patch.git
cd stackchen-saga-patch
if [ ! -e .env ]; then
  (umask 077
   stackchan_token=$(openssl rand -hex 24) &&
   sed "s/^STACKCHAN_TOKEN=$/STACKCHAN_TOKEN=$stackchan_token/" .env.example > .env)
fi
uv sync --locked --python 3.14
```

The first sync installs Python if needed and downloads the locked dependencies, including the small spaCy English model Kokoro uses for pronunciation. If a package download times out, retry with `UV_HTTP_TIMEOUT=120 uv sync --locked --python 3.14`. Use the generated `STACKCHAN_TOKEN` in `.env` for both the console and the robot’s OTA URL.

### Chapter 2. Start the bridge

```sh
uv run --no-sync --env-file .env stackchan
```

The first start downloads missing speech weights to `models/` and warms them up before the [admin console](http://127.0.0.1:12800/admin) is available. Later starts reuse the weights; rerun the sync command above when dependencies change. [Qwen3-ASR weights](https://huggingface.co/mlx-community/Qwen3-ASR-0.6B-8bit) · [Kokoro weights](https://huggingface.co/mlx-community/Kokoro-82M-bf16) · [Fish Audio S2 Pro weights](https://huggingface.co/mlx-community/fish-audio-s2-pro-8bit) · [ECAPA-TDNN voice weights](https://huggingface.co/aufklarer/SpeechBrain-ECAPA-VoxCeleb-20M-MLX)

#### Supported language models

| Provider | Model source | API key in `.env` |
| --- | --- | --- |
| **Local** (default) | [LM Studio](https://lmstudio.ai/docs/developer/core/server), Ollama, oMLX, or another OpenAI-compatible server | `LLM_API_KEY` if required |
| **ChatGPT** | [OpenAI](https://developers.openai.com/api/reference/resources/models/methods/list/) | `OPENAI_API_KEY` |
| **Claude** | [Anthropic](https://platform.claude.com/docs/en/api/models/list) | `ANTHROPIC_API_KEY` |
| **Gemini** | [Google](https://ai.google.dev/api/models) | `GEMINI_API_KEY` |

1. Start your local server or add your cloud API key to `.env`. Restart the bridge after editing `.env`.
2. In the [console](#chapter-4-tune-adam), open **Settings → Language Model** and choose a provider. For **Local**, enter the **Base URL** (e.g. `http://127.0.0.1:11434/v1` for Ollama).
3. Choose a model with **tool calling** and, for camera questions, **vision**. Click **Save settings** to use it in the next conversation.

The console remembers your model and **Reasoning** level for each provider. For faster replies, try **Low** or **None** where available. If your local server rejects `reasoning_effort`, choose **Server default**.

> [!NOTE]
> Cloud providers receive conversation history, prompts including people’s notes, tool results, and any photos Adam takes. Microphone audio stays on your Mac.

#### Web search

Under **Settings → Tools → Web search**, enable search and choose DuckDuckGo or Tavily. DuckDuckGo works without a key. Tavily requires `TAVILY_API_KEY` in `.env`.

### Chapter 3. Make contact

Put the Mac and robot on the same trusted LAN. StackChan uses 2.4 GHz Wi-Fi. Allow incoming connections if macOS asks.

#### Pair once with Bonjour

1. Install [Saga firmware built from this checkout](firmware/README.md). On StackChan, open **Setup → AI.Agent → Pair bridge**.
2. In the [Mac console](http://127.0.0.1:12800/admin), sign in with `STACKCHAN_TOKEN`. Open **Home → Bridge pairing**, enter the code on the robot, and click **Pair**.
3. Tap **Confirm new pairing** on StackChan and exit Setup. Open **AI.AGENT** and tap Adam’s screen or say **“Hi StackChan”**. **Home** shows him as connected during a voice session.

Bonjour advertises `_stackchan._tcp.local.` on the bridge’s listening port (default `12800`). Adam verifies the bridge and searches again if its address changes. Existing manual setups with a matching token can discover the updated bridge automatically. **Forget** revokes a console pairing. Keep `bridge-pairings.json` private alongside `.env`.

#### Manual setup

For stock firmware, older releases, or networks that filter multicast, set the robot’s XiaoZhi **OTA URL** (`wifi` → `ota_url` in NVS) using your Mac’s LAN IPv4 address and the token from `.env`. On paired firmware, select **Pair bridge → Use manual URL**.

   ```text
   http://<MAC-LAN-IP>:12800/xiaozhi/ota/<STACKCHAN_TOKEN>
   ```

   Over USB, follow **Method A**’s manual steps. Back up NVS first because the sample CSV replaces the entire partition, including saved Wi-Fi settings. Use your device’s reported partition size, put the full URL above (including the token) in the `ota_url,data,string,...` row, and keep your backup to undo the change. [USB setup guide](https://github.com/rudyll/stackchan-ai-server#method-a--write-nvs-key-recommended) · [Espressif partition tool](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/partition-tables.html#partition-tool-parttool-py)

Open [**AI.AGENT**](https://docs.m5stack.com/en/StackChan#ai-agent) and tap the screen to connect.

### Chapter 4. Tune Adam

The bridge serves a console at `http://127.0.0.1:12800/admin` (printed at startup; use your Mac’s LAN IP from another device). Sign in with `STACKCHAN_TOKEN`, or open `/admin#token=<STACKCHAN_TOKEN>` to sign in directly.

- **Home** shows Adam’s connection, battery, Wi-Fi, and firmware alongside the bridge’s active models and log. It refreshes when you return to it and once a minute while visible, newest entries first, with a **Warnings and errors only** filter.

  ![StackChan Home showing example robot status, bridge configuration, and log entries.](docs/screenshots/console-home.webp)

- **Prompts** edits **Personality**, **Low battery**, and **Memory summary** (or edit the Markdown files in `prompts/` directly). Low-battery reminders trigger at 20%, 10%, and 5% while awake and apply to the next reminder; other edits apply from the next conversation. Under **Review**, select **Full system prompt** to inspect the read-only **System Prompt and Tools** preview. The bridge validates prompt files at startup and keeps the last valid text if a live edit breaks one. [Default personality prompt](prompts/personality.md)

  ![StackChan console with the Personality editor open and the Full system prompt option under Review.](docs/screenshots/console-prompts.webp)

- **Memory** lists the people Adam knows and adds their names and notes to the system prompt from the next conversation. Wake Adam, wait for his greeting, then press **Record** for each of the five sentences and read it aloud in any language. He stays quiet while recording, stops when you pause, and stores only the voiceprints in `people.sqlite`. Recording again replaces the old voiceprint on the first new sample.

- **Settings** edits `settings.json` (you can also edit it by hand with `settings.schema.json` in VS Code and restart). Saved settings apply from the next conversation; server address and speech model changes apply on restart.
  - **Speech:** Choose Qwen3-ASR (`0.6B` or `1.7B`) and either **Kokoro** ([voice catalog](https://huggingface.co/mlx-community/Kokoro-82M-bf16/blob/main/VOICES.md)) for per-language voices or **Fish Audio S2 Pro**. For Fish voice cloning, put a matching recording and UTF-8 transcript in `models/voices/` (such as `sample.wav` and `sample.txt`), reload Settings, and select it under **Voice**. Click **Test** beside any voice dropdown to preview a sample in the browser; the bridge unloads the active TTS model first so only one stays loaded in `mlx-audio`. You can also toggle the on-screen speech bubble here.
  - **Fish lip-sync:** The first start with Fish downloads [Charsiu Tiny English](https://huggingface.co/charsiu/en_w2v2_tiny_fc_10ms) (93 MB) into `models/`. It runs locally on MLX. For other languages or if alignment fails, the mouth follows the volume instead.
  - **Tools:** Switch **Take photo** and **Web search** on or off and choose DuckDuckGo or Tavily.

Secrets stay in `.env`. Set `STACKCHAN_SETTINGS` to load a settings file from another path. [Settings](settings.json) · [Prompts](prompts/)

## For contributors

The bridge connects M5Stack StackChan robots to the local voice pipeline. The model can use `speak()` to voice a specific line and `stay_quiet()` when speech is meant for someone else. [Bridge](src/stackchan/server.py) · [Voice pipeline](src/stackchan/local/) · [Device tools](src/stackchan/tools/) · [People](src/stackchan/memory.py) · [Console](src/stackchan/admin/) · [Firmware build notes](firmware/BUILD.md)

Run the bridge tests on an Apple Silicon Mac without a robot, models, or API credits:

```sh
uv run --locked python -m unittest discover -s tests -v
```

Test `stay_quiet()` and `speak()` end to end on macOS (requires the configured model server, `say`, and `ffmpeg`):

```sh
uv run --locked --env-file .env python tools/test_spoken_turns.py
```

Run the host tests after changing firmware. [Firmware test instructions](firmware/README.md#run-the-firmware-tests)

Before committing firmware changes, regenerate and verify the downloadable patch from the root of a full Git clone:

```sh
python3 tools/generate_saga_patch.py
python3 tools/generate_saga_patch.py --check
```

After changing the settings models in `src/stackchan/settings.py`, regenerate `settings.schema.json` with `uv run --locked python -m stackchan.settings`.

### Benchmark the camera with microphone audio

The optional test build records JPEGs without the shutter sound, head pause or LCD preview. It leaves Adam’s face on screen. The normal photo tool is unchanged.

1. For a fresh [firmware build](firmware/README.md), add `CONFIG_STACKCHAN_CAMERA_BENCHMARK=y` to `firmware/sdkconfig.defaults.local`. For an existing build, enable **StackChan Server → Enable the local AI.AGENT camera benchmark** in `idf.py menuconfig`. Build, verify and install that test image. The benchmark is off by default.
2. Stop the regular bridge so the recorder can use its port. Run the following from the project root, then tap **AI.AGENT** on the paired robot when the recorder says it’s ready. The first authenticated robot to connect supplies the camera and microphone. Only record with everyone’s consent.

   ```sh
   uv run --no-sync --env-file .env python tools/record_stackchan.py --seconds 10 --fps 2
   ```

3. Check the MP4 and JSON in `recordings/`. At 2 fps, look for 20 frames in 10 seconds, gaps close to 0.5 s and about 10 seconds of mic audio. Repeat with `--fps 0` to measure throughput without a pacing delay. Restart the regular bridge when done.

The recorder uses a dedicated command and upload route, independent of the conversation’s **Take photo** setting. It runs locally without speech or language models. The MP4 holds each image until the next device timestamp. Its 25 fps playback rate includes repeats. Audio alignment is approximate because the bridge estimates mic timing from arriving packets. The JSON counts received JPEGs and reports microphone coverage before silence padding.
