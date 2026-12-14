/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
#pragma once

namespace stackchan::avatar {

enum class Emotion {
    Neutral = 0,
    Happy,
    Angry,
    Sad,
    Doubt,
    Sleepy,  // closed eyes in wake-word standby and power save
    Tired,   // awake, with heavy lids
};

}  // namespace stackchan::avatar
