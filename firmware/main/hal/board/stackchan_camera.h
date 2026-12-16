#pragma once
#include "esp_video.h"

// EspVideo owns capture, format handling, preview, JPEG and HTTP upload.
// StackChan adds shutter behavior and streaming without an LCD preview.
class StackChanCamera : public EspVideo {
public:
    using EspVideo::EspVideo;

    bool Capture() override;
    bool StreamCaptures();

#ifdef CONFIG_STACKCHAN_CAMERA_BENCHMARK
    void SetExplainUrl(const std::string& url, const std::string& token) override;
    bool StartBenchmark(int seconds, int fps);

private:
    std::mutex benchmark_mutex_;
    std::string benchmark_url_, benchmark_token_;
    bool benchmark_running_ = false;

public:
#endif

    auto TryLockFrame()
    {
        return std::unique_lock<std::recursive_mutex>(capture_mutex_, std::try_to_lock);
    }
    const uint8_t* GetFrameData() const
    {
        return frame_.data;
    }
    size_t GetFrameSize() const
    {
        return frame_.len;
    }
    int GetFrameWidth() const
    {
        return frame_.width;
    }
    int GetFrameHeight() const
    {
        return frame_.height;
    }
    int GetFrameFormat() const
    {
        return frame_.format;
    }
};
