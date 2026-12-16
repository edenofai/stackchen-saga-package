"""StackChan voice agent with local speech and a XiaoZhi server."""

import argparse
import asyncio
import logging
import os
import sys


def main():
    parser = argparse.ArgumentParser(
        description="Run the StackChan voice agent server. Settings are in settings.json and prompts in prompts/; "
                    "edit both at http://<this Mac>:<port>/admin.")
    parser.parse_args()

    token = os.environ.get("STACKCHAN_TOKEN")
    if not token:
        parser.error("Set STACKCHAN_TOKEN. See README.md for setup.")
    if not all(c.isascii() and (c.isalnum() or c in "-_") for c in token):
        parser.error("Use a URL-safe STACKCHAN_TOKEN (letters, digits, _ or -).")

    from aiohttp import web

    from .admin import Admin
    from .discovery import advertise
    from .memory import People
    from .prompts import PromptError, Prompts
    from .server import make_app
    from .settings import settings  # exits with the reason if settings.json is missing or invalid
    from .status import Log, Terminal, announce, row

    terminal = logging.StreamHandler()
    # Warnings in yellow and errors in red, unless the output is a file or NO_COLOR is set (no-color.org).
    terminal.setFormatter(Terminal(color=sys.stderr.isatty() and not os.environ.get("NO_COLOR")))
    logging.basicConfig(level=logging.INFO, handlers=[terminal])
    for name in ("httpx", "httpx2", "primp"):  # one line per model or search request otherwise
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("langchain_openai").setLevel(logging.WARNING)  # a note about the system proxy otherwise
    log = Log()  # the lines the console's Home page shows
    logging.getLogger().addHandler(log)
    try:
        prompts = Prompts(settings.path("prompts"))
    except PromptError as exc:
        parser.error(str(exc))

    from .local import Local, Speech

    people = People(settings.path("people"))
    backend = Local(Speech(settings.path("models"), settings.path("voices")), prompts, settings.path("memory"), people)
    console = row("Console", f"http://127.0.0.1:{settings.server.port}/admin")
    app = make_app(token, backend, Admin(prompts, people, log=log))
    registration = None

    def listening(_):
        nonlocal registration
        announce(console)
        if settings.server.host not in ("localhost", "::1") and not settings.server.host.startswith("127."):
            registration = asyncio.create_task(advertise(settings.server.port))

    async def withdraw(app):
        if registration:
            registration.cancel()
            await asyncio.gather(registration, return_exceptions=True)

    app.on_shutdown.append(withdraw)
    web.run_app(app, host=settings.server.host, port=settings.server.port, access_log=None, print=listening)
