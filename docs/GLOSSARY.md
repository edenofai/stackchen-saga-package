# StackChan glossary

**Stock firmware** is M5Stack’s firmware for StackChan. Its AI.AGENT app can carry on a voice conversation with the bridge when its OTA URL points there.

**XiaoZhi protocol** is the connection protocol AI.AGENT uses to exchange audio and device messages with its configured voice server.

**Current date and time** is the bridge’s clock reading for the current user turn, expressed in the robot’s configured timezone. The bridge’s timezone applies when the robot’s timezone is unavailable or invalid. The model uses this reading to interpret phrases like “today” and “tomorrow morning.”

**Session** is one WebSocket connection between a robot and the bridge. A reconnect starts a new session and can resume the same Local conversation.

**User turn** starts when the bridge accepts one user utterance or wake-word greeting. StackChan's reply to that input can span several model calls and tool calls within the same user turn.

**Tool message** (`ToolMessage`) is the result of a tool call that LangChain returns to the Local model. It carries the tool’s output and the ID of the call it answers.

**Tool round** is a model response that requests one or more tools, together with the results of those calls. A user turn can contain multiple tool rounds.

**Spoken acknowledgment** is an optional mention of a tool outcome in StackChan’s reply. The model decides whether and how to acknowledge the action from the tool feedback. For a gesture, the reply can overlap the movement.

**Gesture** is a brief head movement, such as a nod or shake. When a gesture completes normally, the head returns to its starting pose.
