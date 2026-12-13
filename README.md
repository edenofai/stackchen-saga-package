# StackChan Saga Patch

![StackChan, The Local Agent Saga. A smiling robot towers over a keycap city at sunset.](docs/banners/pocket-kaiju-hero.webp)

**Saga package** upgrades StackChan 1.6.2 with custom ESP32-S3 firmware, a bridge for **AI.AGENT**, and a new admin control plane.

The bridge runs Qwen3-ASR, Kokoro TTS, voice recognition, and SQLite memory on Apple Silicon. Use an OpenAI-compatible model server such as LM Studio, Ollama, or oMLX for local reasoning and vision, or pass `--realtime` to stream the conversation through OpenAI Realtime. 



[Saga patch](#meet-stackchan-saga) · [Power up](#chapter-1-power-up) · [Choose a voice](#chapter-2-choose-a-voice) · [Connect the robot](#chapter-3-make-contact) · [Try a scene](#chapter-4-try-a-scene) · [Tune StackChan](#chapter-5-tune-stackchan)

## Meet StackChan Saga

Both Saga patches target M5Stack StackChan 1.6.2 at commit `0808a479`. The [firmware source](firmware/) in this repository builds v0.2.

### Saga patch v0.1

The first Saga firmware release introduced these features.

- **Faster, smoother movement.** Head motion steps up from a 120 ms loop to a steady 20 ms clock, plus a gentle nod for “yes” and a graceful head shake for “absolutely not.”
- **A new amber expression set.** Custom honey-amber eyes and animated lids let StackChan grin, sulk, blink naturally, and glance away when you give it something to think about.
- **Phonetic lip-sync.** In Local mode, Kokoro phoneme timing drives real mouth shapes on the screen. Ask StackChan to say “banana” and watch its little mouth form the word.
- **Steady speech while moving.** Audio stays ahead of motion and display work, so StackChan can look around mid-joke and still land the punchline.
- **Low-battery attitude.** At 20%, 10%, and 5%, StackChan pulls a sad face and asks for the charger with a frankly unnecessary remark.
- **Voice wake-up and steadier photos.** Say “Hi, StackChan.” for a spoken greeting instead of a chime, and ask what you’re holding for a vibration-settled camera shot.

### Saga patch v0.2

The current patch includes all v0.1 features and adds the changes below.

- **Reworked amber expressions.** The eyes blink between expressions. Thinking glances up, Tired’s lids droop and recover, and idle glances belong to Neutral.
- **Bridge retries.** If the bridge is unreachable at startup or when opening a voice session, StackChan retries after waits of 5, 10, and 30 seconds. 
- **Robot-local time.** The firmware shares the robot’s time zone so the bridge can be hosted anywhere.

To build and install Saga on your StackChan, follow the [firmware build guide](firmware/README.md).

## Set up StackChan Saga

![StackChan turns toward a red origami crane on a lamp-lit workbench.](docs/banners/saga-firmware.webp)

### Chapter 1. Power up

You’ll need an Apple Silicon Mac, Python 3.13 or newer, `uv`, and native Opus. On a fresh checkout, copy the example environment file into `.env`.

```sh
brew install uv opus ffmpeg
git clone https://github.com/edenofai/stackchen-saga-patch.git
cd stackchen-saga-patch
cp .env.example .env
```

Run `openssl rand -hex 24` and paste the result as `STACKCHAN_TOKEN` in `.env`. The same token goes in the robot’s connection URL. [Example environment file](.env.example)

### Chapter 2. Choose a voice

Run one bridge at a time. Stop the running bridge before switching modes.

#### Local (default)

Qwen3-ASR listens, a model on any OpenAI-compatible server handles the conversation, and Kokoro speaks. With the server on your Mac, such as LM Studio, Ollama, or [oMLX](docs/omlx.md), audio, photos, and reasoning stay on it. Web search uses DuckDuckGo by default (no API key needed); set `TAVILY_API_KEY` in `.env` to enable Tavily under **Local agent** in **Settings**.

Start the model server, then set **Base URL** under **Local agent** in the [console](#chapter-5-tune-stackchan) to its OpenAI-compatible address, usually ending in `/v1`. The default, `http://127.0.0.1:1234/v1`, is LM Studio’s server, started from its **Developer** tab. Ollama’s is `http://127.0.0.1:11434/v1`. **Model** then lists the server’s models. Choose one with tool use, and a vision model for camera questions. If the server needs an API key, set `LLM_API_KEY` in `.env`. **Reasoning**, also under **Local agent**, sets how much the model thinks before it replies. The default, `low`, makes it call its tools when asked, such as to nod, for about 2 s more per reply. `none` replies fastest but often only says it nodded. Choose `not supported` if the server or model rejects `reasoning_effort`, and StackChan leaves it out. [LM Studio server guide](https://lmstudio.ai/docs/developer/core/server)

```sh
uv run --locked --env-file .env stackchan
```

The first start downloads any missing speech models to `models/` and warms them up. [Qwen3-ASR weights](https://huggingface.co/mlx-community/Qwen3-ASR-0.6B-8bit) · [Kokoro weights](https://huggingface.co/mlx-community/Kokoro-82M-bf16) · [ECAPA-TDNN voice weights](https://huggingface.co/aufklarer/SpeechBrain-ECAPA-VoxCeleb-20M-MLX)

#### OpenAI Realtime

Pass `--realtime` to stream audio and send requested photos to `gpt-realtime-2.1`. Web search uses the OpenAI Responses API. Set `OPENAI_API_KEY` in `.env` before launching. [OpenAI model docs](https://developers.openai.com/api/docs/models/gpt-realtime-2.1)

The Realtime model menu in **Settings** offers `gpt-realtime-2.1`, `gpt-realtime-2.1-mini`, and `gpt-realtime-2`.

```sh
uv run --locked --env-file .env stackchan --realtime
```

### Chapter 3. Make contact

1. Put the Mac and robot on the same trusted LAN. StackChan uses 2.4 GHz Wi-Fi, and the bridge uses HTTP and WebSocket on TCP port `12800`, set by `server.port` in `settings.json`. Allow incoming connections if macOS asks.

2. Set the robot’s XiaoZhi **OTA URL** to the following, using your Mac’s LAN IPv4 address and the token from `.env`. The setting is `wifi` → `ota_url` in NVS. [XiaoZhi firmware lookup](https://github.com/78/xiaozhi-esp32/blob/v2.5.2/main/ota.cc#L51)

   ```text
   http://<MAC-LAN-IP>:12800/xiaozhi/ota/<STACKCHAN_TOKEN>
   ```

   Over USB, follow **Method A**’s manual steps. Back up NVS first because the sample CSV replaces the partition, including saved Wi-Fi settings. Use your device’s reported partition size and put the full URL above in the `ota_url,data,string,...` row, including the token. Restore your original backup to undo the change. [USB setup guide](https://github.com/rudyll/stackchan-ai-server#method-a--write-nvs-key-recommended) · [Espressif partition tool](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/partition-tables.html#partition-tool-parttool-py)
   
3. For phonetic lip-sync in Local mode, nods, head shakes, steadier photos, and a greeting when you wake StackChan by voice, install the StackChan Saga Patch using the [firmware build guide](firmware/README.md). You can use stock firmware for voice conversations.

4. Reconnect Wi-Fi if needed, open **AI.AGENT**, then tap the screen or say **“Hi, StackChan.”** It shows up as connected on the [console](#chapter-5-tune-stackchan)’s **Home** page. [M5Stack wake-up guide](https://docs.m5stack.com/en/StackChan#ai-agent)

### Chapter 4. Try a scene

While listening automatically, StackChan stays quiet when you speak to other people and keeps listening. Address it by name when the addressee is unclear. Follow-up answers can be as short as “Shanghai” after it asks which city. StackChan can also answer with a silent nod.

| Say | What happens |
| --- | --- |
| “Hi, StackChan.” | StackChan wakes up and greets you back, then listens. Tapping the screen wakes it without a greeting, ready for your question. |
| “Smile, look left, and say hello.” | StackChan changes expression, turns its head, and speaks. |
| “Nod.” | StackChan tilts its head 8° and back twice and can keep talking while it moves. |
| “Shake your head.” | StackChan turns its head up to 8° to each side twice, then returns to its starting angle. |
| “What am I holding?” | StackChan takes one photo for the active model. The bridge handles the JPEG in memory. |
| “What’s the weather in New York?” | StackChan says it needs a moment, looks it up on the web, and names a source. |
| “Good night, StackChan.” | StackChan says goodbye, turns to face forward, and closes the session. It faces forward again when it falls asleep. Two minutes of silence also ends the session. |

StackChan’s personality is in `prompts/personality.md`. When to gesture, search, speak, or stay quiet is described by each tool in code. In local mode, **Voice by language** in the console picks the Kokoro voice for each language. [Personality](prompts/personality.md) · [Kokoro voice catalog](https://huggingface.co/mlx-community/Kokoro-82M-bf16/blob/main/VOICES.md)

With the current Saga firmware, an awake **AI.AGENT** warns once at **20%, 10%, and 5%** as its battery drains. StackChan pulls a sad face and the bridge voices a fresh complaint with the measured charge. If it wakes at 8%, it gives one 8% warning and saves the last one for 5%. Plugging it in resets the warnings. StackChan waits for a gap in conversation and can request a line with the microphone closed. When the bridge is offline you still get the face, and StackChan keeps its usual sleep time. Edit **Low battery** on the console’s **Prompts** page to change the delivery.

In local mode, `memory.sqlite` keeps conversation history per robot. Reconnect within five minutes to resume the conversation. After five minutes disconnected, the bridge starts a fresh conversation and retains the earlier history in SQLite.

Local mode can also tell who is speaking. Add people and record their voices on the console’s **Memory** page. What StackChan hears then reaches the model as `Heard from Jeffrey: …` when the voice clearly matches, `Heard from someone who sounds like Jeffrey: …` when it probably does, and `Heard: …` otherwise, including replies too short to judge. Recognition is a convenience, not a lock: a recording of someone’s voice passes. `people.sqlite` keeps each person’s name, notes, and voiceprint, and never the audio.

### Chapter 5. Tune StackChan

The bridge serves a console that shows how StackChan is doing and edits its prompts and settings. Start the bridge, open `http://127.0.0.1:12800/admin`, and enter `STACKCHAN_TOKEN`. The bridge prints this address when it starts. From another device, use your Mac’s LAN address. Opening `/admin#token=<STACKCHAN_TOKEN>` signs in directly.

- **Home** shows StackChan’s connection, battery, Wi-Fi, and firmware alongside the bridge’s active models and log. It refreshes when you return to it and once a minute while visible. The log shows the newest entries first. Use **Warnings and errors only** to filter it.

  ![StackChan Home showing example robot status, bridge configuration, and log entries.](docs/screenshots/console-home.webp)

- **Prompts** lets you edit **Personality** and **Low battery** for both modes and **Memory summary** for Local mode. You can also edit their Markdown files in `prompts/`. Low-battery edits apply to the next reminder. Other edits apply from the next conversation. Under **Review**, select **Full system prompt** to open the read-only **System Prompt and Tools** preview. Select **Local** or **Realtime** and toggle **With web search** to inspect each setup. Tool instructions live in code. The bridge checks prompt files at startup and keeps the last valid text if an edit breaks a prompt while it’s running.

  ![StackChan console with the Personality editor open and the Full system prompt option under Review.](docs/screenshots/console-prompts.webp)

- **Memory** lists the people StackChan knows. Each has a name and notes, which Local mode adds to the system prompt from the next conversation. **Record voice** teaches StackChan a voice through its own microphone, so samples sound the way it will hear that person later: wake StackChan, wait for its greeting, press **Start**, and read the five sentences aloud to it in any language. StackChan stays quiet while it records. Recording again replaces the voice. In Realtime mode you can edit people, but voices aren’t recorded or recognised.

- **Settings** edits `settings.json`, including the server address, the local model server’s base URL, models, voices, and under **Local agent**, reasoning and **Web search** (DuckDuckGo by default; Tavily requires `TAVILY_API_KEY` in `.env` and is disabled without it). Under **Local speech**, enable **Show speech bubble** to display each sentence on StackChan’s screen as it speaks. The bubble is off by default. Robot timings and head limits stay in the code. Saved settings apply from StackChan’s next conversation. The server address and the speech models apply when the bridge restarts. You can also edit the file by hand, and restart the bridge to apply it. VS Code shows each setting’s description from `settings.schema.json`.

Secrets stay in `.env`. Set `STACKCHAN_SETTINGS` to load a settings file from somewhere else. [Settings](settings.json) · [Prompts](prompts/)

## For contributors

The bridge connects StackChan to the Local and Realtime backends. Both backends share the same device tools and `stay_quiet()`, which keeps StackChan silent when speech isn’t meant for it. Local also offers `speak()`; Realtime speaks natively. [Bridge](src/stackchan/server.py) · [Local](src/stackchan/local/) · [Realtime](src/stackchan/realtime/) · [Device tools](src/stackchan/tools/) · [People](src/stackchan/memory.py) · [Console](src/stackchan/admin/)

Run the bridge tests on an Apple Silicon Mac without a robot, models, or API credits.

```sh
uv run --locked python -m unittest discover -s tests -v
```

On macOS, start the configured Local model server, then use `say` and `ffmpeg` to test `stay_quiet()` and `speak()` with generated speech clips and a simulated robot.

```sh
uv run --locked --env-file .env python tools/test_spoken_turns.py
```

Run the host tests after changing firmware. [Firmware test instructions](firmware/README.md#run-the-firmware-tests)

Before committing firmware changes, regenerate and check the downloadable patch from the root of a full Git clone.

```sh
python3 tools/generate_saga_patch.py
python3 tools/generate_saga_patch.py --check
```

After changing the settings models in `src/stackchan/settings.py`, regenerate the schema with `uv run --locked python -m stackchan.settings`.
