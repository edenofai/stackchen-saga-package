# StackChan Saga Package

![StackChan, The Local Agent Saga. A smiling robot towers over a keycap city at sunset.](docs/banners/pocket-kaiju-hero.webp)

**StackChan Saga** brings "Adam" to the M5Stack StackChan running 1.6.2. The package includes custom firmware, a local AI bridge for **AI.AGENT**, and a web admin console.

Choose [ChatGPT, Claude, Gemini, or a local model](#supported-language-models) for conversation. Speech recognition, speech synthesis, speaker recognition, and SQLite memory run on your Mac.

[Meet Adam](#the-stackchan-saga) · [Power up](#chapter-1-power-up) · [Start the bridge](#chapter-2-start-the-bridge) · [Connect the robot](#chapter-3-make-contact) · [Try a scene](#chapter-4-try-a-scene) · [Tune Adam](#chapter-5-tune-adam) · [For contributors](#for-contributors)

## The StackChan Saga

https://github.com/user-attachments/assets/76682e56-db35-48f5-949a-95ec7cb754d5

The firmware handles Adam’s face and movements. The bridge on your computer handles the conversation.

### The bridge

- **Local speech on Apple Silicon.** Qwen3-ASR transcribes your voice. Kokoro or Fish Audio S2 Pro speaks Adam’s replies.
- **Speaker recognition and people memory.** The bridge uses ECAPA-TDNN voiceprints to help Adam recognize who’s speaking and recall the notes you keep about them. He records samples through the robot’s microphone, and the bridge saves only the voiceprints.
- **Persistent conversation memory.** The bridge saves per-robot history in `memory.sqlite` across reconnects and bridge restarts, resumes if you return within five minutes, and summarizes older turns once a conversation grows long so replies stay quick.
- **Robot behavior and optional tools.** Adam can show emotions and go to sleep by default. He can also turn his head and gesture when the firmware supports it. You can enable or disable camera photos and live web search independently.
- **Built-in web admin console.** Open `/admin` to monitor robot connection, battery, Wi-Fi, and live logs; edit prompts and inspect the assembled system prompt and tools; manage people and record voices; and tune servers, models, voices, speech bubbles, and tools live.

### The firmware

#### Saga patch v0.1

The first Saga firmware release introduced these features.

- **Faster, smoother movement.** Head motion steps up from a 120 ms loop to a steady 20 ms clock, plus a gentle nod for “yes” and a graceful head shake for “absolutely not.”
- **A new amber expression set.** Honey-amber eyes and animated lids let Adam grin, sulk, blink, and look away while he thinks.
- **Phonetic lip-sync.** Kokoro phoneme timing drives the mouth shapes on the screen. Ask Adam to say “banana” and watch his mouth form the word.
- **Steady speech while moving.** Audio stays ahead of motion and display work, so he can look around mid-joke and still land the punchline.
- **Low-battery attitude.** At 20%, 10%, and 5%, Adam pulls a sad face and asks for the charger with a frankly unnecessary remark.
- **Voice wake-up and steadier photos.** The bridge can give a spoken greeting on voice wake. The camera waits for head movement to settle before taking a photo.

#### Saga patch v0.2

Saga v0.2 builds on the first release. The current source also includes Adam’s standby and wake animations.

- **Reworked amber expressions.** Thinking glances up, Tired’s lids droop and recover, and Neutral glances to either side. A blink marks most changes of expression.
- **Sleep and wake.** Adam’s eyes close as soon as he enters standby. His face rises and falls gently, and he makes small head turns now and then. The “Zzz…” bubble appears only in power saving. On wake, the Tired face shows six dots (`......`) while the bridge connects.
- **Bridge discovery.** The current firmware finds a paired Mac with Bonjour and checks its address on wake. Manual connections retry after 5, 10, and 30 seconds.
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
2. In the [console](#chapter-5-tune-adam), open **Settings → Language Model** and choose a provider. For **Local**, enter the **Base URL** (e.g. `http://127.0.0.1:11434/v1` for Ollama).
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
3. Tap **Confirm new pairing** on StackChan and exit Setup. Open **AI.AGENT** and tap Adam’s screen, or say **“Hi StackChan”** with factory assets or [**“Hi Adam”**](#experimental-hi-adam-wake-phrase) with the experimental assets. **Home** shows him as connected during a voice session.

Bonjour advertises `_stackchan._tcp.local.` on the bridge’s listening port (default `12800`). Adam verifies the bridge and searches again if its address changes. Existing manual setups with a matching token can discover the updated bridge automatically. **Forget** revokes a console pairing. Keep `bridge-pairings.json` private alongside `.env`.

#### Manual setup

For stock firmware, older releases, or networks that filter multicast, set the robot’s XiaoZhi **OTA URL** (`wifi` → `ota_url` in NVS) using your Mac’s LAN IPv4 address and the token from `.env`. On paired firmware, select **Pair bridge → Use manual URL**.

   ```text
   http://<MAC-LAN-IP>:12800/xiaozhi/ota/<STACKCHAN_TOKEN>
   ```

   Over USB, follow **Method A**’s manual steps. Back up NVS first because the sample CSV replaces the entire partition, including saved Wi-Fi settings. Use your device’s reported partition size, put the full URL above (including the token) in the `ota_url,data,string,...` row, and keep your backup to undo the change. [USB setup guide](https://github.com/rudyll/stackchan-ai-server#method-a--write-nvs-key-recommended) · [Espressif partition tool](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/partition-tables.html#partition-tool-parttool-py)

Open [**AI.AGENT**](https://docs.m5stack.com/en/StackChan#ai-agent) and tap the screen to connect.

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

- **Speech synthesis.** Choose Kokoro or Fish Audio S2 Pro under **Settings → Speech** and restart the bridge after switching models. With Kokoro, pick a voice for each language under **Voice by language**. Click **Test** beside any voice dropdown to play a short sample in the browser before saving; when previewing a different synthesis model, the bridge unloads the current one first so only one TTS model stays loaded in `mlx-audio` at a time. [Kokoro voice catalog](https://huggingface.co/mlx-community/Kokoro-82M-bf16/blob/main/VOICES.md)
- **Fish Audio S2 Pro.** Try the default voice or put a recording and its UTF-8 transcript in `models/voices/` as a matching pair, such as `sample.wav` and `sample.txt`. Reload Settings and select **sample** under **Voice**. Voice changes take effect without a restart. Fish Audio uses volume for lip-sync.
- **Low-battery reminders.** While Adam is awake in **AI.AGENT**, he pulls a sad face at **20%, 10%, and 5%**, and the bridge voices a fresh complaint about the charge level. If he wakes at 8%, he warns once at 8% and saves the last warning for 5%. Plugging in resets the warnings. He waits for a gap in conversation and can speak with the mic closed. With the bridge offline, he still shows the sad face and sleeps on schedule. Edit **Low battery** on the console’s **Prompts** page to change the delivery.
- **Conversation memory.** `memory.sqlite` stores conversation history per robot. Reconnect within five minutes to resume the conversation. After five minutes disconnected, the bridge starts a fresh one while keeping earlier history in SQLite.
- **Speaker recognition.** Add people and record their voices on the console’s **Memory** page. Speech reaches the model as `Heard from Jeffrey: …` on a clear match, `Heard from someone who sounds like Jeffrey: …` on a likely match, and `Heard: …` otherwise (including replies too short to judge). A recording of someone’s voice can also match. The bridge stores each person’s name, notes, and voiceprint in `people.sqlite` and discards the audio.

### Chapter 5. Tune Adam

The bridge serves a console at `http://127.0.0.1:12800/admin` (printed at startup; use your Mac’s LAN IP from another device). Sign in with `STACKCHAN_TOKEN`, or open `/admin#token=<STACKCHAN_TOKEN>` to sign in directly.

- **Home** shows Adam’s connection, battery, Wi-Fi, and firmware alongside the bridge’s active models and log. It refreshes when you return to it and once a minute while visible, newest entries first, with a **Warnings and errors only** filter.

  ![StackChan Home showing example robot status, bridge configuration, and log entries.](docs/screenshots/console-home.webp)

- **Prompts** edits **Personality**, **Low battery**, and **Memory summary**. The default personality names the robot Adam. You can also edit the Markdown files in `prompts/` directly. Low-battery edits apply to the next reminder. Other edits apply from the next conversation. Under **Review**, select **Full system prompt** to inspect the read-only **System Prompt and Tools** preview. Tool instructions live in code. The bridge validates prompt files at startup and keeps the last valid text if a live edit breaks one. [Default personality prompt](prompts/personality.md)

  ![StackChan console with the Personality editor open and the Full system prompt option under Review.](docs/screenshots/console-prompts.webp)

- **Memory** lists the people Adam knows. The bridge adds each person’s name and notes to the system prompt from the next conversation. Wake Adam, wait for his greeting, then press **Record** for each of the five sentences and read it aloud in any language. He stays quiet while his microphone records. Each sample stops when you pause and shows how many seconds of speech it captured. You can retry or skip a sentence that fails. The first new sample replaces the old voiceprint when you record again.

- **Settings** edits `settings.json`. Choose the server address, language model provider, model, reasoning level, and speech models and voices. **Speech** lets you preview voices with **Test** and toggle the speech bubble. Under **Tools**, switch **Take photo** and **Web search** on or off and choose a search provider. Robot timings and head limits stay in code. Saved settings apply from the next conversation. Server address and speech model changes apply on restart. You can also edit `settings.json` by hand (VS Code shows field descriptions from `settings.schema.json`) and restart the bridge.

Secrets stay in `.env`. Set `STACKCHAN_SETTINGS` to load a settings file from another path. [Settings](settings.json) · [Prompts](prompts/)

## Experimental “Hi Adam” wake phrase

Adam’s wake phrase needs the Saga firmware built from this checkout and a compatible assets image. The updated firmware uses voice activity detection and a separate worker for short English MultiNet commands. The original Saga v0.2 app couldn’t keep up with continuous MultiNet processing, so keep the original “Hi StackChan” WakeNet assets on that app. [Firmware build guide](firmware/README.md)

To prepare a test image from a saved StackChan assets partition, run `python3 tools/build_hi_adam.py --base-assets /path/to/original/assets.bin` with Python 3.11 or newer. This downloads the pinned ESP-SR archive on the first run, preserves the display files, and writes `firmware/build/hi-adam-assets.bin`. The default threshold is 20. Higher values reduce sensitivity. The builder never writes to the robot.

For hardware testing, install the verified test app first. The `assets` command in [robot_ota.py](tools/robot_ota.py) checks for the speech gate before accepting MultiNet assets. Keep the original backup for rollback. Restore the original assets before reverting the app.

Open **AI.AGENT** and wait for `Activation done` and `MultiNet speech gate enabled` in the USB log. Say **“Hi Adam”** and pause. Look for `Wake word detected: Hi Adam`. Adam’s eyes open when he starts listening after either a voice wake or a tap. The bridge handles the spoken greeting.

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
