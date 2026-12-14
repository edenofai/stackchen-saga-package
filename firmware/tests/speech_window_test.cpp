#include "speech_window.h"

#include <cassert>

int main() {
    using Action = SpeechWindow::Action;
    SpeechWindow gate;
    constexpr size_t frame = 160;  // 10 ms at 16 kHz
    assert(gate.Advance(true, 0) == Action::Skip);
    for (int i = 0; i < 6000; ++i) {
        assert(gate.Advance(false, frame) == Action::Skip);
    }

    // A pause between "Hi" and "Adam" stays inside a single window.
    assert(gate.Advance(true, frame) == Action::Begin);
    assert(gate.Advance(false, 3200) == Action::Continue);
    assert(gate.Advance(true, frame) == Action::Continue);
    assert(gate.Advance(false, 6400) == Action::Continue);
    assert(gate.Advance(false, frame) == Action::Skip);

    // Noise classified as speech cannot continuously run the model.
    assert(gate.Advance(true, frame) == Action::Begin);
    for (int i = 1; i < 200; ++i) {
        assert(gate.Advance(true, frame) == Action::Continue);
    }
    assert(gate.Advance(true, frame) == Action::Skip);
    assert(gate.Advance(false, 6399) == Action::Skip);
    assert(gate.Advance(true, frame) == Action::Skip);
    assert(gate.Advance(false, 6400) == Action::Skip);
    assert(gate.Advance(true, frame) == Action::Begin);

    // On overflow never stitch discontinuous samples together.
    gate.DropUntilQuiet();
    assert(gate.Advance(true, frame) == Action::Skip);
    assert(gate.Advance(false, 6400) == Action::Skip);
    assert(gate.Advance(true, frame) == Action::Begin);
    assert(gate.Advance(false, 6400) == Action::Continue);
    gate.DropUntilQuiet();  // a full queue on the final tail frame
    assert(gate.Advance(true, frame) == Action::Begin);
    gate = {};
    assert(gate.Advance(false, frame) == Action::Skip);
}
