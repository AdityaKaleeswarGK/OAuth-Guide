"""The two API keys: OpenRouter for the AI, Tavily for web search.

Visitors bring their own, used for their one guide and never saved or logged.
On your own computer they can come from .env.local instead.
"""

import asyncio
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass, field

import httpx


class KeyProblem(Exception):
    """A key does not work. The message is shown to the visitor."""


@dataclass(frozen=True)
class Keys:
    openrouter: str = field(default="", repr=False)  # never printed
    tavily: str = field(default="", repr=False)


_visitors: ContextVar[Keys] = ContextVar("visitors", default=Keys())  # each run has its own


def use(keys: Keys) -> None:
    """Use a visitor's keys for the rest of this run."""
    _visitors.set(keys)


def openrouter() -> str:
    return _visitors.get().openrouter or os.getenv("OPENROUTER_API_KEY", "")


def tavily() -> str:
    return _visitors.get().tavily or os.getenv("TAVILY_API_KEY", "")


def visitor_pays() -> bool:
    return bool(_visitors.get().openrouter)


def needed() -> bool:
    """Must visitors bring keys, because we have none?"""
    return not (os.getenv("OPENROUTER_API_KEY") and os.getenv("TAVILY_API_KEY"))


async def check(keys: Keys) -> None:
    """Ask both services whether a visitor's keys work, which is free. Raises KeyProblem if not."""
    if needed() and not (keys.openrouter and keys.tavily):
        raise KeyProblem("To make a new guide, add your OpenRouter and Tavily keys.")
    services = [("OpenRouter", keys.openrouter, "https://openrouter.ai/api/v1/key"), ("Tavily", keys.tavily, "https://api.tavily.com/usage")]
    await asyncio.gather(*(_check_one(*service) for service in services if service[1]))


async def _check_one(name: str, key: str, url: str) -> None:
    if not re.fullmatch(r"[!-~]{10,300}", key):
        raise KeyProblem(f"That doesn't look like a {name} key. Please copy it again.")
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            status = (await client.get(url, headers={"authorization": f"Bearer {key}"})).status_code
    except httpx.HTTPError:
        return  # we could not ask, so let the run find out
    if status in (401, 403):
        raise KeyProblem(f"{name} didn't accept that key. Please copy it again.")
