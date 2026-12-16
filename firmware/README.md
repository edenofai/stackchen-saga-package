# Build and install Saga firmware

Saga targets the M5Stack StackChan ESP32-S3. Use ESP-IDF 6.1 and run the following commands from `firmware/`. The dependency script installs the component versions in `repos.json`. [ESP-IDF setup](https://docs.espressif.com/projects/esp-idf/en/v6.1/esp32s3/index.html)

```sh
python3 fetch_repos.py
```

For a robot with factory assets installed, add `CONFIG_FLASH_NONE_ASSETS=y` to `sdkconfig.defaults.local`. If you reuse an existing `sdkconfig`, check that `CONFIG_SPIRAM_ALLOW_BSS_SEG_EXTERNAL_MEMORY=y` is enabled.

```sh
idf.py reconfigure
ninja -C build lang_header
idf.py app
python ../tools/verify_saga_image.py build/stack-chan.bin
```

The build checks speech priority and idle servo polling. The image verifier checks the resulting StackChan binary and prints its SHA-256.

## Install on the robot

Back up the flash and identify the active OTA slot. Write the verified `build/stack-chan.bin` to the inactive slot, read it back, and compare those bytes with the same file before selecting that slot for boot. Reboot with the bridge running and open **AI.AGENT** so the robot can confirm the installation. [ESP-IDF OTA tool](https://github.com/espressif/esp-idf/blob/v6.1/components/app_update/otatool.py)

## Run the firmware tests

After fetching dependencies, run the gesture, motion math, lip-sync, battery and drawing parser tests on your computer.

```sh
cmake -S tests -B build/host-tests
cmake --build build/host-tests
ctest --test-dir build/host-tests --output-on-failure
```

To exercise native drawing, tap dismissal, replacement and expiry with a simulated display, add `-DSTACKCHAN_LVGL_DIR="$PWD/managed_components/lvgl__lvgl"` to the first CMake command after configuring ESP-IDF.

For a hardware check, ask Adam to draw a chart while speaking and nodding. Check that the voice stays continuous, the head moves smoothly, tapping the chart restores the face without stopping speech, and an untouched chart expires. Repeat with a silent drawing, then disconnect the bridge and check that the face returns.

The host build also renders the Saga face at the LCD’s native 320 × 240 resolution. For example, from `firmware/`:

```sh
build/host-tests/saga_face_preview sad 120 > build/sad-quiver.pgm
build/host-tests/saga_face_preview neutral:angry 100 > build/cut.pgm
```

Choose `neutral`, `happy`, `angry`, `sad`, `thinking`, `tired`, or `sleepy` (asleep). The second argument is milliseconds since the emotion was set. `from:to` shows a change: the face rests on `from` and switches to `to` at 0 ms. Sleep starts immediately with closed eyes and a resting mouth. For other changes, the lids shut by 80 ms, the look swaps at 100 ms, and the eyes reopen by 280 ms. The display tints these grayscale frames honey amber. Happy’s squint (200 ms), Sad’s quiver (120 ms), and Tired’s slow blink (800 ms) play once on entry. From 5000 ms Tired’s lids sink and catch themselves every 7 s. While waiting for a wake word, the face rises eight pixels and settles every 4.2 s. Only power saving adds the “Zzz…” bubble. Neutral blinks from 5200 ms after uneven gaps of 3.3–7 s, some of them doubles; the pattern repeats every 83.72 s. Thinking glances up and back every 3.6 s. Happy, Angry and Sad hold their resting poses. In standby, the configured idle movement level controls the interval between gentle head turns.

[`docs/saga-face/`](../docs/saga-face/index.html) shows the same faces in a browser, animated, from a JavaScript copy of this code, and is where design proposals for the face are reviewed before they go on the robot.
