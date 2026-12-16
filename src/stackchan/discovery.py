"""Bonjour locates the bridge. Only a peer with the pairing key can complete the exchange."""

import asyncio
import hmac
import json
import logging
import re
import secrets
import time
from collections import OrderedDict

from aiohttp import web

from .settings import write_atomic


async def advertise(port):
    """Let macOS track interface and address changes. Closing dns-sd withdraws the service."""
    try:
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/dns-sd", "-R", "StackChan", "_stackchan._tcp", "local.", str(port), "v=1",
            stdout=asyncio.subprocess.DEVNULL)
    except OSError as exc:
        logging.warning("Bonjour unavailable (%s); manual connections still work", exc)
        return
    try:
        result = await process.wait()
        logging.warning("Bonjour registration stopped (exit %s)", result)
    finally:
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            await process.wait()


def sign(key, message):
    return hmac.digest(key.encode(), message.encode(), "sha256").hex()


def key_id(key):
    return sign(key, "stackchan-id")[:16]


class Discovery:
    def __init__(self, token, file=None):
        self.file = file
        self.legacy = key_id(token)
        self.keys = {self.legacy: token}
        if file and file.exists():
            for key in json.loads(file.read_text()):
                if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{24}", key):
                    raise ValueError("Invalid StackChan pairing file")
                self.keys[key_id(key)] = key
        self.tickets = OrderedDict()

    def paired(self):
        return [identity for identity in self.keys if identity != self.legacy]

    def pair(self, code):
        if not isinstance(code, str):
            raise ValueError("Enter the code shown on StackChan")
        code = re.sub(r"[\s-]", "", code).lower()
        key, check = code[:24], code[24:]
        if not re.fullmatch("[0-9a-f]{24}", key) or check != key_id(key)[:4]:
            raise ValueError("Check the pairing code on StackChan")
        self.save({**self.keys, key_id(key): key})

    def forget(self, identity):
        if identity not in self.paired():
            raise ValueError("Unknown pairing")
        self.save({name: key for name, key in self.keys.items() if name != identity})
        self.tickets = OrderedDict((key, ticket) for key, ticket in self.tickets.items() if ticket[0] != identity)

    def save(self, keys):
        write_atomic(self.file, json.dumps([key for name, key in keys.items() if name != self.legacy]) + "\n")
        self.keys = keys

    async def challenge(self, request):
        """Bind the proof to our actual listener, not a Host header a relay could choose."""
        identity = request.headers.get("StackChan-Key", "")
        nonce = request.headers.get("StackChan-Nonce", "")
        device = request.headers.get("Device-Id", "")
        key = self.keys.get(identity)
        if (not key or not re.fullmatch("[0-9a-f]{32}", nonce)
                or not re.fullmatch("(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", device)):
            raise web.HTTPNotFound()
        host, port, *_ = request.transport.get_extra_info("sockname")
        salt = secrets.token_hex(16)
        context = f"{host}:{port}/{device}/{nonce}/{salt}"
        # Neither the pairing key nor the admin token crosses the wire. A fresh salt makes a
        # replayed challenge produce unrelated credentials. Keep even unanswered probes bounded.
        now = time.monotonic()
        for purpose, lifetime in (("voice", 30), ("battery", 86400)):
            ticket = sign(key, f"{purpose}/{context}")
            self.tickets[ticket] = (identity, purpose, device, request.remote, now + lifetime)
        while len(self.tickets) > 256:
            self.tickets.popitem(last=False)
        return web.Response(text=salt + sign(key, f"bridge/{context}"), headers={"Cache-Control": "no-store"})

    def authorize(self, request, purpose):
        bearer = request.headers.get("Authorization", "")
        if not bearer.startswith("Bearer "):
            return None
        token = bearer[7:]
        ticket = self.tickets.get(token)
        if not ticket:
            return None
        identity, scope, device, remote, expires = ticket
        if (scope != purpose or device != request.headers.get("Device-Id") or remote != request.remote
                or time.monotonic() >= expires):
            return None
        if purpose == "voice":
            del self.tickets[token]
        return identity
