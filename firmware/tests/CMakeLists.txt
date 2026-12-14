cmake_minimum_required(VERSION 3.16)

project(stackchan_firmware_tests LANGUAGES CXX)

enable_testing()

add_executable(speech_window_test speech_window_test.cpp)
target_include_directories(speech_window_test PRIVATE ../xiaozhi-esp32/main/audio/wake_words)
target_compile_features(speech_window_test PRIVATE cxx_std_17)
add_test(NAME speech_window_test COMMAND speech_window_test)

add_executable(motion_math_test
    motion_math_test.cpp
    ../main/stackchan/motion/motion_math.cpp
)

target_include_directories(motion_math_test PRIVATE
    ../main
)

target_compile_features(motion_math_test PRIVATE cxx_std_17)

add_test(NAME motion_math_test COMMAND $<TARGET_FILE:motion_math_test>)

add_executable(lipsync_test lipsync_test.cpp ../main/stackchan/lipsync/face.cpp)
target_include_directories(lipsync_test PRIVATE ../main)
target_compile_features(lipsync_test PRIVATE cxx_std_17)
add_test(NAME lipsync_test COMMAND lipsync_test)

add_executable(battery_warnings_test battery_warnings_test.cpp)
target_include_directories(battery_warnings_test PRIVATE ../main)
target_compile_features(battery_warnings_test PRIVATE cxx_std_17)
add_test(NAME battery_warnings_test COMMAND battery_warnings_test)

# The servo tests use the same animation library as the device (installed by fetch_repos.py).
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../components/smooth_ui_toolkit/CMakeLists.txt")
    set(SMOOTH_UI_TOOLKIT_BUILD_EXAMPLE OFF)
    set(SMOOTH_UI_TOOLKIT_BUILD_TEST OFF)
    add_subdirectory(../components/smooth_ui_toolkit smooth_ui_toolkit)
    find_package(Threads REQUIRED)
    add_executable(head_gesture_test head_gesture_test.cpp ../main/stackchan/motion/servo.cpp
                   ../main/stackchan/motion/motion.cpp ../main/stackchan/motion/motion_math.cpp)
    target_compile_features(head_gesture_test PRIVATE cxx_std_17)
    target_include_directories(head_gesture_test PRIVATE stubs ../main)
    target_link_libraries(head_gesture_test PRIVATE smooth_ui_toolkit Threads::Threads)
    add_test(NAME head_gesture_test COMMAND head_gesture_test)
endif()

# Both the review images and the eye tests use the rasterizer compiled into the device.
add_library(saga_eye_art STATIC
    ../main/stackchan/avatar/skins/saga/eye_art.cpp
    ../main/stackchan/lipsync/face.cpp)
target_include_directories(saga_eye_art PUBLIC ../main)
target_compile_features(saga_eye_art PUBLIC cxx_std_17)
add_executable(saga_eye_test saga_eye_test.cpp)
target_link_libraries(saga_eye_test PRIVATE saga_eye_art)
add_test(NAME saga_eye_test COMMAND saga_eye_test)
add_executable(saga_face_preview saga_face_preview.cpp)
target_link_libraries(saga_face_preview PRIVATE saga_eye_art)
