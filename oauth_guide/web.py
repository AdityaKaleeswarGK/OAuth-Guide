"""Search the web (Tavily) and open pages."""

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from . import keys
from .page import Link, Page, normalize_url, read_page


OTHER_LANGUAGE = re.compile(r"[?&](language|lang|hl|locale)=(?!en)", re.I)


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    text: str = ""  # the search engine's own copy of the page, used if we cannot open it


def _saved(kind: str, key: str) -> Path | None:
    """Only for tests (TEST_CACHE=1): reuse searches and pages so repeats are fair and free."""
    if os.getenv("TEST_CACHE") != "1":
        return None
    return Path(".cache") / kind / f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.json"


def _save(file: Path | None, value) -> None:
    if file:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(value), encoding="utf-8")


async def search_web(query: str) -> list[SearchResult]:
    file = _saved("search", query)
    if file and file.exists():
        return [SearchResult(**r) for r in json.loads(file.read_text(encoding="utf-8"))]

    async with httpx.AsyncClient(timeout=25) as client:
        res = await client.post(
            "https://api.tavily.com/search",
            headers={"authorization": f"Bearer {keys.tavily()}"},
            json={"query": query, "search_depth": "basic", "max_results": 8, "include_raw_content": "markdown"},
        )
    if res.status_code in (401, 403):
        raise keys.KeyProblem("Tavily didn't accept the API key.")
    if res.status_code in (432, 433):
        raise keys.KeyProblem("The Tavily account has used up its searches.")
    if res.status_code != 200:
        raise ValueError(f"Search failed ({res.status_code})")
    results = [
        SearchResult(r.get("title") or r["url"], normalize_url(r["url"]), re.sub(r"\s+", " ", r.get("content") or "")[:220], (r.get("raw_content") or "")[:80_000])
        for r in res.json().get("results") or []
        if str(r.get("url", "")).startswith("http") and not OTHER_LANGUAGE.search(r["url"])
    ]
    _save(file, [asdict(r) for r in results])
    return results


async def open_page(url: str, copy: str = "") -> Page:
    file = _saved("page", url)
    if file and file.exists():
        data = json.loads(file.read_text(encoding="utf-8"))
        return Page(**{**data, "links": [Link(**link) for link in data["links"]]})
    page = await read_page(url, copy)
    _save(file, asdict(page))
    return page
