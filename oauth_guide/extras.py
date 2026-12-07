"""Two small checks done by plain code, with no AI."""

import asyncio
import re
import time
from urllib.parse import urlsplit

import httpx

from .url_guard import assert_public_url

COMPOSIO_LIST = "https://docs.composio.dev/toolkits/managed-auth.md"
_composio: tuple[float, str] = (0.0, "")


async def composio_tip(app: str) -> str | None:
    """Does Composio already have an approved OAuth app? If so the developer may not need their own."""
    global _composio
    fetched_at, text = _composio
    if time.monotonic() - fetched_at > 24 * 3600 or not text:
        try:
            async with httpx.AsyncClient(timeout=6, follow_redirects=True) as client:
                res = await client.get(COMPOSIO_LIST)
            text = res.text if res.status_code == 200 else text
        except httpx.HTTPError:
            pass
        # If it failed, wait five minutes before trying again, so pages do not load slowly.
        _composio = (time.monotonic() if text else time.monotonic() - 24 * 3600 + 300, text or " ")
    return read_composio_list(app, text)


def read_composio_list(app: str, text: str) -> str | None:
    def squash(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", name.lower())

    section = ""
    for line in text.split("\n"):
        if line.startswith("## "):
            section = line.lower()
        row = re.match(r"\|\s*\[([^\]]+)\]\([^)]*\)\s*\|\s*`([^`]+)`", line)
        if row and squash(app) in (squash(row[1]), squash(row[2])):
            return "managed" if "managed oauth available" in section else "bring your own"
    return None


async def find_self_registration(domains: list[str]) -> str | None:
    """Does this provider say software can register its own OAuth app? (RFC 7591)

    We only read the public settings file. We never register anything.
    """
    hosts = list(dict.fromkeys(h for d in domains[:4] for h in (f"mcp.{d}", d)))
    files = ("oauth-authorization-server", "openid-configuration")
    found = await asyncio.gather(*(_registration_endpoint(f"https://{h}/.well-known/{f}") for h in hosts for f in files))
    return next((f for f in found if f), None)


async def _registration_endpoint(url: str) -> str | None:
    try:
        await assert_public_url(url)
        async with httpx.AsyncClient(timeout=6) as client:
            res = await client.get(url)
        endpoint = res.json().get("registration_endpoint") if res.status_code == 200 else None
        return endpoint if isinstance(endpoint, str) and urlsplit(endpoint).scheme == "https" else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
