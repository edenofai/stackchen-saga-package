# The Saga Package

![StackChan, The Local Agent Saga. A smiling robot towers over a keycap city at sunset.](docs/banners/pocket-kaiju-hero.webp)

**Saga package** brings "Adam" to the M5Stack StackChan running 1.6.2: custom firmware, a local AI bridge for **AI.AGENT**, and a web admin console.

Choose [ChatGPT, Claude, Gemini, or a local model](#supported-language-models) for conversation. Speech recognition, speech synthesis, speaker recognition, and SQLite memory run on your Mac.

[Meet Adam](#the-stackchan-saga) · [Power up](#chapter-1-power-up) · [Start the bridge](#chapter-2-start-the-bridge) · [Connect the robot](#chapter-3-make-contact) · [Tune Adam](#chapter-4-tune-adam) · [For contributors](#for-contributors)

## The StackChan Saga

https://github.com/user-attachments/assets/c5fd40ac-f995-4e3a-86d6-fa417f49aeea

The firmware handles Adam’s face and movements. The bridge on your computer handles the conversation.

### The bridge

- **Flexible language models.** Local OpenAI-compatible servers (LM Studio, Ollama), ChatGPT, Claude, and Gemini, each with its own model and reasoning settings.
- **Local speech on Apple Silicon.** Qwen3-ASR (`0.6B` or `1.7B`) listens. Kokoro (fast, six languages) or Fish Audio S2 Pro (expressive, with optional voice cloning from `models/voices/`) speaks, with in-browser voice previews. Kokoro supplies its own lip-sync timings; for English Fish Audio replies, Charsiu Tiny matches the mouth to the generated audio.
- **Speaker recognition and people memory.** ECAPA-TDNN voiceprints tell Adam who is speaking and recall your notes about them. Samples record through the robot’s microphone, and only the voiceprints are saved, in `people.sqlite`.
- **Persistent conversation memory.** Per-robot history in `memory.sqlite` survives reconnects and restarts, resumes if you return within five minutes, and older turns are summarized as a conversation grows so replies stay quick.
- **Web admin console.** `/admin` shows robot connection, battery, Wi-Fi, and live logs; edits prompts and previews the assembled system prompt and tools; manages people and voices; and tunes servers, models, voices, speech bubbles, and tools live.

#### Robot behavior and optional tools

Adam speaks, shows emotions, and goes to sleep by default. Head turns, gestures, and drawings need firmware support, and older robots keep working without what their firmware doesn’t offer. Switch drawings, camera photos, and web search on or off under **Settings → Tools**.

| Tool | Adam uses it to | Requires |
| --- | --- | --- |
| `speak`, `stay_quiet` | Reply aloud, or stay silent when nobody is talking to him | Always on |
| `express` | Show `neutral`, `happy`, `angry`, `sad`, `tired` or `doubtful` on his face, and nod or shake his head | Always on. Gestures need firmware with `self.robot.nod` and `self.robot.shake_head` |
| `sleep` | Say goodbye and go to sleep when you ask | Always on |
| `turn_head` | Look at an exact yaw and pitch | Firmware with `self.robot.set_head_angles` |
| `show` | Draw a diagram, chart, or animation on his screen | **Show** on, and firmware with `self.screen.show` |
| `take_photo` | Look through his camera and answer from what he sees | **Take photo** on, a camera, and a vision model |
| `search_web` | Look up current public facts and name the source | **Web search** on ([setup](#web-search)) |

**Drawings.** Try “Draw the solar system and explain it” or “Show me a bar chart of 3, 8 and 5 without speaking.” Adam may also draw on his own to explain an answer. A drawing replaces his face for 10 seconds by default. Tap it to dismiss it without interrupting speech. A new drawing replaces the previous one, and animations refresh at up to 15 FPS while he speaks.

The Mac compiles each short Lua drawing in a separate, restricted process with memory, time, and instruction limits, and sends only drawing commands to the robot. The [drawing API](src/stackchan/tools/show.py) offers rectangles, circles, rings, lines, short labels, and native LVGL animations (`lv.anim`, `lv.orbit`) on a black 320 × 240 screen. Drawings are clipped at the screen edges. Labels accept printable ASCII, the degree sign (°), and the bullet (•).

### The firmware

Saga targets M5Stack StackChan firmware 1.6.2. To build and install it, follow the [firmware build guide](firmware/README.md).

#### Saga patch v0.1

The first Saga firmware release introduced these features.

- **Faster, smoother movement.** Head motion steps up from a 120 ms loop to a steady 20 ms clock, plus a gentle nod for “yes” and a graceful head shake for “absolutely not.”
- **A new amber expression set.** Honey-amber eyes and animated lids let Adam grin, sulk, blink, and look away while he thinks.
- **Phonetic lip-sync.** Adam’s mouth follows the timing of speech sounds. Ask him to say “banana” and watch his mouth form the word.
- **Steady speech while moving.** Audio stays ahead of motion and display work, so he can look around mid-joke and still land the punchline.
- **Low-battery attitude.** At 20%, 10%, and 5%, Adam pulls a sad face and asks for the charger with a frankly unnecessary remark.
- **Voice wake-up and steadier photos.** The bridge can give a spoken greeting on voice wake. The camera waits for head movement to settle before taking a photo.

#### Saga patch v0.2

- **Reworked amber expressions.** Sleep, thinking glances up, Tired’s lids droop and recover, and Neutral glances to either side. Adam is more alive.
- **Automatic bridge detection and connection.** Pair Adam with your Mac once, and he finds and connects to the bridge when he wakes. If your Mac’s IP address changes, he finds the new address with Bonjour. Paired and manual connections both retry after 5, 10, and 30 seconds. [Pairing instructions](#pair-once-with-bonjour)
- **Robot-local time.** The firmware shares the robot’s time zone so the bridge can be hosted anywhere.
- **Animated drawings.** Adam can draw shapes and labels and animate them with native LVGL animations (`lv.anim`, `lv.orbit`) that keep running at up to 15 FPS while he talks. Tapping a drawing dismisses it without interrupting speech. [Drawing details](#robot-behavior-and-optional-tools)

## Set up StackChan Saga

![Adam turns toward a red origami crane on a lamp-lit workbench.](docs/banners/saga-firmware.webp)

### Chapter 1. Power up

On an Apple Silicon Mac with Homebrew, run this once. The bridge requires Python 3.14 in a project virtual environment.

```sh
brew install uv opus ffmpeg
git clone https://github.com/edenofai/stackchen-saga-package.git
cd stackchen-saga-package
if [ ! -e .env ]; then
  (umask 077
   stackchan_token=$(openssl rand -hex 24) &&
   sed "s/^STACKCHAN_TOKEN=$/STACKCHAN_TOKEN=$stackchan_token/" .env.example > .env)
fi
uv sync --locked --python 3.14
```

The first sync installs Python if needed and downloads the locked dependencies, including the small spaCy English model Kokoro uses for pronunciation. If a download times out, retry with `UV_HTTP_TIMEOUT=120 uv sync --locked --python 3.14`. The generated `STACKCHAN_TOKEN` in `.env` signs you in to the console and goes in the robot’s OTA URL.

### Chapter 2. Start the bridge

```sh
uv run --no-sync --env-file .env stackchan
```

The first start downloads missing speech weights to `models/` and warms them up before the [admin console](http://127.0.0.1:12800/admin) is available. With Fish Audio selected, that includes the 93 MB Charsiu Tiny English model. Later starts reuse the weights. Rerun the sync command when dependencies change.

<details>
<summary>Model weights</summary>

- [Qwen3-ASR](https://huggingface.co/mlx-community/Qwen3-ASR-0.6B-8bit)
- [Kokoro](https://huggingface.co/mlx-community/Kokoro-82M-bf16)
- [Fish Audio S2 Pro](https://huggingface.co/mlx-community/fish-audio-s2-pro-8bit)
- [Charsiu Tiny English](https://huggingface.co/charsiu/en_w2v2_tiny_fc_10ms)
- [ECAPA-TDNN voice](https://huggingface.co/aufklarer/SpeechBrain-ECAPA-VoxCeleb-20M-MLX)

</details>

#### Supported language models

| Provider | Model source | API key in `.env` |
| --- | --- | --- |
| **Local** (default) | [LM Studio](https://lmstudio.ai/docs/developer/core/server), Ollama, oMLX, or another OpenAI-compatible server | `LLM_API_KEY` if required |
| **ChatGPT** | [OpenAI](https://developers.openai.com/api/reference/resources/models/methods/list/) | `OPENAI_API_KEY` |
| **Claude** | [Anthropic](https://platform.claude.com/docs/en/api/models/list) | `ANTHROPIC_API_KEY` |
| **Gemini** | [Google](https://ai.google.dev/api/models) | `GEMINI_API_KEY` |

1. Start your local server or add your cloud API key to `.env`, then restart the bridge.
2. In the [console](#chapter-4-tune-adam), open **Settings → Language Model** and choose a provider. For **Local**, enter the **Base URL** (for example `http://127.0.0.1:11434/v1` for Ollama).
3. Choose a model with **tool calling** (and **vision** for camera questions), then click **Save settings**. It applies from the next conversation.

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

Bonjour advertises `_stackchan._tcp.local.` on the bridge’s port (default `12800`), so Adam can verify the bridge and find it again if its address changes. Manual setups with a matching token pick up the new address automatically. **Forget** revokes a console pairing. Keep `bridge-pairings.json` private, like `.env`.

#### Manual setup

For stock firmware, older releases, or networks that filter multicast, set the robot’s XiaoZhi **OTA URL** (`wifi` → `ota_url` in NVS) using your Mac’s LAN IPv4 address and the token from `.env`. On paired firmware, select **Pair bridge → Use manual URL**.

```text
http://<MAC-LAN-IP>:12800/xiaozhi/ota/<STACKCHAN_TOKEN>
```

Over USB, follow **Method A** in the [USB setup guide](https://github.com/rudyll/stackchan-ai-server#method-a--write-nvs-key-recommended). Back up NVS first, because the sample CSV replaces the entire partition, including saved Wi-Fi settings. Use your device’s reported partition size, put the full URL above (including the token) in the `ota_url,data,string,...` row, and keep the backup to undo the change. [Espressif partition tool](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/partition-tables.html#partition-tool-parttool-py)

Then open [**AI.AGENT**](https://docs.m5stack.com/en/StackChan#ai-agent) and tap the screen to connect. Adam listens for the wake phrase only in standby. During a conversation, wait for him to finish or tap his face to interrupt.

### Chapter 4. Tune Adam

The bridge serves a console at `http://127.0.0.1:12800/admin` (printed at startup; use your Mac’s LAN IP from another device). Sign in with `STACKCHAN_TOKEN`, or open `/admin#token=<STACKCHAN_TOKEN>` to sign in directly.

- **Home** shows Adam’s connection, battery, Wi-Fi, and firmware alongside the bridge’s active models and log (newest first, with a **Warnings and errors only** filter). It refreshes when you return to it and once a minute while visible.

  ![StackChan Home showing example robot status, bridge configuration, and log entries.](docs/screenshots/console-home.webp)

- **Prompts** edits **Personality**, **Low battery**, and **Memory summary** (or edit the Markdown files in `prompts/` directly). Low-battery reminders trigger at 20%, 10%, and 5% while awake and apply to the next reminder. Other edits apply from the next conversation. **Review → Full system prompt** previews the assembled system prompt and tools, read-only. The bridge validates prompt files at startup and keeps the last valid text if a live edit breaks one. [Default personality prompt](prompts/personality.md)

  ![StackChan console with the Personality editor open and the Full system prompt option under Review.](docs/screenshots/console-prompts.webp)

- **Memory** lists the people Adam knows, and their names and notes join the system prompt from the next conversation. To add a voice, wake Adam, wait for his greeting, then press **Record** for each of the five sentences and read it aloud in any language. He stays quiet while recording and stops when you pause. Only the voiceprints are stored, in `people.sqlite`, and recording again replaces the old voiceprint on the first new sample.

- **Settings** edits `settings.json` (or edit it by hand with `settings.schema.json` in VS Code, then restart). Saved settings apply from the next conversation. Server address and speech model changes apply on restart.
  - **Speech:** Choose Qwen3-ASR (`0.6B` or `1.7B`) and either **Kokoro** ([voice catalog](https://huggingface.co/mlx-community/Kokoro-82M-bf16/blob/main/VOICES.md)) for per-language voices or **Fish Audio S2 Pro**. For Fish voice cloning, put a matching recording and UTF-8 transcript in `models/voices/` (such as `sample.wav` and `sample.txt`), reload Settings, and select it under **Voice**. Click **Test** beside any voice dropdown to preview it in the browser. The bridge unloads the active TTS model first so only one stays loaded in `mlx-audio`. You can also toggle the on-screen speech bubble here.
  - **Fish lip-sync:** The bridge loads Charsiu Tiny automatically when it starts with Fish Audio selected. It smooths brief dips between mouth shapes during English speech. Adam’s mouth follows speech volume for other languages, or if Charsiu can’t load or align the audio.
  - **Tools:** Switch **Show**, **Take photo**, and **Web search** on or off and choose DuckDuckGo or Tavily.

Secrets stay in `.env`. Set `STACKCHAN_SETTINGS` to load a settings file from another path. [Settings](settings.json) · [Prompts](prompts/)

## For contributors

The bridge connects M5Stack StackChan robots to the local voice pipeline. [Bridge](src/stackchan/server.py) · [Voice pipeline](src/stackchan/local/) · [Device tools](src/stackchan/tools/) · [People](src/stackchan/memory.py) · [Console](src/stackchan/admin/) · [Firmware build notes](firmware/BUILD.md)

Run the bridge tests:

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
