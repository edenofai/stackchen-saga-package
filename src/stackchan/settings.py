"""The settings people choose, read from settings.json and checked by pydantic before the bridge starts.

The file sits in the working folder unless STACKCHAN_SETTINGS names another one. Run this module to rewrite
settings.schema.json after changing the models: uv run python -m stackchan.settings
"""

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, field_validator


FILE = Path(os.environ.get("STACKCHAN_SETTINGS", "settings.json")).resolve()
SCHEMA_REF = "./settings.schema.json"
# In the folder of settings.json.
PATHS = {"prompts": "prompts", "models": "models", "voices": "models/voices", "memory": "memory.sqlite",
         "people": "people.sqlite"}

# What the console's dropdowns offer, also listed as examples in settings.schema.json so editors suggest them.
ASR_MODELS = ["mlx-community/Qwen3-ASR-0.6B-8bit", "mlx-community/Qwen3-ASR-1.7B-8bit"]
FISH_MODEL = "mlx-community/fish-audio-s2-pro-8bit"
TTS_MODELS = ["mlx-community/Kokoro-82M-bf16", FISH_MODEL]
# Kokoro's voices for the languages below. A voice's first letter is its language code: af_bella, zf_xiaobei.
KOKORO_VOICES = """
    af_alloy af_aoede af_bella af_heart af_jessica af_kore af_nicole af_nova af_river af_sarah af_sky
    am_adam am_echo am_eric am_fenrir am_liam am_michael am_onyx am_puck am_santa
    bf_alice bf_emma bf_isabella bf_lily bm_daniel bm_fable bm_george bm_lewis
    zf_xiaobei zf_xiaoni zf_xiaoxiao zf_xiaoyi zm_yunjian zm_yunxi zm_yunxia zm_yunyang
    ef_dora em_alex em_santa ff_siwis if_sara im_nicola pf_dora pm_alex pm_santa""".split()
CODES = {"english": "ab", "mandarin": "z", "spanish": "e", "french": "f", "italian": "i", "portuguese": "p"}


def kokoro(language):
    return [voice for voice in KOKORO_VOICES if voice[0] in CODES[language]]


def fish_voice_name(value):
    value = value.strip()
    if value and (Path(value).name != value or value in (".", "..") or "\0" in value):
        raise ValueError("Use a voice name from models/voices/, not a path")
    return value


def list_voices(folder):
    """Named Fish Audio reference clips in models/voices/ that have both <name>.wav and <name>.txt."""
    return sorted(p.stem for p in Path(folder).glob("*.wav")
                  if p.stem == p.stem.strip() and p.stem not in (".", "..")
                  and p.is_file() and p.with_suffix(".txt").is_file())


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Server(Section):
    host: str = Field(title="Listen address", description="0.0.0.0 accepts the robot on every LAN interface.")
    port: int = Field(title="Port", ge=1, le=65535,
                      description="HTTP and WebSocket port. The robot's OTA URL must use the same one.")


def cloud_model(company):
    return Field("", title="Model", validate_default=True,
                 description=f"{company} receives conversation context and any photos the agent takes. "
                             "Choose a model with tool calling and vision for photos.")


class LanguageModel(Section):
    provider: Literal["openai", "anthropic", "gemini", "local"] = Field("local", title="Provider")
    base_url: str = Field("http://127.0.0.1:1234/v1", title="Base URL",
                          description="The OpenAI-compatible API address, usually ending in /v1, such as "
                                      "http://127.0.0.1:11434/v1 for Ollama. If the server needs a key, "
                                      "set LLM_API_KEY in .env.")
    local_model: str = Field("", title="Model", validate_default=True)
    openai_model: str = cloud_model("OpenAI")
    anthropic_model: str = cloud_model("Anthropic")
    gemini_model: str = cloud_model("Google")
    reasoning: Literal["not supported", "none", "low", "medium", "high"] = Field(
        "low", title="Reasoning",
        description="How much the model thinks before it replies. Higher levels think longer. Choose not supported "
                    "for a server that rejects reasoning_effort.")

    @field_validator("base_url")
    @classmethod
    def local_address(cls, value, info):
        if info.data.get("provider") == "local":
            value = value.strip()
            url = urlsplit(value)
            if (url.scheme not in ("http", "https") or not url.hostname or url.query or url.fragment
                    or any(char.isspace() for char in url.hostname)):
                raise ValueError("Enter an HTTP or HTTPS base URL without a query or fragment.")
            if url.username is not None:
                raise ValueError("Use LLM_API_KEY in .env instead of credentials in the base URL.")
            if url.port == 0:
                raise ValueError("Use a port from 1 to 65535.")
        return value

    @field_validator("local_model", "openai_model", "anthropic_model", "gemini_model")
    @classmethod
    def require_selected_model(cls, value, info):
        value = value.strip()
        if info.field_name == f"{info.data.get('provider')}_model" and not value:
            raise ValueError("Choose a model.")
        return value

    @property
    def model(self):
        return getattr(self, f"{self.provider}_model")


class Voices(Section):
    english: str = Field(title="English", description="Also speaks every language without a row here.",
                         examples=kokoro("english"))
    mandarin: str = Field(title="Mandarin", description="Speaks every reply that contains Chinese characters.",
                          examples=kokoro("mandarin"))
    spanish: str = Field(title="Spanish", examples=kokoro("spanish"))
    french: str = Field(title="French", examples=kokoro("french"))
    italian: str = Field(title="Italian", examples=kokoro("italian"))
    portuguese: str = Field(title="Portuguese", examples=kokoro("portuguese"))

    @field_validator("*")
    @classmethod
    def speaks_the_language(cls, voice, info):
        if voice[:1] not in CODES[info.field_name]:
            raise ValueError(f"{voice} is not a {cls.model_fields[info.field_name].title} voice")
        return voice


class Speech(Section):
    asr: str = Field(title="Speech recognition (STT)", examples=ASR_MODELS,
                     description="Qwen3-ASR for MLX. 1.7B hears more accurately than 0.6B but takes longer. A new "
                                 "model loads when the bridge restarts, downloading into models/ the first time.")
    tts: str = Field(title="Speech synthesis (TTS)", examples=TTS_MODELS,
                     description="Kokoro is fast with per-language voices. Fish Audio S2 Pro is expressive and can "
                                 "clone a voice from models/voices/. A new model loads when the bridge restarts.")
    fish_voice: str = Field("", title="Voice",
                            description="Reference clip in models/voices/ (<name>.wav + <name>.txt) for Fish Audio S2. "
                                        "Leave blank for the default voice.")
    voices: Voices = Field(title="Voice by language", description="Choose a voice for each language.")
    show_speech_bubble: bool = Field(False, strict=True, title="Show speech bubble",
                                     description="Display sentences on the screen as Stackchan speaks.")

    @field_validator("fish_voice")
    @classmethod
    def simple_voice_name(cls, value):
        return fish_voice_name(value)


class Tools(Section):
    show_emotion: bool = Field(True, strict=True, title="Show emotion",
                               description="Change the expression on StackChan's screen.")
    look: bool = Field(True, strict=True, title="Look",
                       description="Turn StackChan's head to specific angles.")
    gestures: bool = Field(True, strict=True, title="Gestures",
                           description="Nod and shake StackChan's head.")
    take_photo: bool = Field(True, strict=True, title="Take photo",
                             description="Capture a photo with StackChan's camera.")
    search_web: bool = Field(True, strict=True, title="Web search",
                             description="Look up current public facts online.")
    search_provider: Literal["duckduckgo", "tavily"] = Field(
        "duckduckgo", title="Search provider",
        description="DuckDuckGo needs no API key. Tavily requires TAVILY_API_KEY in .env.")
    sleep: bool = Field(True, strict=True, title="Sleep",
                        description="Close the session when told goodbye, so StackChan can fall asleep.")


class Settings(Section):
    """StackChan bridge settings. Secrets stay in .env."""

    model_config = ConfigDict(extra="forbid", title="StackChan settings",
                              json_schema_extra=lambda schema: schema["properties"].update(
                                  {"$schema": {"type": "string"}}))

    server: Server = Field(title="Server", description="Set the address and port the bridge listens on.")
    llm: LanguageModel = Field(title="Language Model", description="Choose the language model.")
    speech: Speech = Field(title="Speech", description="Choose how StackChan listens and speaks.")
    tools: Tools = Field(default_factory=Tools, title="Tools", description="Choose which tools StackChan can use.")
    _root: Path = PrivateAttr(default_factory=Path.cwd)

    def path(self, name):
        """Resolve a project path relative to settings.json."""
        return self._root / PATHS[name]

    def apply(self, new):
        """Run with new, a saved edit. Each setting is read where it is used, so it applies from its next use: the
        next sentence or conversation. The server and the speech models keep their values until a restart."""
        self.llm, self.tools = new.llm, new.tools
        self.speech = new.speech.model_copy(update={"asr": self.speech.asr, "tts": self.speech.tts})


class SettingsError(Exception):
    pass


class Invalid(Exception):
    """A rejected edit; errors are [{"path": "server.port", "message": ...}]."""

    def __init__(self, errors):
        super().__init__("; ".join(f"{e['path']}: {e['message']}" if e["path"] else e["message"] for e in errors))
        self.errors = errors


class Conflict(Exception):
    """The file changed since the editor read it."""


def etag(text):
    return '"' + hashlib.sha1(text.encode("utf-8")).hexdigest() + '"'


def write_atomic(file, text):
    """Replace file in one step, so a crash never leaves half a file."""
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=file.parent, prefix=f".{file.name}.",
                                     delete=False) as temp:
        temp.write(text)
    os.replace(temp.name, file)


def problems(error):
    return [{"path": ".".join(str(part) for part in item["loc"]), "message": item["msg"].removeprefix("Value error, ")}
            for item in error.errors()]


def validate(data):
    data = {key: value for key, value in data.items() if key != "$schema"} if isinstance(data, dict) else data
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise Invalid(problems(exc)) from None


def _read_document(text):
    """Upgrade older files in memory. Only a save changes the file on disk."""
    data = json.loads(text)
    if isinstance(data, dict):
        data.pop("realtime", None)
        if "llm" not in data and isinstance(data.get("local"), dict):
            local = data.pop("local")
            if "model" in local:
                local["local_model"] = local.pop("model")
            if "web_search" in local and isinstance(data.setdefault("tools", {}), dict):
                data["tools"].setdefault("search_provider", local.pop("web_search"))
            data["llm"] = local
    return data


def load(file=FILE):
    file = Path(file)
    try:
        data = _read_document(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SettingsError(f"{file} is missing. Run the bridge from the project folder, or set STACKCHAN_SETTINGS.")
    except json.JSONDecodeError as exc:
        raise SettingsError(f"{file} is not valid JSON: {exc}") from None
    try:
        settings = validate(data)
    except Invalid as exc:
        raise SettingsError(f"{file} has invalid settings: {exc}") from None
    settings._root = file.parent
    return settings


def dumps(value, depth=0):
    """JSON with two-space indents, keeping lists and empty objects on one line."""
    if isinstance(value, dict) and value:
        pad = "  " * (depth + 1)
        items = (f"{pad}{json.dumps(key, ensure_ascii=False)}: {dumps(item, depth + 1)}" for key, item in value.items())
        return "{\n" + ",\n".join(items) + "\n" + "  " * depth + "}"
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


def schema():
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **Settings.model_json_schema()}


class SettingsFile:
    """settings.json as the admin page edits it: checked by the models, guarded by an ETag, replaced atomically."""

    def __init__(self, file=FILE):
        self.file = Path(file)

    def read(self):
        """Return (settings without $schema, ETag)."""
        text = self.file.read_text(encoding="utf-8")
        data = _read_document(text)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        data.pop("$schema", None)
        try:
            data = validate(data).model_dump(mode="json")  # include defaults when editing an older file
        except Invalid:
            pass  # keep invalid values visible so they can be corrected in the console
        return data, etag(text)

    def save(self, data, if_match):
        """Write settings in canonical form, validating raw edits first. Return the new ETag."""
        settings = data if isinstance(data, Settings) else validate(data)
        text = self.file.read_text(encoding="utf-8")
        if if_match != etag(text):
            raise Conflict()
        try:
            ref = json.loads(text).get("$schema", SCHEMA_REF)
        except (json.JSONDecodeError, AttributeError):
            ref = SCHEMA_REF
        text = dumps({"$schema": ref, **settings.model_dump(mode="json")}) + "\n"
        write_atomic(self.file, text)
        return etag(text)


if __name__ == "__main__":
    target = FILE.with_name("settings.schema.json")
    target.write_text(json.dumps(schema(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {target}")
else:
    try:
        settings = load()
    except SettingsError as exc:
        raise SystemExit(f"stackchan: {exc}") from None
