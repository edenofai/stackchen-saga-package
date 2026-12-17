"""Regression checks against the firmware that ESP-IDF compiles and the patch shipped from it."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "firmware/main"
XIAOZHI = ROOT / "firmware/xiaozhi-esp32/main"


class SagaReleaseTest(unittest.TestCase):
    def test_distributed_patch_matches_firmware(self):
        subprocess.run([sys.executable, ROOT / "tools/generate_saga_patch.py", "--check"], check=True)

    def test_dependency_fetch_keeps_the_vendored_xiaozhi(self):
        repos = json.loads((ROOT / "firmware/repos.json").read_text())
        self.assertNotIn("xiaozhi-esp32", [repo["path"] for repo in repos])

    def test_playback_priority_and_capacity(self):
        audio = (XIAOZHI / "audio/audio_service.cc").read_text()
        for task in ("opus_codec", "audio_output"):
            self.assertRegex(audio, rf'"{task}",[^,]+, this, 5, &{task}_task_handle_\);')
        header = (XIAOZHI / "audio/audio_service.h").read_text()
        self.assertRegex(header, r"#define MAX_PLAYBACK_TASKS_IN_QUEUE 4\b")

    def test_wake_detection_only_in_standby(self):
        app = (XIAOZHI / "application.cc").read_text()
        handler = app.split("void Application::HandleWakeWordDetectedEvent()", 1)[1].split("\n}", 1)[0]
        self.assertIn("if (GetDeviceState() == kDeviceStateIdle)", handler)
        self.assertNotIn("AbortSpeaking", handler)
        change = app.split("void Application::HandleStateChangedEvent()", 1)[1].split("\n}", 1)[0]
        self.assertIn("new_state != kDeviceStateIdle && audio_service_.IsWakeWordRunning()", change)
        self.assertIn("EnableWakeWordDetection(false)", change.split("switch (new_state)", 1)[0])
        idle = change.split("case kDeviceStateIdle:", 1)[1].split("break;", 1)[0]
        self.assertIn("EnableWakeWordDetection(true)", idle)
        self.assertNotIn("EnableWakeWordDetection(", change.split(idle, 1)[1])

    def test_negotiates_lip_sync_by_the_name_the_bridge_answers(self):
        protocol = (XIAOZHI / "protocols/websocket_protocol.cc").read_text()
        self.assertIn('cJSON_AddBoolToObject(features, "saga_viseme_v1", true);', protocol)

    def test_wake_word_reaches_the_bridge_in_place_of_the_chime(self):
        app = (XIAOZHI / "application.cc").read_text()
        invoke = app.split("void Application::ContinueWakeWordInvoke(", 1)[1].split("\n}", 1)[0]
        self.assertIn("PrepareBridge([this, wake_word]() { ContinueWakeWordInvoke(wake_word); });", app)
        self.assertNotIn('display->SetChatMessage("system", wake_word.c_str());', invoke)
        compiled = invoke.split("#endif", 1)[1]  # Saga builds without SEND_WAKE_WORD_DATA
        self.assertIn("protocol_->SendWakeWordDetected(wake_word);", compiled)
        self.assertNotIn("play_popup_on_listening_", compiled)
        begin = app.split("void Application::BeginWakeWordInvoke(", 1)[1].split("\n}", 1)[0]
        self.assertIn("#if CONFIG_SEND_WAKE_WORD_DATA\n    audio_service_.EncodeWakeWord();\n#endif", begin)

    def test_waiting_face_and_wake_feedback(self):
        display = (BOARD / "hal/board/stackchan_display.cc").read_text()
        neutral = display.split('if (strcmp(emotion, "neutral") == 0)', 1)[1].split("} else", 1)[0]
        self.assertIn("hal_bridge::is_xiaozhi_idle() ? Emotion::Sleepy : Emotion::Neutral", neutral)
        self.assertNotIn("setSpeech", neutral)
        self.assertNotIn("SetIdleModifiers(false)", neutral)
        self.assertIn('avatar.setSpeech("Zzz…")', display.split("else if (sleepy)", 1)[1])
        app = (XIAOZHI / "application.cc").read_text()
        self.assertIn("PrepareBridge([this, mode]() { SetListeningMode(mode); });", app)
        opening = app.split("bool Application::OpenAudioChannelForWake()", 1)[1].split("\n}", 1)[0]
        before, after = opening.split("if (!protocol_->OpenAudioChannel())", 1)
        self.assertIn('display->SetEmotion("tired");', before)
        self.assertIn('display->SetChatMessage("system", "......");', before)
        self.assertIn('display->SetChatMessage("system", "");', after)
        self.assertIn("SetDeviceState(kDeviceStateIdle)", after)
        listening = app.split("case kDeviceStateListening:", 1)[1].split("break;", 1)[0]
        self.assertIn("pending_listening_start_ = true;", listening)
        self.assertIn("StartListeningAudio();", listening)
        start = app.split("void Application::StartListeningAudio()", 1)[1].split("\n}", 1)[0]
        self.assertIn("display->SetStatus(Lang::Strings::LISTENING);", start)
        self.assertIn('display->SetEmotion("neutral");', start)

    def test_bridge_connect_retries_before_reporting_the_error(self):
        protocol = (XIAOZHI / "protocols/websocket_protocol.cc").read_text()
        opening = protocol.split("bool WebsocketProtocol::OpenAudioChannel()", 1)[1].split("\n}", 1)[0]
        self.assertIn("inline constexpr int kBridgeRetryDelaysSec[] = {5, 10, 30};",
                      (XIAOZHI / "protocols/protocol.h").read_text())
        self.assertIn("const int kRetries = std::size(kBridgeRetryDelaysSec);", opening)
        retry = opening.split("for (;; ++retry) {", 1)[1].split("\n    }", 1)[0]
        self.assertIn("websocket_->Connect(", retry)
        # Only the failure after the last retry raises the error; earlier ones show the notice and wait.
        self.assertEqual(opening.count("SetError(Lang::Strings::SERVER_NOT_CONNECTED"), 1)
        last = retry.index("if (discovered || retry == kRetries) {")
        self.assertLess(last, retry.index("if (!discovered) {"))
        self.assertLess(retry.index("if (!discovered) {"),
                        retry.index("SetError(Lang::Strings::SERVER_NOT_CONNECTED, url);"))
        self.assertLess(retry.index("return false;"), retry.index("Lang::Strings::BRIDGE_RETRY"))
        self.assertIn("vTaskDelay(pdMS_TO_TICKS(delay_sec * 1000));", retry)
        strings = json.loads((XIAOZHI / "assets/locales/en-US/language.json").read_text())["strings"]
        self.assertEqual(strings["BRIDGE_RETRY"].count("%d"), 3)  # retry, retries, seconds

    def test_paired_wake_retries_the_whole_lookup_and_handshake(self):
        app = (XIAOZHI / "application.cc").read_text()
        lookup = app.split("void Application::PrepareBridge(", 1)[1].split("\n}", 1)[0]
        self.assertIn("stackchan::bridge::Resolve(job->key, job->cached)", lookup)
        self.assertIn("FinishBridgeLookup({}, std::move(pending), retry);", lookup)
        finish = app.split("void Application::FinishBridgeLookup(", 1)[1].split("\n}", 1)[0]
        attempt, backoff = finish.split("if (retry < retries)", 1)
        self.assertIn("if (!route.address.empty() || !pairing_.required)", attempt)
        self.assertIn("if (OpenAudioChannelForWake())", attempt)
        self.assertNotIn("MAIN_EVENT_ERROR", attempt)
        self.assertIn("kBridgeRetryDelaysSec[retry]", backoff)
        self.assertIn("Lang::Strings::BRIDGE_RETRY", backoff)
        self.assertLess(backoff.index("PrepareBridge(std::move(resume), retry + 1)"),
                        backoff.index("MAIN_EVENT_ERROR"))
        self.assertNotIn("vTaskDelay", lookup + finish)

    def test_boot_without_the_gateway_uses_the_saved_bridge_settings(self):
        app = (XIAOZHI / "application.cc").read_text()
        startup = app.split("void Application::CheckNewVersion() {", 1)[1].split("\n}", 1)[0]
        self.assertIn("const int MAX_RETRY = std::size(kBridgeRetryDelaysSec);", startup)
        self.assertIn("const int retry_delay = kBridgeRetryDelaysSec[retry_count++];", startup)
        self.assertNotIn("retry_delay *= 2", startup)
        choice = app.split("void Application::InitializeProtocol() {", 1)[1].split("protocol_->OnConnected(", 1)[0]
        compiled = "\n".join(line for line in choice.splitlines() if not line.lstrip().startswith("//"))
        self.assertEqual(compiled.count("std::make_unique<MqttProtocol>()"), 1)  # only when the gateway asks
        self.assertIn("std::make_unique<WebsocketProtocol>()", compiled.rsplit("} else {", 1)[1])

    def test_preserves_mouth_animation_for_plain_notifications(self):
        display = " ".join((BOARD / "hal/board/stackchan_display.cc").read_text().split())
        self.assertIn("speaking && (Application::GetInstance().GetDeviceState() == kDeviceStateNotifying || "
                      "!lipsync::Visemes().enabled())", display)
        self.assertIn("else if (!animate_mouth && speaking_modifier_id_ >= 0) { "
                      "stackchan.removeModifier(speaking_modifier_id_); avatar.mouth().setWeight(0);", display)

    def test_only_completed_playback_consumes_a_battery_warning(self):
        app = " ".join((XIAOZHI / "application.cc").read_text().split())
        self.assertIn("if (success) { battery_warnings_.spoken_stage = battery_warnings_.stage; "
                      "++battery_reminders_played_;", app)
        self.assertEqual(app.count("battery_warnings_.spoken_stage ="), 1)

    def test_bounds_servo_reads_before_touching_the_bus(self):
        servo = " ".join((BOARD / "stackchan/motion/servo.cpp").read_text().split())
        self.assertIn("else if (_auto_torque_release_enabled && now - _last_torque_check_tick >= 250) { "
                      "_last_torque_check_tick = now; if (getTorqueEnabled() && !isMoving()) {", servo)

    def test_startup_skips_login_message_and_automatic_upgrade(self):
        app = (XIAOZHI / "application.cc").read_text()
        startup = app.split("void Application::CheckNewVersion() {", 1)[1].split("\n}", 1)[0]
        protocol = app.split("void Application::InitializeProtocol() {", 1)[1].split("\n}", 1)[0]
        self.assertNotIn("LOADING_PROTOCOL", protocol)
        self.assertNotIn("UpgradeFirmware(", startup)
        self.assertIn("ota_->CheckVersion()", startup)
        self.assertIn("ota_->MarkCurrentVersionValid()", startup)
