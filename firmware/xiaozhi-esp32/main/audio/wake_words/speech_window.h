#pragma once

#include <cstddef>

// Only the AFE fetch task advances this gate. Count 16 kHz samples, not scheduler ticks.
class SpeechWindow {
public:
    enum class Action { Skip, Begin, Continue };

    Action Advance(bool speech, size_t samples) {
        if (!samples) {
            return Action::Skip;
        }
        if (speech) {
            quiet_ = 0;
        } else {
            if (quiet_ >= kTail) {
                return Action::Skip;
            }
            quiet_ += samples;
        }

        // Long speech or a full queue must not keep the recognizer permanently busy.
        const bool begin = remaining_ == kLimit;
        const bool feed = remaining_ > 0;
        remaining_ = samples < remaining_ ? remaining_ - samples : 0;
        if (quiet_ >= kTail) {
            remaining_ = kLimit;
        }
        return !feed ? Action::Skip : begin ? Action::Begin : Action::Continue;
    }

    void DropUntilQuiet() {
        if (quiet_ < kTail) {
            remaining_ = 0;
        }
    }

private:
    static constexpr size_t kLimit = 16000 * 2;
    static constexpr size_t kTail = 16000 * 400 / 1000;
    size_t quiet_ = kTail;
    size_t remaining_ = kLimit;
};
