#pragma once

#include <esp_afe_sr_iface.h>
#include <freertos/queue.h>

#include "custom_wake_word.h"
#include "speech_window.h"

// AFE never waits for MultiNet. One worker owns the model, including its partial input frame.
class SpeechWakeWord final : public CustomWakeWord {
public:
    ~SpeechWakeWord() override;
    bool Initialize(AudioCodec* codec, srmodel_list_t* models) override;
    void Start() override;
    void Stop() override;
    void OnWakeWordDetected(std::function<void(const std::string&)> callback) override;
    void FeedFrame(const afe_fetch_result_t& frame);

private:
    struct Block {
        uint32_t session;
        uint16_t count;
        bool begin;
        int16_t data[256];
    };

    QueueHandle_t queue_ = nullptr;
    TaskHandle_t worker_ = nullptr;
    // Odd sessions are listening. Every disable invalidates already queued frames and results.
    std::atomic<uint32_t> session_{0};
    std::atomic<uint32_t> match_{0};
    uint32_t input_session_ = 0;
    uint32_t worker_session_ = 0;
    SpeechWindow window_;
    std::function<void(const std::string&)> callback_;

    bool Enqueue(const int16_t* data, size_t count, bool& begin);
    void Run();
};
