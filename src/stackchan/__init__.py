"""StackChan voice agent: a XiaoZhi server backed by a fully local pipeline or OpenAI Realtime."""

import argparse
import logging
import os
import sys


def backend_for(args, parser, settings, prompts, people):
    if args.realtime:
        from .realtime import Realtime
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            parser.error("Set OPENAI_API_KEY to use --realtime, or run without it for local mode. See README.md.")
        return Realtime(key, prompts)

    from .local import Local, Speech
    return Local(Speech(settings.path("models")), prompts, settings.path("memory"), people)


def main():
    parser = argparse.ArgumentParser(
        description="Run the StackChan voice agent server. Settings are in settings.json and prompts in prompts/; "
                    "edit both at http://<this Mac>:<port>/admin.")
    parser.add_argument("--realtime", action="store_true",
                        help="stream audio through OpenAI Realtime (needs OPENAI_API_KEY) instead of running locally")
    args = parser.parse_args()

    token = os.environ.get("STACKCHAN_TOKEN")
    if not token:
        parser.error("Set STACKCHAN_TOKEN. See README.md for setup.")
    if not all(c.isascii() and (c.isalnum() or c in "-_") for c in token):
        parser.error("Use a URL-safe STACKCHAN_TOKEN (letters, digits, _ or -).")

    from aiohttp import web

    from .admin import Admin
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
    people = People(settings.path("people"))
    backend = backend_for(args, parser, settings, prompts, people)
    console = row("Console", f"http://127.0.0.1:{settings.server.port}/admin")
    web.run_app(make_app(token, backend, Admin(prompts, people, log=log)), host=settings.server.host,
                port=settings.server.port, access_log=None,
                print=lambda _: announce(console))  # once the port is open, for aiohttp's banner
