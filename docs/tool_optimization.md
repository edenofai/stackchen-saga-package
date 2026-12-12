# Tool optimization v1 implementation plan

## Goal and scope

Give Local and Realtime the same smaller set of model-facing tools while preserving the robot's existing behavior. Implement v1 in the Python bridge, prompts, and tests. Use the existing Saga firmware commands and retain the current search, sleep, and battery reactions.

## Tool contract

| Tool | V1 behavior |
| --- | --- |
| `express` | Replaces `show_emotion`, `nod`, and `shake_head`. Provide at least one of `emotion` and `gesture`. A single call can change the face and start one gesture. |
| `turn_head(yaw, pitch)` | Replaces the model-facing `look` name. Uses absolute integer degrees, yaw from −128 to 128 and pitch from 5 to 85. Negative yaw points to the robot's left. Center is `yaw=0, pitch=5`. |
| `take_photo()` | Captures from the current head pose. Keep the existing one-attempt-per-user-turn limit and image delivery in both backends. |
| `search_web(query)`, `end_conversation()` | Keep the current tool contracts and availability rules. |

A fully equipped device with every tool enabled and search configured exposes those five tools. Expressions and gestures are independent. The model chooses based on context and explicit requests, including when to use `emotion="neutral"`. Omit `emotion` for a gesture alone, omit `gesture` for a face change alone, and skip `express` when neither action is needed.

The model supplies the requested action order. Keep the existing head lock to serialize movement and capture. A user turn can include several ordered `express` calls in one tool round or across rounds. After firmware acknowledges the start, a gesture can overlap speech and finish even if the user interrupts the reply. Later head and camera actions wait for it. Preserve current timeout and abort cleanup for a gesture whose start is still pending.

## Implementation order

### 1. Add the shared expression tool

Add `src/stackchan/tools/express.py` with a native LangChain `@tool` and a `ToolArgs` schema. Accept `neutral`, `happy`, `angry`, `sad`, `sleepy`, and `doubtful` for `emotion`, and `nod` and `shake_head` for `gesture`, subject to availability in step 2. Reject empty calls, unknown fields, and unavailable values before running either action.

- Move the explicit face update from the former `show_emotion` tool. Keep the existing `ctx.faces` and `ctx.looked_up` bookkeeping so a model-selected face takes precedence over search cleanup. Omitting `emotion` skips the update and bookkeeping.
- Route physical gestures through `ctx.head.gesture(gesture)` and the existing `NATIVE_GESTURES` mapping in [`_head.py`](../src/stackchan/tools/_head.py). Reuse its start acknowledgment and background completion handling. Omitting `gesture` skips the motor call.
- Use the existing model-facing `message` and structured error conventions. Acknowledge a face update once sent and a gesture once the firmware confirms its start. If the face update succeeds and the gesture fails, report both outcomes. Keep cancellation propagation.

### 2. Wire the tool into selection and schema export

In [`tools/__init__.py`](../src/stackchan/tools/__init__.py), replace the three standalone tools with the shared expression tool. Use one capability-aware factory for `Toolbox.langchain_tools()` and `tool_specs()` so Local, Realtime, and Admin get the same argument choices for the same inputs.

| Inputs | Exposed choices |
| --- | --- |
| `tools.show_emotion` enabled | All face choices |
| `tools.show_emotion` disabled | Omit `emotion` |
| `tools.gestures` enabled and the device reports gesture endpoints | The gestures the device reports |
| No available gestures | Omit `gesture` |
| Neither face changes nor gestures available | Omit `express` |

Bind against the device's current capabilities. [Realtime](../src/stackchan/realtime/conversation.py) publishes tools before discovery and refreshes them afterward. Include both gesture endpoints in `ALL_DEVICE_TOOLS` for the device-free [Admin preview](../src/stackchan/admin/console.py). Keep the saved `show_emotion`, `gestures`, and `look` settings and their existing behavior. Remove the old factories once their references have migrated.

### 3. Rename the head tool and update guidance

- In [`tools/head.py`](../src/stackchan/tools/head.py), expose `turn_head` and document the bounds, direction, and center in its schema. Reuse the existing `HeadController.look()` path and its response and settling behavior. Keep `turn_head` gated by `settings.tools.look` and the existing head endpoint.
- In [`prompts/personality.md`](../prompts/personality.md), replace the old tool names and duplicate gesture rules. Keep greetings happy when a face change is available. Put gesture guidance in the `express` schema so the model can use a nod for agreement or confirmation, and a shake for disagreement or refusal. Tell the model to call actions in the order requested and acknowledge physical actions only when the tool result supports the claim.
- Keep the current photo paths in [`tools/camera.py`](../src/stackchan/tools/camera.py), the [Local photo middleware](../src/stackchan/local/agent.py), and [Realtime](../src/stackchan/realtime/conversation.py). `take_photo()` has no aiming arguments. `turn_head` never triggers the camera.

## Verification

Run the existing [bridge test suite](../README.md#behind-the-story) before and after the change from the repository root.

```sh
uv run --locked python -m unittest discover -s tests -v
```

The pre-v1 suite still expected bridge-side validation for blank and 401-character search queries. The updated test checks the current behavior of trimming and forwarding the query. [Search tool](../src/stackchan/tools/search.py) · [Tools tests](../tests/test_tools.py)

| Existing tests | Acceptance checks |
| --- | --- |
| [`test_tools.py`](../tests/test_tools.py) | Face-only, gesture-only, and combined calls work. Empty calls and invalid or disabled choices send nothing to the robot. Cover partial gesture failure, independent settings, and a device that advertises only one gesture. |
| [`test_gestures.py`](../tests/test_gestures.py) | Preserve start acknowledgment, lock ordering, and timeout cleanup. Interrupting a reply leaves a started gesture running. |
| [`test_local.py`](../tests/test_local.py) and [`test_realtime.py`](../tests/test_realtime.py) | Both backends execute and report the new tools. A nod followed by a shake finishes in order. Preserve photo delivery, search-face cleanup, and speech during a gesture. Verify Realtime's tool refresh after discovery. |
| [`test_admin.py`](../tests/test_admin.py) | The preview shows the new tool names and reflects face and gesture toggles independently, with the saved `look` key still controlling `turn_head`. |

Spot-check on existing Saga firmware in Local and Realtime.

| Say | Expect |
| --- | --- |
| “Nod, then shake your head.” | Both gestures finish in the requested order. |
| “Turn right and nod.” | The head turns first and nods from the new pose. |
| “What am I holding?” with the head off-center | The photo uses the current pose. |
| “Turn left and tell me what you see.” Then try “Take a photo, then turn left.” | The capture runs after the turn in the first request and before it in the second. |
| “Back to center.” | The head turns to `yaw=0, pitch=5`. |

Use behavior parity as the v1 acceptance criterion. Record repeatable action-selection or ordering misses from the spot checks before revisiting the tool design.
