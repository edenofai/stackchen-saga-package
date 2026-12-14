# StackChan Saga Patch

![StackChan, The Local Agent Saga. A smiling robot towers over a keycap city at sunset.](docs/banners/pocket-kaiju-hero.webp)

**StackChan Saga** upgrades M5Stack StackChan 1.6.2 with custom ESP32-S3 firmware, a local or Realtime AI bridge for **AI.AGENT**, and a built-in web admin console.

On Apple Silicon, the bridge runs Qwen3-ASR, Kokoro TTS, speaker recognition, and SQLite memory locally alongside any OpenAI-compatible model server such as LM Studio, Ollama, or oMLX — or pass `--realtime` to stream the conversation directly through OpenAI Realtime.

[Meet Saga](#meet-stackchan-saga) · [Power up](#chapter-1-power-up) · [Choose a voice](#chapter-2-choose-a-voice) · [Connect the robot](#chapter-3-make-contact) · [Try a scene](#chapter-4-try-a-scene) · [Tune StackChan](#chapter-5-tune-stackchan) · [For contributors](#for-contributors)

## Meet StackChan Saga

[![Mike wakes Adam, shows him a red paper crane, and asks him to look up what it means.](docs/stackchan-saga-intro.webp)](docs/stackchan-saga-intro.mp4?raw=true)

[Download the narrated demo with music (MP4, 1 min 6 sec)](docs/stackchan-saga-intro.mp4?raw=true) · [Try the experimental “Hi Adam” wake phrase](#experimental-hi-adam-wake-phrase)

Saga works in two halves: the **bridge** on your Mac (which also works with stock StackChan firmware for voice conversations) and the **Saga firmware** on the robot.

### Driven by the bridge

- **Local on Apple Silicon, or OpenAI Realtime.** Runs Qwen3-ASR, Kokoro TTS (with per-language voices across six languages), and any OpenAI-compatible servers.
- **Speaker recognition and people memory.** In Local mode, on-device ECAPA-TDNN voiceprints let StackChan tell who is speaking and pair their voice with notes you keep in the console. Voices are recorded through StackChan’s own mic, and only voiceprints (never audio) are stored.
- **Persistent conversation memory.** Local mode saves per-robot history in `memory.sqlite` across reconnects and bridge restarts, resumes if you return within five minutes, and summarizes older turns once a conversation grows long so replies stay quick.
- **Vision, web search, and robot tools.** Both modes share toggleable tools for on-demand in-memory camera photos, live web search, head turns, gestures, and sleep, which says goodbye, re-centers the head, and closes the session.
- **Built-in web admin console.** Open `/admin` to monitor robot connection, battery, Wi-Fi, and live logs; edit prompts and inspect the assembled system prompt and tools; manage people and record voices; and tune servers, models, voices, speech bubbles, and tools live.

### Driven by the firmware

#### Saga patch v0.1

The first Saga firmware release introduced these features.

- **Faster, smoother movement.** Head motion steps up from a 120 ms loop to a steady 20 ms clock, plus a gentle nod for “yes” and a graceful head shake for “absolutely not.”
- **A new amber expression set.** Custom honey-amber eyes and animated lids let StackChan grin, sulk, blink naturally, and glance away when you give it something to think about.
- **Phonetic lip-sync.** In Local mode, Kokoro phoneme timing drives real mouth shapes on the screen. Ask StackChan to say “banana” and watch its little mouth form the word.
- **Steady speech while moving.** Audio stays ahead of motion and display work, so StackChan can look around mid-joke and still land the punchline.
- **Low-battery attitude.** At 20%, 10%, and 5%, StackChan pulls a sad face and asks for the charger with a frankly unnecessary remark.
- **Voice wake-up and steadier photos.** Say “Hi, StackChan.” for a spoken greeting instead of a chime, and ask what you’re holding for a vibration-settled camera shot.

#### Saga patch v0.2

The current patch includes all v0.1 features and adds the changes below.

- **Reworked amber expressions.** The eyes blink between expressions. Thinking glances up, Tired’s lids droop and recover, and idle glances belong to Neutral.
- **Bridge retries.** If the bridge is unreachable at startup or when opening a voice session, StackChan retries after waits of 5, 10, and 30 seconds.
- **Robot-local time.** The firmware shares the robot’s time zone so the bridge can be hosted anywhere.

To build and install Saga on your StackChan, follow the [firmware build guide](firmware/README.md) (or see the [technical notes](docs/saga-patch.md)).

## Set up StackChan Saga

![StackChan turns toward a red origami crane on a lamp-lit workbench.](docs/banners/saga-firmware.webp)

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

Qwen3-ASR listens, any OpenAI-compatible server handles reasoning and vision, Kokoro speaks, and ECAPA-TDNN recognizes enrolled voices. Run the model server on your Mac (such as LM Studio, Ollama, or oMLX) to keep audio, photos, and reasoning local.

```sh
uv run --locked --env-file .env stackchan
```

The first start downloads any missing speech models to `models/` and warms them up. [Qwen3-ASR weights](https://huggingface.co/mlx-community/Qwen3-ASR-0.6B-8bit) · [Kokoro weights](https://huggingface.co/mlx-community/Kokoro-82M-bf16) · [ECAPA-TDNN voice weights](https://huggingface.co/aufklarer/SpeechBrain-ECAPA-VoxCeleb-20M-MLX)

Then open **Settings → Local agent** in the [console](#chapter-5-tune-stackchan) to point the bridge at your model server:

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

3. Install the Saga firmware using the [firmware build guide](firmware/README.md) to unlock the on-robot features above (amber expressions, phonetic lip-sync, nods and shakes, voice wake-up greeting, low-battery reminders, steadier photos, and retries). Stock firmware still works for voice conversations.

4. Reconnect Wi-Fi if needed, open **AI.AGENT**, then tap the screen or say **“Hi, StackChan.”** StackChan appears as connected on the [console](#chapter-5-tune-stackchan)’s **Home** page. [M5Stack wake-up guide](https://docs.m5stack.com/en/StackChan#ai-agent)

### Chapter 4. Try a scene

While listening automatically, StackChan stays quiet when you speak to other people and keeps listening. Address it by name when the addressee is unclear. Follow-up answers can be as short as “Shanghai” after it asks which city, and StackChan can also reply with a silent nod.

| Say | What happens |
| --- | --- |
| “Hi, StackChan.” | StackChan wakes up, greets you back, and listens. Tapping the screen wakes it without a greeting, ready for your question. |
| “Smile, look left, and say hello.” | StackChan changes expression, turns its head, and speaks. |
| “Nod.” | StackChan tilts its head 8° and back twice and can keep talking while it moves. |
| “Shake your head.” | StackChan turns its head up to 8° to each side twice, then returns to its starting angle. |
| “What am I holding?” | StackChan takes one photo for the active model. The bridge keeps the JPEG in memory only. |
| “What’s the weather in New York?” | StackChan says it needs a moment, looks it up on the web, and names a source. |
| “Good night, StackChan.” | StackChan says goodbye, turns to face forward, and closes the session. It faces forward again when it falls asleep; two minutes of silence also ends the session. |

- **Personality and voices.** StackChan’s personality lives in `prompts/personality.md`, while each tool in code describes when to gesture, search, speak, or stay quiet. In Local mode, **Voice by language** in **Settings** picks the Kokoro voice for each language. [Personality](prompts/personality.md) · [Kokoro voice catalog](https://huggingface.co/mlx-community/Kokoro-82M-bf16/blob/main/VOICES.md)
- **Low-battery reminders.** With Saga firmware, an awake **AI.AGENT** warns once at **20%, 10%, and 5%** as its battery drains: StackChan pulls a sad face and the bridge voices a fresh complaint with the measured charge. If it wakes at 8%, it gives one 8% warning and saves the last for 5%; plugging in resets the warnings. StackChan waits for a gap in conversation and can speak with the mic closed. When the bridge is offline you still get the sad face and normal sleep timing. Edit **Low battery** on the console’s **Prompts** page to change the delivery.
- **Conversation memory.** In Local mode, `memory.sqlite` stores conversation history per robot. Reconnect within five minutes to resume the conversation; after five minutes disconnected, the bridge starts a fresh one while keeping earlier history in SQLite.
- **Speaker recognition.** Add people and record their voices on the console’s **Memory** page. In Local mode, speech reaches the model as `Heard from Jeffrey: …` on a clear match, `Heard from someone who sounds like Jeffrey: …` on a likely match, and `Heard: …` otherwise (including replies too short to judge). Recognition is a convenience, not a lock: a recording of someone’s voice passes. `people.sqlite` keeps each person’s name, notes, and voiceprint, and never the audio.

### Chapter 5. Tune StackChan

The bridge serves a console at `http://127.0.0.1:12800/admin` (printed at startup; use your Mac’s LAN IP from another device). Sign in with `STACKCHAN_TOKEN`, or open `/admin#token=<STACKCHAN_TOKEN>` to sign in directly.

- **Home** shows StackChan’s connection, battery, Wi-Fi, and firmware alongside the bridge’s active models and log. It refreshes when you return to it and once a minute while visible, newest entries first, with a **Warnings and errors only** filter.

  ![StackChan Home showing example robot status, bridge configuration, and log entries.](docs/screenshots/console-home.webp)

- **Prompts** edits **Personality** and **Low battery** for both modes and **Memory summary** for Local mode (or edit the Markdown files in `prompts/` directly). Low-battery edits apply to the next reminder; other edits apply from the next conversation. Under **Review**, select **Full system prompt** to inspect the read-only **System Prompt and Tools** preview for **Local** or **Realtime**, with or without web search. Tool instructions live in code. The bridge validates prompt files at startup and keeps the last valid text if a live edit breaks one.

  ![StackChan console with the Personality editor open and the Full system prompt option under Review.](docs/screenshots/console-prompts.webp)

- **Memory** lists the people StackChan knows. Each entry has a name and notes that Local mode adds to the system prompt from the next conversation. **Record voice** captures a voice through StackChan’s own microphone so samples match how it hears you later: wake StackChan, wait for its greeting, then for each of the five sentences press **Record** and read it aloud in any language. Each recording stops when you pause and shows how many seconds of speech it got; a sentence that fails can be tried again or skipped. StackChan stays quiet while recording, and recording again replaces the voice once the first new sample is in. In Realtime mode you can edit people, but voices aren’t recorded or recognized.

- **Settings** edits `settings.json`: the server address, Local model server URL, models, per-language voices, reasoning effort, **Web search** (DuckDuckGo by default; Tavily requires `TAVILY_API_KEY` in `.env` and is disabled without it), **Show speech bubble** under **Local speech** (off by default), and individual **Tools** toggles. Robot timings and head limits stay in code. Saved settings apply from the next conversation; server address and speech model changes apply on restart. You can also edit `settings.json` by hand (VS Code shows field descriptions from `settings.schema.json`) and restart the bridge.

Secrets stay in `.env`. Set `STACKCHAN_SETTINGS` to load a settings file from another path. [Settings](settings.json) · [Prompts](prompts/)

## Experimental “Hi Adam” wake phrase

On our test robot, running English MultiNet continuously overloaded the original Saga v0.2 app. Keep the original “Hi StackChan” assets on that app. The [test firmware](firmware/README.md) built from this checkout uses voice activity detection and a separate worker for short MultiNet commands. The standard WakeNet path stays active with the original assets.

To prepare a test image from a saved StackChan assets partition, run `python3 tools/build_hi_adam.py --base-assets /path/to/original/assets.bin` with Python 3.11 or newer. This downloads the pinned ESP-SR archive on the first run, preserves the display files, and writes `firmware/build/hi-adam-assets.bin`. The default threshold is 20. Higher values reduce sensitivity. The builder never writes to the robot.

For hardware testing, install the verified test app first. The `assets` command in [robot_ota.py](tools/robot_ota.py) checks for the speech gate before accepting MultiNet assets. Keep the original backup for rollback. Restore the original assets before reverting the app.

In AI.AGENT, wait for `Activation done` and `MultiNet speech gate enabled` in the USB log. In standby, StackChan listens with closed eyes and a slow breathing motion. Idle head turns stay gentle. Only power saving adds “Zzz…”. Say “Hi Adam” and pause. Look for `Wake word detected: Hi Adam` in the log. Both a voice wake and a tap show the Tired face with six dots (`......`) while connecting, then open the eyes for listening. A spoken greeting depends on the bridge.

## For contributors

The bridge connects StackChan to the Local and Realtime backends. Both share the same device tools and `stay_quiet()`, which keeps StackChan silent when speech isn’t meant for it. Local also offers `speak()`; Realtime speaks natively. [Bridge](src/stackchan/server.py) · [Local](src/stackchan/local/) · [Realtime](src/stackchan/realtime/) · [Device tools](src/stackchan/tools/) · [People](src/stackchan/memory.py) · [Console](src/stackchan/admin/) · [Patch notes](docs/saga-patch.md)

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
