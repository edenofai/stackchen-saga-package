"""The LangChain agent, with a running summary and the latest photo."""

import asyncio
import contextlib
import itertools
from importlib import import_module

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, SummarizationMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI

from .. import llm


SUMMARY_AFTER, SUMMARY_KEEP = 6000, 20  # summarize past this many tokens, keeping the last messages word for word
# Tools whose results the model must still answer, even when it spoke before calling them.
ANSWERED_TOOLS = frozenset({"search_web", "take_photo"})


@contextlib.asynccontextmanager
async def chat_model(config):
    """Open one model client per session and close its connections on this event loop."""
    url, key = llm.endpoint(config.provider, config.base_url)
    # Cold provider imports can stall audio on other sessions for hundreds of milliseconds.
    if config.provider == "anthropic":
        claude = await asyncio.to_thread(import_module, "langchain_anthropic")
        from anthropic import AsyncAnthropic

        async with AsyncAnthropic(base_url=url, api_key=key) as client:
            yield claude.ChatAnthropic(model=config.model, async_client=client)
        return

    if config.provider == "gemini":
        gemini = await asyncio.to_thread(import_module, "langchain_google_genai")
        # A bare ID lets the Google SDK prepend a Vertex publisher path from the environment.
        model = "models/" + config.model.removeprefix("models/")
        chat = gemini.ChatGoogleGenerativeAI(model=model, api_key=key, base_url=url, vertexai=False,
                                             api_version=llm.GEMINI_API_VERSION, use_interactions_api=False)
        async with contextlib.aclosing(chat):
            yield chat
        return

    if config.provider == "openai":
        # Keep conversation state in the bridge's checkpointer.
        chat = ChatOpenAI(model=config.model, base_url=url, api_key=key, use_responses_api=True, store=False)
    else:
        effort = None if config.reasoning == "not supported" else config.reasoning
        # Local servers expose Chat Completions even for names LangChain routes to Responses.
        chat = ChatOpenAI(model=config.model, base_url=url, api_key=key, use_responses_api=False,
                          reasoning_effort=effort)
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


def build(model, toolbox, photo, system_prompt, memory, summary):
    # Building is ~1 ms, so each turn gets an agent with whatever tools the robot has reported.
    # EndAfterSpeak goes first so that a finished turn ends before the summary check.
    return create_agent(model, toolbox.langchain_tools(), system_prompt=system_prompt,
                        middleware=[EndAfterSpeak(), photo, summary], checkpointer=memory)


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
