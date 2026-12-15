"""Web search for search_web: DuckDuckGo by default, or Tavily with TAVILY_API_KEY."""

import logging
import os
import urllib.request


LABELS = {"duckduckgo": "DuckDuckGo", "tavily": "Tavily"}
MAX_RESULTS, EXCERPT_CHARS = 3, 300
SEARCH_ERROR = {"error": "The web lookup failed. Tell the user you could not verify the answer."}
SEARCH_EMPTY = {"error": "No results were found for this lookup."}
SEARCH_NOTE = "Answer in one or two short spoken sentences with the key facts."


def tavily_search():
    """Return an async search(query) -> dict backed by Tavily, or None without TAVILY_API_KEY."""
    if not os.environ.get("TAVILY_API_KEY"):
        return None
    from langchain_tavily import TavilySearch

    tavily = TavilySearch(max_results=MAX_RESULTS, include_answer=True)

    async def search(query):
        try:
            found = await tavily.ainvoke({"query": query})
        except Exception as exc:  # network, quota, or API errors all mean "could not verify"
            logging.warning("Tavily search failed (%s)", type(exc).__name__)
            return dict(SEARCH_ERROR)
        answer, results = found.get("answer"), found.get("results", [])[:MAX_RESULTS]
        if not results:
            return dict(SEARCH_EMPTY)
        logging.info("Tavily search returned %d source(s)", len(results))
        # With Tavily's answer, page excerpts only tempt a spoken reply into reading every source aloud.
        sources = [{"title": r.get("title"), "url": r.get("url"),
                    **({} if answer else {"content": (r.get("content") or "")[:EXCERPT_CHARS]})} for r in results]
        return {**({"answer": answer} if answer else {}), "sources": sources, "note": SEARCH_NOTE}

    return search


def duckduckgo_search():
    """Return an async search(query) -> dict backed by DuckDuckGo via langchain-community."""
    from langchain_community.tools import DuckDuckGoSearchResults

    # ddgs reads only DDGS_PROXY, ignoring macOS system proxies that httpx and requests honor.
    if not os.environ.get("DDGS_PROXY"):
        proxies = urllib.request.getproxies()
        if proxy := proxies.get("https") or proxies.get("http"):
            os.environ["DDGS_PROXY"] = proxy

    # BaseTool._arun offloads _run via run_in_executor so searches never block the event loop.
    ddg = DuckDuckGoSearchResults(num_results=MAX_RESULTS, output_format="list")

    async def search(query):
        try:
            found = await ddg.ainvoke({"query": query})
        except Exception as exc:  # network, rate-limit, or parser errors all mean "could not verify"
            logging.warning("DuckDuckGo search failed (%s)", type(exc).__name__)
            return dict(SEARCH_ERROR)
        results = [r for r in (found if isinstance(found, list) else [])
                   if isinstance(r, dict) and (r.get("title") or r.get("snippet") or r.get("link"))][:MAX_RESULTS]
        if not results:
            return dict(SEARCH_EMPTY)
        logging.info("DuckDuckGo search returned %d source(s)", len(results))
        sources = [{"title": r.get("title"), "url": r.get("link"),
                    "content": (r.get("snippet") or "")[:EXCERPT_CHARS]} for r in results]
        return {"sources": sources, "note": SEARCH_NOTE}

    return search


def make_search(provider):
    """Return (search callable, active provider). Falls back to DuckDuckGo when Tavily lacks TAVILY_API_KEY."""
    if provider not in LABELS:
        raise ValueError(f"Unknown web search provider: {provider}")
    if provider == "tavily":
        if search := tavily_search():
            return search, "tavily"
        logging.warning("Tavily selected, but TAVILY_API_KEY is not set; using DuckDuckGo")
    return duckduckgo_search(), "duckduckgo"
