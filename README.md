# StackChan Saga Package

![StackChan, The Local Agent Saga. A smiling robot towers over a keycap city at sunset.](docs/banners/pocket-kaiju-hero.webp)

**StackChan Saga** brings "Adam" to the M5Stack StackChan running 1.6.2. The package includes custom firmware, a local or Realtime AI bridge for **AI.AGENT**, and a web admin console.

The bridge runs Qwen3-ASR, Kokoro TTS, speaker recognition, and SQLite memory locally alongside any OpenAI-compatible model server such as LM Studio, Ollama, or oMLX — or pass `--realtime` to stream the conversation directly through OpenAI Realtime.

[Meet Adam](#the-stackchan-saga) · [Power up](#chapter-1-power-up) · [Choose a voice](#chapter-2-choose-a-voice) · [Connect the robot](#chapter-3-make-contact) · [Try a scene](#chapter-4-try-a-scene) · [Tune Adam](#chapter-5-tune-adam) · [For contributors](#for-contributors)

## The StackChan Saga

https://github.com/user-attachments/assets/76682e56-db35-48f5-949a-95ec7cb754d5

The firmware handles Adam’s face and movements. The bridge on your computer handles the conversation.

### The bridge

- **Local on Apple Silicon, or OpenAI Realtime.** Runs Qwen3-ASR, Kokoro TTS (with per-language voices across six languages), and any OpenAI-compatible servers.
- **Speaker recognition and people memory.** In Local mode, the bridge uses ECAPA-TDNN voiceprints to help Adam recognize who’s speaking and recall the notes you keep about them. He records samples through the robot’s microphone, and the bridge saves only the voiceprints.
- **Persistent conversation memory.** Local mode saves per-robot history in `memory.sqlite` across reconnects and bridge restarts, resumes if you return within five minutes, and summarizes older turns once a conversation grows long so replies stay quick.
- **Vision, web search, and robot tools.** Both modes share toggleable tools for on-demand in-memory camera photos, live web search, head turns, gestures, and sleep, which says goodbye, re-centers the head, and closes the session.
- **Built-in web admin console.** Open `/admin` to monitor robot connection, battery, Wi-Fi, and live logs; edit prompts and inspect the assembled system prompt and tools; manage people and record voices; and tune servers, models, voices, speech bubbles, and tools live.

### The firmware

#### Saga patch v0.1

The first Saga firmware release introduced these features.

- **Faster, smoother movement.** Head motion steps up from a 120 ms loop to a steady 20 ms clock, plus a gentle nod for “yes” and a graceful head shake for “absolutely not.”
- **A new amber expression set.** Honey-amber eyes and animated lids let Adam grin, sulk, blink, and look away while he thinks.
- **Phonetic lip-sync.** In Local mode, Kokoro phoneme timing drives the mouth shapes on the screen. Ask Adam to say “banana” and watch his mouth form the word.
- **Steady speech while moving.** Audio stays ahead of motion and display work, so he can look around mid-joke and still land the punchline.
- **Low-battery attitude.** At 20%, 10%, and 5%, Adam pulls a sad face and asks for the charger with a frankly unnecessary remark.
- **Voice wake-up and steadier photos.** The bridge can give a spoken greeting on voice wake. The camera waits for head movement to settle before taking a photo.

#### Saga patch v0.2

Saga v0.2 builds on the first release. The current source also includes Adam’s standby and wake animations.

- **Reworked amber expressions.** Thinking glances up, Tired’s lids droop and recover, and Neutral glances to either side. A blink marks most changes of expression.
- **Sleep and wake.** Adam’s eyes close as soon as he enters standby. His face rises and falls gently, and he makes small head turns now and then. The “Zzz…” bubble appears only in power saving. On wake, the Tired face shows six dots (`......`) while the bridge connects.
- **Bridge retries.** If the bridge is unreachable at startup or when opening a voice session, the robot retries after waits of 5, 10, and 30 seconds.
- **Robot-local time.** The firmware shares the robot’s time zone so the bridge can be hosted anywhere.

To build and install Saga on your StackChan, follow the [firmware build guide](firmware/README.md).

## Set up StackChan Saga

![Adam turns toward a red origami crane on a lamp-lit workbench.](docs/banners/saga-firmware.webp)

### Chapter 1. Power up

You’ll need an Apple Silicon Mac, Python 3.13 or newer, `uv`, native Opus, and `ffmpeg`. On a fresh checkout, copy the example environment file into `.env`.

```sh
brew install uv opus ffmpeg
git clone https://github.com/edenofai/stackchen-saga-patch.git
cd stackchen-saga-patch
cp .env.example .env
```

Generate a shared token with `openssl rand -hex 24` and paste it as `STACKCHAN_TOKEN` in `.env`. The same token goes in the robot’s connection URL. [Example environment file](.env.example)

### Chapter 2. Choose a voice

Run one bridge at a time. Stop the running bridge before switching modes.

#### Local (default)

Qwen3-ASR transcribes what Adam hears, an OpenAI-compatible server handles reasoning and vision, Kokoro voices his replies, and ECAPA-TDNN recognizes enrolled voices. Run the model server on your Mac (such as LM Studio, Ollama, or oMLX) to keep audio, photos, and reasoning local.

```sh
uv run --locked --env-file .env stackchan
```

The first start downloads any missing speech models to `models/` and warms them up. [Qwen3-ASR weights](https://huggingface.co/mlx-community/Qwen3-ASR-0.6B-8bit) · [Kokoro weights](https://huggingface.co/mlx-community/Kokoro-82M-bf16) · [ECAPA-TDNN voice weights](https://huggingface.co/aufklarer/SpeechBrain-ECAPA-VoxCeleb-20M-MLX)

Open **Settings → Local agent** in the [console](#chapter-5-tune-adam) to point the bridge at your model server.

- **Base URL & Model:** Start your server and enter its OpenAI-compatible `/v1` address — for example, `http://127.0.0.1:1234/v1` for LM Studio (from its **Developer** tab) or `http://127.0.0.1:11434/v1` for Ollama. **Model** lists what the server exposes; pick one with tool use, plus vision for camera questions. If the server needs an API key, set `LLM_API_KEY` in `.env`. [LM Studio server guide](https://lmstudio.ai/docs/developer/core/server)
- **Reasoning:** Controls how much the model thinks before replying. `low` (default) reliably triggers tools like nodding for about 2 s extra per reply; `none` is fastest but often only says it nodded; choose `not supported` if the server or model rejects `reasoning_effort`.
- **Web search:** Uses DuckDuckGo out of the box (no API key needed). Set `TAVILY_API_KEY` in `.env` to enable Tavily.

#### OpenAI Realtime

Pass `--realtime` to stream audio and requested photos to `gpt-realtime-2.1` (with OpenAI Responses web search). Set `OPENAI_API_KEY` in `.env` first. **Settings → OpenAI Realtime** lets you switch between `gpt-realtime-2.1`, `gpt-realtime-2.1-mini`, and `gpt-realtime-2`. [OpenAI model docs](https://developers.openai.com/api/docs/models/gpt-realtime-2.1)

```sh
uv run --locked --env-file .env stackchan --realtime
```

### Chapter 3. Make contact

1. Put the Mac and robot on the same trusted LAN. StackChan uses 2.4 GHz Wi-Fi, and the bridge listens for HTTP and WebSocket connections on TCP port `12800` (`server.port` in `settings.json`). Allow incoming connections if macOS asks.

2. Set the robot’s XiaoZhi **OTA URL** (`wifi` → `ota_url` in NVS) using your Mac’s LAN IPv4 address and the token from `.env`. [XiaoZhi firmware lookup](https://github.com/78/xiaozhi-esp32/blob/v2.5.2/main/ota.cc#L51)

   ```text
   http://<MAC-LAN-IP>:12800/xiaozhi/ota/<STACKCHAN_TOKEN>
   ```

   Over USB, follow **Method A**’s manual steps. Back up NVS first because the sample CSV replaces the entire partition, including saved Wi-Fi settings. Use your device’s reported partition size, put the full URL above (including the token) in the `ota_url,data,string,...` row, and keep your backup to undo the change. [USB setup guide](https://github.com/rudyll/stackchan-ai-server#method-a--write-nvs-key-recommended) · [Espressif partition tool](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/partition-tables.html#partition-tool-parttool-py)

3. Install the Saga firmware for Adam’s expressions, lip-sync, and movements. His experimental wake phrase also requires a separate assets image. Stock firmware still works with the bridge for voice conversations. [Firmware build guide](firmware/README.md) · [“Hi Adam” setup](#experimental-hi-adam-wake-phrase)

4. Reconnect Wi-Fi if needed and open **AI.AGENT**. Tap Adam’s screen or say **“Hi Adam”** if you installed the wake assets. With factory assets, say **“Hi StackChan”**. Look for the connected robot on the console’s **Home** page. [Console](#chapter-5-tune-adam) · [M5Stack AI.AGENT guide](https://docs.m5stack.com/en/StackChan#ai-agent)

### Chapter 4. Try a scene

While Adam is listening, he stays quiet when you speak to someone else. Say “Adam” when it’s unclear who you’re talking to. A follow-up can be as short as “Shanghai” after he asks which city. Sometimes a silent nod is all he needs to reply.

| Say | What happens |
| --- | --- |
| “Hi Adam” | Adam wakes when the experimental assets are installed. His tired face shows `......` while he connects. Tap the screen to wake him without a greeting. |
| “Smile, look left, and say hello.” | He changes expression, turns his head, and speaks. |
| “Nod.” | He tilts his head 8° and back twice and can keep talking while he moves. |
| “Shake your head.” | He turns his head up to 8° to each side twice, then returns to his starting angle. |
| “What am I holding?” | He takes one photo for the active model. The bridge keeps the JPEG in memory only. |
| “What’s the weather in New York?” | He asks for a moment, checks the web, and names a source. |
| “Good night, Adam.” | He says goodbye, faces forward, and closes the session. Two minutes of silence also ends the session. |

- **Voice by language.** In Local mode, choose which Kokoro voice Adam uses for each language under **Settings → Voice by language**. [Kokoro voice catalog](https://huggingface.co/mlx-community/Kokoro-82M-bf16/blob/main/VOICES.md)
- **Low-battery reminders.** While Adam is awake in **AI.AGENT**, he pulls a sad face at **20%, 10%, and 5%**, and the bridge voices a fresh complaint about the charge level. If he wakes at 8%, he warns once at 8% and saves the last warning for 5%. Plugging in resets the warnings. He waits for a gap in conversation and can speak with the mic closed. With the bridge offline, he still shows the sad face and sleeps on schedule. Edit **Low battery** on the console’s **Prompts** page to change the delivery.
- **Conversation memory.** In Local mode, `memory.sqlite` stores conversation history per robot. Reconnect within five minutes to resume the conversation; after five minutes disconnected, the bridge starts a fresh one while keeping earlier history in SQLite.
- **Speaker recognition.** Add people and record their voices on the console’s **Memory** page. In Local mode, speech reaches the model as `Heard from Jeffrey: …` on a clear match, `Heard from someone who sounds like Jeffrey: …` on a likely match, and `Heard: …` otherwise (including replies too short to judge). Recognition is a convenience, not a lock: a recording of someone’s voice passes. `people.sqlite` keeps each person’s name, notes, and voiceprint, and never the audio.

### Chapter 5. Tune Adam

The bridge serves a console at `http://127.0.0.1:12800/admin` (printed at startup; use your Mac’s LAN IP from another device). Sign in with `STACKCHAN_TOKEN`, or open `/admin#token=<STACKCHAN_TOKEN>` to sign in directly.

- **Home** shows Adam’s connection, battery, Wi-Fi, and firmware alongside the bridge’s active models and log. It refreshes when you return to it and once a minute while visible, newest entries first, with a **Warnings and errors only** filter.

  ![StackChan Home showing example robot status, bridge configuration, and log entries.](docs/screenshots/console-home.webp)

- **Prompts** edits **Personality** and **Low battery** for both modes and **Memory summary** for Local mode. The default personality names the robot Adam. You can also edit the Markdown files in `prompts/` directly. Low-battery edits apply to the next reminder. Other edits apply from the next conversation. Under **Review**, select **Full system prompt** to inspect the read-only **System Prompt and Tools** preview for **Local** or **Realtime**, with or without web search. Tool instructions live in code. The bridge validates prompt files at startup and keeps the last valid text if a live edit breaks one. [Default personality prompt](prompts/personality.md)

  ![StackChan console with the Personality editor open and the Full system prompt option under Review.](docs/screenshots/console-prompts.webp)

- **Memory** lists the people Adam knows. Local mode adds each person’s name and notes to the system prompt from the next conversation. Wake Adam, wait for his greeting, then press **Record** for each of the five sentences and read it aloud in any language. He stays quiet while his microphone records. Each sample stops when you pause and shows how many seconds of speech it captured. You can retry or skip a sentence that fails. The first new sample replaces the old voiceprint when you record again. In Realtime mode, you can edit people’s names and notes. Voice recording and recognition are available in Local mode.

- **Settings** edits `settings.json`: the server address, Local model server URL, models, per-language voices, reasoning effort, **Web search** (DuckDuckGo by default; Tavily requires `TAVILY_API_KEY` in `.env` and is disabled without it), **Show speech bubble** under **Local speech** (off by default), and individual **Tools** toggles. Robot timings and head limits stay in code. Saved settings apply from the next conversation; server address and speech model changes apply on restart. You can also edit `settings.json` by hand (VS Code shows field descriptions from `settings.schema.json`) and restart the bridge.

Secrets stay in `.env`. Set `STACKCHAN_SETTINGS` to load a settings file from another path. [Settings](settings.json) · [Prompts](prompts/)

## Experimental “Hi Adam” wake phrase

Adam’s wake phrase needs the Saga firmware built from this checkout and a compatible assets image. The updated firmware uses voice activity detection and a separate worker for short English MultiNet commands. The original Saga v0.2 app couldn’t keep up with continuous MultiNet processing, so keep the original “Hi StackChan” WakeNet assets on that app. [Firmware build guide](firmware/README.md)

To prepare a test image from a saved StackChan assets partition, run `python3 tools/build_hi_adam.py --base-assets /path/to/original/assets.bin` with Python 3.11 or newer. This downloads the pinned ESP-SR archive on the first run, preserves the display files, and writes `firmware/build/hi-adam-assets.bin`. The default threshold is 20. Higher values reduce sensitivity. The builder never writes to the robot.

For hardware testing, install the verified test app first. The `assets` command in [robot_ota.py](tools/robot_ota.py) checks for the speech gate before accepting MultiNet assets. Keep the original backup for rollback. Restore the original assets before reverting the app.

Open **AI.AGENT** and wait for `Activation done` and `MultiNet speech gate enabled` in the USB log. Say **“Hi Adam”** and pause. Look for `Wake word detected: Hi Adam`. Adam’s eyes open when he starts listening after either a voice wake or a tap. The bridge handles the spoken greeting.

## For contributors

The bridge connects M5Stack StackChan robots to the Local and Realtime backends. Both share the same device tools and `stay_quiet()`, which keeps the robot silent when speech is meant for someone else. Local offers `speak()` and Realtime speaks natively. [Bridge](src/stackchan/server.py) · [Local](src/stackchan/local/) · [Realtime](src/stackchan/realtime/) · [Device tools](src/stackchan/tools/) · [People](src/stackchan/memory.py) · [Console](src/stackchan/admin/) · [Firmware build notes](firmware/BUILD.md)

Run the bridge tests on an Apple Silicon Mac without a robot, models, or API credits:

```sh
uv run --locked python -m unittest discover -s tests -v
```

Test `stay_quiet()` and `speak()` end to end on macOS (requires the configured Local model server, `say`, and `ffmpeg`):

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
