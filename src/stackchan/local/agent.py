"""The LangChain agent, with a running summary and the latest photo."""

import asyncio
import contextlib
import itertools
import json
from importlib import import_module

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, SummarizationMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI

from .. import llm
from ..status import announce, row


SUMMARY_AFTER, SUMMARY_KEEP = 6000, 20  # summarize past this many tokens, keeping the last messages word for word
# Tools whose results the model must still answer, even when it spoke before calling them.
ANSWERED_TOOLS = frozenset({"search_web", "take_photo"})
ARG_WIDTH, NOTE_WIDTH = 60, 160  # characters of one argument, and of a result, the log line shows


@contextlib.asynccontextmanager
async def chat_model(config):
    """Open one model client per session and close its connections on this event loop."""
    url, key = llm.endpoint(config.provider, config.base_url)
    # Cold provider imports can stall audio on other sessions for hundreds of milliseconds.
    if config.provider == "anthropic":
        claude = await asyncio.to_thread(import_module, "langchain_anthropic")
        from anthropic import AsyncAnthropic

        async with AsyncAnthropic(base_url=url, api_key=key) as client:
            yield claude.ChatAnthropic(model=config.model, async_client=client, **llm.reasoning_params(config))
        return

    if config.provider == "gemini":
        gemini = await asyncio.to_thread(import_module, "langchain_google_genai")
        model = "models/" + config.model.removeprefix("models/")
        chat = gemini.ChatGoogleGenerativeAI(model=model, api_key=key, base_url=url, vertexai=False,
                                             api_version=llm.GEMINI_API_VERSION, use_interactions_api=False,
                                             **llm.reasoning_params(config))
        async with contextlib.aclosing(chat):
            yield chat
        return

    # Keep state in the bridge's checkpointer. Local servers expose Chat Completions.
    cloud = config.provider == "openai"
    chat = ChatOpenAI(model=config.model, base_url=url, api_key=key, use_responses_api=cloud,
                      store=False if cloud else None, **llm.reasoning_params(config))
    try:
        yield chat
    finally:
        await chat.root_async_client.close()


def summarizer(model, prompt):
    """Fold old turns into a summary once the conversation outgrows a fast prompt."""
    return SummarizationMiddleware(model, trigger=("tokens", SUMMARY_AFTER),
                                   keep=("messages", SUMMARY_KEEP), summary_prompt=prompt)


class Photo(AgentMiddleware):
    """Show the model the newest camera photo, right after its take_photo result, without saving it to memory."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx

    async def awrap_model_call(self, request, handler):
        if not self.ctx.latest_photo:
            return await handler(request)
        messages = list(request.messages)
        for index in range(len(messages) - 1, -1, -1):
            if isinstance(messages[index], ToolMessage) and messages[index].name == "take_photo":
                messages.insert(index + 1, HumanMessage([
                    {"type": "text", "text": "The photo you took:"},
                    {"type": "image_url", "image_url": {"url": self.ctx.latest_photo}},
                ]))
                return await handler(request.override(messages=messages))
        return await handler(request)


class EndAfterSpeak(AgentMiddleware):
    """End the turn once speak() has given the reply, unless a lookup or photo still needs an answer.

    Asked again, the model restates the words it just spoke, and StackChan would say them twice."""

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime):
        results = list(itertools.takewhile(lambda m: isinstance(m, ToolMessage), reversed(state["messages"])))
        spoke = any(result.name == "speak" and result.status != "error" for result in results)
        if spoke and not any(result.name in ANSWERED_TOOLS for result in results):
            return {"jump_to": "end"}
        return None


class ToolLog(AgentMiddleware):
    """Log each tool call once, with its result. A successful speak is left out: its words are logged as the
    reply, as "Heard" is."""

    async def aafter_model(self, state, runtime):
        # create_agent never runs a call whose arguments the model left malformed; it only tells the model.
        for call in state["messages"][-1].invalid_tool_calls:
            args = shorten(call.get("args") or "", ARG_WIDTH)
            announce(row("Tool", f"{call.get('name')}({args})", "Malformed arguments", problem=True))

    async def awrap_tool_call(self, request, handler):
        result = await handler(request)
        if isinstance(result, ToolMessage):
            item = tool_row(request.tool_call["args"], result)
            if item["problem"] or result.name != "speak":
                announce(item)
        return result


def build(model, toolbox, photo, system_prompt, memory, summary):
    # Building is ~1 ms, so each turn gets an agent with whatever tools the robot has reported.
    # EndAfterSpeak goes first so that a finished turn ends before the summary check.
    return create_agent(model, toolbox.langchain_tools(), system_prompt=system_prompt,
                        middleware=[EndAfterSpeak(), ToolLog(), photo, summary], checkpointer=memory)


async def close_interrupted_calls(agent, config):
    """Save a result for every tool call of an interrupted tool step, which the next model call needs.

    The next turn drops the step's unsaved results, so calls that finished are saved with theirs."""
    state = await agent.aget_state(config)
    if not any(task.name == "tools" for task in state.tasks):
        return
    messages = state.values["messages"]
    asked = max(i for i, message in enumerate(messages) if isinstance(message, AIMessage))
    done = {m.tool_call_id: m for m in messages[asked + 1:] if isinstance(m, ToolMessage)}
    await agent.aupdate_state(config, {"messages": [
        done.get(call["id"]) or ToolMessage("Interrupted by the user.", tool_call_id=call["id"], name=call["name"])
        for call in messages[asked].tool_calls]}, as_node="tools")


def shorten(value, width):
    """One line of at most width characters: a drawing's code or an error's trace would swamp the log."""
    text = " ".join(str(value).split())
    return text if len(text) <= width else text[:width - 1] + "…"


def outcome(result):
    """(failed, note) for a tool's ToolMessage. Tools return {"error": ...} when they fail; a call the model got
    wrong comes back with status "error"."""
    if result.status == "error":  # LangGraph's "Error invoking tool 'x' with kwargs {...} with error:\n ... Please fix..."
        detail = result.text.partition(" with error:")[2].removesuffix("Please fix the error and try again.")
        return True, detail or result.text
    try:
        data = json.loads(result.text)
    except ValueError:
        data = None  # speak() returns its words, which "Replied" logs
    if not isinstance(data, dict):
        return False, None
    return bool(data.get("error")), data.get("error") or data.get("message")


def tool_row(args, result):
    """The row logged for a tool call: "Tool: turn_head(yaw=20, pitch=5) — You are turning the head...", a failure
    as a warning."""
    shown = ", ".join(f"{key}={shorten(value, ARG_WIDTH)}" for key, value in args.items())
    failed, note = outcome(result)
    return row("Tool", f"{result.name}({shown})", shorten(note, NOTE_WIDTH) if note else None, problem=failed)
