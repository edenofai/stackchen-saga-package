#include "stackchan_camera.h"
#include "assets/assets.h"
#include "hal_bridge.h"
#include <hal/hal.h>
#include <stackchan/stackchan.h>

bool StackChanCamera::Capture()
{
    auto& hal = GetHAL();
    auto& motion = GetStackChan().motion();
    const auto start = hal.millis();
    while (hal.millis() - start < 6000u) {
        std::unique_lock<std::mutex> hold;
        {
            LvglLockGuard lock;
            hold = motion.tryHoldStillForPhoto();
        }
        if (hold) {
            // Hold the head for 200 ms after the first idle read so vibration can settle.
            hal.delay(200);
            {
                LvglLockGuard lock;
                if (motion.isMoving()) continue;
            }
            hal_bridge::app_play_sound(OGG_CAMERA_SHUTTER);
            return EspVideo::Capture();  // Discards queued frames while the head is held still.
        }
        hal.delay(20);
    }
    return false;
}

bool StackChanCamera::StreamCaptures()
{
    return CaptureFrame(false, 0);
}

#ifdef CONFIG_STACKCHAN_CAMERA_BENCHMARK
#include <application.h>
#include <esp_http_client.h>
#include <esp_timer.h>

namespace {
struct Benchmark {
    StackChanCamera* camera;
    std::string url;
    std::string token;
    int seconds;
    int fps;
    int64_t start;
};
}  // namespace

void StackChanCamera::SetExplainUrl(const std::string& url, const std::string& token)
{
    EspVideo::SetExplainUrl(url, token);
    std::lock_guard lock(benchmark_mutex_);
    // Only the dedicated recorder advertises this route. A normal session disarms the test.
    benchmark_url_ = url.find("/xiaozhi/benchmark/") != std::string::npos ? url : "";
    benchmark_token_ = token;
}

bool StackChanCamera::StartBenchmark(int seconds, int fps)
{
    std::lock_guard lock(benchmark_mutex_);
    if (benchmark_running_ || benchmark_url_.empty() || benchmark_token_.empty() ||
        Application::GetInstance().GetDeviceState() != kDeviceStateListening)
        return false;

    auto* job = new Benchmark{this, benchmark_url_, benchmark_token_, seconds, fps, esp_timer_get_time()};
    auto worker = [](void* arg) {
        auto* job = static_cast<Benchmark*>(arg);
        auto* camera = job->camera;
        esp_http_client_config_t config{};
        config.url = job->url.c_str();
        config.method = HTTP_METHOD_POST;
        config.timeout_ms = 2000;
        config.disable_auto_redirect = true;
        auto http = esp_http_client_init(&config);
        if (http) {
            esp_http_client_set_header(http, "Authorization", ("Bearer " + job->token).c_str());
            esp_http_client_set_header(http, "Content-Type", "image/jpeg");
            const int64_t deadline = job->start + job->seconds * 1000000LL;
            const int64_t interval = job->fps ? 1000000 / job->fps : 0;
            int64_t next = job->start;
            while (Application::GetInstance().GetDeviceState() == kDeviceStateListening) {
                const auto now = esp_timer_get_time();
                if (now >= deadline || next >= deadline) break;
                if (now < next) {
                    vTaskDelay(1);
                    continue;
                }
                {
                    std::lock_guard guard(camera->benchmark_mutex_);
                    if (camera->benchmark_token_ != job->token) break;
                }
                if (interval) next += ((now - next) / interval + 1) * interval;
                auto frame = camera->TryLockFrame();
                // DVP has one queued buffer. Return it before waiting for a fresh exposure.
                if (!frame.owns_lock() || !camera->CaptureFrame(false, 1)) break;
                const auto captured = esp_timer_get_time();
                if (captured >= deadline) break;
                uint8_t* data = nullptr;
                size_t size = 0;
                auto& raw = camera->frame_;
                bool ok = image_to_jpeg(raw.data, raw.len, raw.width, raw.height, raw.format, 50, &data, &size);
                frame.unlock();
                std::unique_ptr<uint8_t, decltype(&std::free)> jpeg(data, &std::free);
                if (!ok || !data || !size) break;
                auto stamp = std::to_string(captured - job->start);
                if (esp_http_client_set_header(http, "X-Frame-Us", stamp.c_str()) != ESP_OK ||
                    esp_http_client_set_post_field(http, reinterpret_cast<char*>(data), size) != ESP_OK ||
                    esp_http_client_perform(http) != ESP_OK || esp_http_client_get_status_code(http) != 204)
                    break;
            }
            esp_http_client_cleanup(http);
        }
        {
            std::lock_guard guard(camera->benchmark_mutex_);
            camera->benchmark_running_ = false;
        }
        delete job;
        vTaskDelete(nullptr);
    };
    if (xTaskCreate(worker, "camera_test", 8192, job, 1, nullptr) != pdPASS) {
        delete job;
        return false;
    }
    benchmark_running_ = true;
    return true;
}
#endif
