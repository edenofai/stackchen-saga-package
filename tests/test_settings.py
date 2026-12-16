import json
import os
import subprocess
import sys
import unittest

from stackchan import llm, settings as config
from stackchan.prompts import REGISTRY, PromptError, Prompts, check
from stackchan.settings import (ASR_MODELS, TTS_MODELS, Conflict, Invalid, SettingsError, SettingsFile, etag, kokoro,
                                list_voices, load, schema, settings)
from support import ROOT, copy_settings, make_prompts, temp_folder


class SettingsTest(unittest.TestCase):
    def test_shipped_settings_load(self):
        self.assertEqual(load(ROOT / "settings.json"), settings)
        self.assertEqual(settings.path("memory"), ROOT / "memory.sqlite")

    def test_schema_file_is_current(self):
        """Regenerate with: uv run python -m stackchan.settings"""
        self.assertEqual(json.loads((ROOT / "settings.schema.json").read_text(encoding="utf-8")), schema())
        self.assertNotIn("realtime", schema()["properties"])

    def test_shipped_file_is_canonical(self):
        """The admin page rewrites settings.json in this form, so its saves leave no unrelated diff."""
        file = copy_settings(self)
        data, tag = SettingsFile(file).read()
        before = file.read_text(encoding="utf-8")
        SettingsFile(file).save(data, tag)
        self.assertEqual(file.read_text(encoding="utf-8"), before)

    def test_paths_resolve_against_the_settings_folder(self):
        file = copy_settings(self)
        loaded = load(file)
        self.assertEqual(loaded.path("prompts"), file.parent / "prompts")
        self.assertEqual(loaded.path("voices"), file.parent / "models/voices")
        self.assertEqual(loaded.path("memory"), file.parent / "memory.sqlite")

    def test_dropdowns_offer_the_shipped_values(self):
        """The console preselects each shipped value from its list, not as an unlisted extra."""
        self.assertIn(settings.speech.asr, ASR_MODELS)
        self.assertEqual(TTS_MODELS, ["mlx-community/Kokoro-82M-bf16", "mlx-community/fish-audio-s2-pro-8bit"])
        self.assertIn(settings.speech.tts, TTS_MODELS)
        for language, voice in settings.speech.voices:
            self.assertIn(voice, kokoro(language))
            for option in kokoro(language):  # and validation accepts every voice the dropdown offers
                config.Voices.model_validate({**settings.speech.voices.model_dump(), language: option})

    def test_fish_voice_defaults_validation_and_discovery(self):
        data = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
        del data["speech"]["fish_voice"]
        self.assertEqual(config.validate(data).speech.fish_voice, "")
        data["speech"]["fish_voice"] = " sample "
        self.assertEqual(config.validate(data).speech.fish_voice, "sample")
        for bad in ("../escape", "dir/voice", "..", ".", "bad\0name"):
            data["speech"]["fish_voice"] = bad
            with self.assertRaisesRegex(Invalid, "speech.fish_voice"):
                config.validate(data)
        folder = temp_folder(self) / "voices"
        self.assertEqual(list_voices(folder), [])
        folder.mkdir()
        (folder / "zeta.wav").write_bytes(b"")
        (folder / "zeta.txt").write_text("hi", encoding="utf-8")
        (folder / "alpha.wav").write_bytes(b"")
        (folder / "alpha.txt").write_text("hi", encoding="utf-8")
        (folder / "orphan.wav").write_bytes(b"")
        (folder / "notes.txt").write_text("hi", encoding="utf-8")
        (folder / "directory.wav").mkdir()
        (folder / "directory.txt").touch()
        (folder / "recording.wav").touch()
        (folder / "recording.txt").mkdir()
        (folder / " padded.wav").touch()
        (folder / " padded.txt").touch()
        self.assertEqual(list_voices(folder), ["alpha", "zeta"])

    def test_older_file_drops_retired_backend_on_save(self):
        file = copy_settings(self)
        expected = json.loads(file.read_text(encoding="utf-8"))
        expected["llm"].update(provider="local", local_model="preferred-model", openai_model="",
                               anthropic_model="", gemini_model="", openai_reasoning="default",
                               anthropic_reasoning="default", gemini_reasoning="default")
        old_data = {**expected, "realtime": {"model": "old-model", "voice": "old-voice"}}
        old_data.pop("llm")
        old_data["tools"] = expected["tools"].copy()
        old_data["local"] = {"model": "preferred-model", "base_url": expected["llm"]["base_url"],
                             "reasoning": expected["llm"]["reasoning"], "web_search": old_data["tools"].pop("search_provider")}
        old_text = json.dumps(old_data)
        file.write_text(old_text, encoding="utf-8")

        self.assertEqual(load(file).llm.model, "preferred-model")
        store = SettingsFile(file)
        data, tag = store.read()
        self.assertNotIn("realtime", data)
        self.assertEqual(data["llm"], expected["llm"])
        self.assertEqual(data["tools"], expected["tools"])
        self.assertEqual(file.read_text(encoding="utf-8"), old_text)
        with self.assertRaisesRegex(Invalid, "realtime: Extra inputs are not permitted"):
            store.save(old_data, tag)

        data["tools"]["take_photo"] = expected["tools"]["take_photo"] = False
        store.save(data, tag)
        self.assertEqual(json.loads(file.read_text(encoding="utf-8")), expected)

    def test_retired_tool_switches_are_ignored_and_removed_on_save(self):
        file = copy_settings(self)
        old = json.loads(file.read_text(encoding="utf-8"))
        old["tools"].update(show_emotion=False, gestures=False, look=False, sleep=False, search_web=False)
        file.write_text(json.dumps(old), encoding="utf-8")
        expected = {"show": True, "take_photo": True, "search_web": False, "search_provider": old["tools"]["search_provider"]}
        self.assertEqual(load(file).tools.model_dump(), expected)
        store = SettingsFile(file)
        data, tag = store.read()
        self.assertEqual(data["tools"], expected)
        self.assertEqual(json.loads(file.read_text(encoding="utf-8")), old)
        store.save(data, tag)
        self.assertEqual(json.loads(file.read_text(encoding="utf-8"))["tools"], expected)

    def test_environment_names_the_file(self):
        file = copy_settings(self)
        found = subprocess.run([sys.executable, "-c", "from stackchan.settings import FILE; print(FILE)"],
                               env={**os.environ, "STACKCHAN_SETTINGS": str(file)}, capture_output=True, text=True,
                               check=True)
        self.assertEqual(found.stdout.strip(), str(file.resolve()))

    def test_reasoning_defaults_to_low(self):
        """The old local reasoning preference stays local."""
        data = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
        del data["llm"]["reasoning"]
        self.assertEqual(config.validate(data).llm.reasoning, "low")
        self.assertEqual(config.validate({**data, "llm": {**data["llm"], "reasoning": "not supported"}}).llm.reasoning,
                         "not supported")
        with self.assertRaises(Invalid):
            config.validate({**data, "llm": {**data["llm"], "reasoning": "maximum"}})

    def test_cloud_reasoning_defaults_and_model_changes(self):
        for provider, model, effort, expected in [
            ("openai", "gpt-6-luna", "none", {"reasoning_effort": "none"}),
            ("openai", "gpt-5-mini-2025-08-07", "minimal", {"reasoning_effort": "minimal"}),
            ("anthropic", "claude-haiku-5-5", "low", {"output_config": {"effort": "low"}}),
            ("gemini", "models/gemini-3-flash-preview", "minimal", {"reasoning_effort": "minimal"}),
            ("gemini", "gemini-2.5-flash", "minimal", {"reasoning_effort": "minimal"}),
            ("gemini", "gemini-2.5-pro", "low", {"reasoning_effort": "low"}),
            ("gemini", "models/gemini-2.5-flash-lite", "none", {"thinking_budget": 0}),
        ]:
            with self.subTest(provider=provider, model=model):
                data = {"provider": provider, f"{provider}_model": model, "reasoning": "high"}
                self.assertEqual(llm.reasoning_params(config.LanguageModel(**data)), {})
                data[f"{provider}_reasoning"] = effort
                self.assertEqual(llm.reasoning_params(config.LanguageModel(**data)), expected)
                data[f"{provider}_model"] = "unknown"
                self.assertEqual(llm.reasoning_params(config.LanguageModel(**data)), {})
        self.assertNotIn("none", llm.reasoning_levels("openai", "gpt-5-mini"))
        self.assertNotIn("low", llm.reasoning_levels("openai", "gpt-5.4-pro"))
        self.assertIn("max", llm.reasoning_levels("openai", "gpt-6.3-astra"))
        self.assertNotIn("minimal", llm.reasoning_levels("gemini", "gemini-2.5-pro"))
        self.assertNotIn("medium", llm.reasoning_levels("gemini", "gemini-3-pro-preview"))
        self.assertEqual(llm.reasoning_levels("gemini", "gemini-2.5-flash-image"), [])

    def test_base_url_defaults_to_lm_studio(self):
        """A settings.json from before the base_url setting still loads, with LM Studio's server as before."""
        data = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
        del data["llm"]["base_url"]
        self.assertEqual(config.validate(data).llm.base_url, "http://127.0.0.1:1234/v1")

    def test_each_provider_requires_its_own_model(self):
        for provider in ("local", "openai", "anthropic", "gemini"):
            data = settings.model_dump()
            data["llm"] = {"provider": provider}
            with self.assertRaisesRegex(Invalid, f"llm.{provider}_model"):
                config.validate(data)
            data["llm"][f"{provider}_model"] = "my-model"
            self.assertEqual(config.validate(data).llm.model, "my-model")

    def test_only_local_requires_a_valid_server_address(self):
        data = settings.model_dump()
        data["llm"].update(provider="local", local_model="test-model")
        for url in ("", "localhost:1234/v1", "https://", "http://localhost:65536", "http://localhost/?q=1",
                    "https://bad address/v1", "http://user:pass@localhost"):
            data["llm"]["base_url"] = url
            with self.assertRaisesRegex(Invalid, "llm.base_url"):
                config.validate(data)
        data["llm"].update(provider="openai", openai_model="gpt-5")
        self.assertEqual(config.validate(data).llm.model, "gpt-5")

    def test_web_search_defaults_to_duckduckgo(self):
        self.assertEqual(config.Tools().search_provider, "duckduckgo")
        self.assertEqual(config.Tools(search_provider="tavily").search_provider, "tavily")
        with self.assertRaises(Invalid):
            config.validate({**settings.model_dump(), "tools": {"search_provider": "bing"}})

    def test_bad_files_explain_themselves(self):
        folder = temp_folder(self)
        with self.assertRaisesRegex(SettingsError, "missing"):
            load(folder / "settings.json")
        (folder / "settings.json").write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(SettingsError, "not valid JSON"):
            load(folder / "settings.json")
        data = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
        data["server"]["port"] = 0
        (folder / "settings.json").write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(SettingsError, r"server\.port: Input should be greater than or equal to 1"):
            load(folder / "settings.json")

    def test_validation_names_each_field(self):
        data = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
        data["server"]["port"] = "twelve"
        data["server"]["log_level"] = "DEBUG"  # fixed in code now
        data["speech"]["voices"]["spanish"] = "ff_siwis"
        data["speech"]["voices"]["german"] = "af_bella"  # one row per supported language
        data["vad"] = {"aggressiveness": 2}  # robot constants live in code, not here
        with self.assertRaises(Invalid) as caught:
            config.validate(data)
        errors = {error["path"]: error["message"] for error in caught.exception.errors}
        self.assertEqual(set(errors), {"server.port", "server.log_level", "speech.voices.spanish",
                                       "speech.voices.german", "vad"})
        self.assertEqual(errors["speech.voices.spanish"], "ff_siwis is not a Spanish voice")

    def test_save_checks_the_etag_and_keeps_the_schema_link(self):
        file = copy_settings(self)
        store = SettingsFile(file)
        data, tag = store.read()
        data["server"]["port"] = 12801
        with self.assertRaises(Conflict):
            store.save(data, etag("something older"))
        new_tag = store.save(data, tag)
        saved = json.loads(file.read_text(encoding="utf-8"))
        self.assertEqual((saved["$schema"], saved["server"]["port"]), ("./settings.schema.json", 12801))
        self.assertEqual(new_tag, etag(file.read_text(encoding="utf-8")))

    def test_tools_default_to_enabled_and_validate_strictly(self):
        """A settings.json from before the tools section still loads with every tool enabled."""
        data = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
        del data["tools"]
        loaded = config.validate(data)
        self.assertEqual(loaded.tools.model_dump(), {
            "show": True, "take_photo": True, "search_web": True, "search_provider": "duckduckgo",
        })
        with self.assertRaises(Invalid):
            config.validate({**data, "tools": {"take_photo": "yes"}})
        with self.assertRaises(Invalid):
            config.validate({**data, "tools": {"gestures": False}})


class PromptsTest(unittest.TestCase):
    def test_shipped_prompts_are_valid(self):
        prompts = Prompts(ROOT / "prompts")
        for name, prompt in REGISTRY.items():
            self.assertEqual(check(prompt, prompts[name]), [], name)
        files = {path.relative_to(ROOT / "prompts").with_suffix("").as_posix()
                 for path in (ROOT / "prompts").rglob("*.md")}
        self.assertEqual(files, set(REGISTRY))  # no stray prompt files that nothing reads

    def test_save_validates_and_checks_the_etag(self):
        prompts = make_prompts(self)
        summary = prompts["memory-summary"]
        with self.assertRaisesRegex(Invalid, r"Keep \{messages\}"):
            prompts.save("memory-summary", "Summarize.", etag(summary))
        with self.assertRaisesRegex(Invalid, "literal brace"):
            prompts.save("memory-summary", "Use {braces} here.\n{messages}", etag(summary))
        with self.assertRaisesRegex(Invalid, "Write something"):
            prompts.save("personality", "  \n", etag(prompts["personality"]))
        with self.assertRaises(Conflict):
            prompts.save("personality", "New.", etag("stale"))
        # Braces are only special in prompts with placeholders.
        prompts.save("personality", "Say {hi} like this.\r\n", etag(prompts["personality"]))
        self.assertEqual(prompts.file("personality").read_text(encoding="utf-8"), "Say {hi} like this.\n")
        self.assertEqual(prompts["personality"], "Say {hi} like this.")
        prompts.save("memory-summary", "Write {{notes}}:\n{messages}", etag(summary))
        self.assertEqual(prompts["memory-summary"].format(messages="hi"), "Write {notes}:\nhi")

    def test_reload_keeps_a_deleted_prompt(self):
        prompts = make_prompts(self)
        prompts.file("personality").unlink()
        with self.assertLogs(level="WARNING"):
            prompts.reload()
        self.assertTrue(prompts["personality"])

    def test_hand_edits_meet_the_same_checks(self):
        prompts = make_prompts(self)
        name, before = "memory-summary", prompts["memory-summary"]
        prompts.file(name).write_text(before.replace("{messages}", "{turns}"), encoding="utf-8")
        with self.assertLogs(level="WARNING") as logs:
            prompts.reload()
        self.assertIn("memory-summary.md. Keep {messages}", logs.output[0])
        self.assertEqual(prompts[name], before)
        with self.assertRaisesRegex(PromptError, r"memory-summary\.md\. Keep \{messages\}"):
            Prompts(prompts.folder)  # and the bridge refuses to start on it
        # The page shows the text in use, and saving over the broken file works.
        prompts.save(name, before, etag(prompts[name]))
        self.assertEqual(prompts.file(name).read_text(encoding="utf-8"), before + "\n")

    def test_legacy_nested_prompt_files_still_load_and_save_flat(self):
        folder = temp_folder(self) / "prompts"
        (folder / "local").mkdir(parents=True)
        (folder / "system").mkdir(parents=True)
        (folder / "personality.md").write_text("Custom persona.\n", encoding="utf-8")
        (folder / "local/memory-summary.md").write_text("Old summary:\n{messages}\n", encoding="utf-8")
        (folder / "system/low-battery.md").write_text("Old battery <battery_level>.\n", encoding="utf-8")
        prompts = Prompts(folder)
        self.assertEqual(prompts["memory-summary"], "Old summary:\n{messages}")
        self.assertEqual(prompts["low-battery"], "Old battery <battery_level>.")
        prompts.save("memory-summary", "New summary:\n{messages}", etag(prompts["memory-summary"]))
        self.assertEqual((folder / "memory-summary.md").read_text(encoding="utf-8"), "New summary:\n{messages}\n")
        self.assertEqual(Prompts(folder)["memory-summary"], "New summary:\n{messages}")


if __name__ == "__main__":
    unittest.main()
