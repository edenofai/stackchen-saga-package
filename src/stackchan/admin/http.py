"""What the console's API handlers share: reading a JSON body, and answering with an error the page shows."""

import json

from aiohttp import web


async def json_body(request):
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text=json.dumps({"error": "Send JSON"}), content_type="application/json") from None
    return body if isinstance(body, dict) else {}


def problem(status, error, **fields):
    return web.json_response({"error": error, **fields}, status=status)
