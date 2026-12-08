"""Read a web page: collect its links, clean it up, and turn it into Markdown."""

import asyncio
import math
import os
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup, Tag
from markdownify import markdownify

from .dates import find_date
from .url_guard import UnsafeUrl, assert_public_url

MAX_BYTES = 4_000_000
TIMEOUT_SECONDS = 15
MIN_WORDS = 60  # fewer than this and we treat the page as empty

SKIP_HOST = re.compile(r"(^|\.)(facebook|twitter|x|instagram|linkedin|youtube|tiktok|reddit)\.com$")
SKIP_PATH = re.compile(
    r"\.(png|jpe?g|gif|svg|webp|ico|css|js|zip|mp4|woff2?)$"
    r"|/(login|log-in|signin|sign-in|signup|sign-up|logout)\b|/cdn-cgi/",
    re.I,
)
TRACKING = re.compile(r"^(utm_.*|_.*|gclid|fbclid|mc_.*|ref|source|authuser|hl|ref_topic|visit_id|rd|sjid|language)$")
MENU_CLASS = re.compile(r"sidebar|navbar|breadcrumb|menu")

# If a link appears in several places, keep the most meaningful one.
PLACE_RANK = {"text": 3, "next": 2, "menu": 1, "footer": 0}


@dataclass
class Link:
    id: str
    url: str
    text: str
    place: str  # "text", "next", "menu" or "footer"


@dataclass
class Page:
    url: str
    title: str
    markdown: str  # links appear as "text [L3]" so the AI sees them in context
    links: list[Link] = field(default_factory=list)
    via: str = "fetch"
    date: str = ""  # when the page was written, if it says
    date_kind: str = ""  # "Updated", "Published" or "In effect since"


def word_count(text: str) -> int:
    return len(text.split())


def normalize_url(raw: str) -> str:
    """One spelling per page: no #section, tracking codes or trailing slash."""
    parts = urlsplit(raw)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING.match(k)]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", urlencode(query), "")).rstrip("/")


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _visible_text(soup: BeautifulSoup) -> str:
    return _squash(" ".join(s for s in soup.find_all(string=True) if s.parent.name not in ("script", "style", "template", "noscript")))


def _kind(tag: Tag) -> str | None:
    """Is this element main content, navigation, a footer, or none of these?"""
    role = tag.get("role")
    classes = " ".join(tag.get("class") or []).lower()
    if tag.name in ("main", "article") or role == "main":
        return "content"
    if tag.name == "footer":
        return "footer"
    if tag.name in ("nav", "aside", "header") or role == "navigation" or MENU_CLASS.search(classes):
        return "menu"
    return None


def _link_place(a: Tag, text: str, has_main: bool) -> str:
    rel = a.get("rel") or []
    rel = rel.split() if isinstance(rel, str) else rel
    if "next" in rel or re.match(r"next(\s|$|[❯›»→:])", text, re.I):
        return "next"
    kinds = [k for k in (_kind(p) for p in a.parents if isinstance(p, Tag)) if k]
    if "footer" in kinds:
        return "footer"
    if kinds:  # the closest one decides
        return "text" if kinds[0] == "content" else "menu"
    return "menu" if has_main else "text"


def extract_page(html: str, page_url: str) -> Page:
    soup = BeautifulSoup(html, "lxml")
    base_tag = soup.find("base", href=True)
    base = urljoin(page_url, base_tag["href"]) if base_tag else page_url
    here = normalize_url(page_url)
    host = urlsplit(page_url).hostname or ""
    has_main = any(_kind(t) == "content" for t in soup.find_all(True))

    # 1. Collect links BEFORE cleaning. Key pages are often linked only from the menu.
    links: dict[str, Link] = {}
    ids: list[tuple[Tag, str]] = []
    for a in soup.find_all("a", href=True):
        try:
            url = normalize_url(urljoin(base, a["href"].strip()))
            target = urlsplit(url)
            target_host = target.hostname or ""
        except ValueError:
            continue
        if target.scheme not in ("http", "https") or not target_host or url == here:
            continue
        if SKIP_PATH.search(target.path) or (target_host != host and SKIP_HOST.search(target_host)):
            continue
        text = (_squash(a.get_text(" ")) or a.get("aria-label") or "")[:90]
        if not text:
            continue
        place = _link_place(a, text, has_main)
        link = links.get(url)
        if link is None:
            link = links[url] = Link(f"L{len(links) + 1}", url, text, place)
        elif PLACE_RANK[place] > PLACE_RANK[link.place]:
            link.place, link.text = place, text
        ids.append((a, link.id))

    heading = soup.find("h1") or soup.find("title")
    title = _squash(heading.get_text(" "))[:140] if heading else here

    # Look for the date now, because it is often in a part we are about to remove.
    page_date, kind = find_date(here, _visible_text(soup), html)

    # 2. Show each link's id next to its text.
    for a, link_id in ids:
        a.replace_with(f"{_squash(a.get_text(' '))} [{link_id}]")

    # 3. Remove everything that is not content.
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "template", "img", "nav", "footer"]):
        tag.decompose()
    for tag in soup(["header", "aside"]):
        if not tag.decomposed and not any(_kind(p) == "content" for p in tag.parents if isinstance(p, Tag)):
            tag.decompose()

    # 4. Choose the main content. Use the whole page if there is no obvious one.
    root = soup.body or soup
    for selector in ("main", "[role=main]", "article", "#main", "#content"):
        found = soup.select_one(selector)
        if found and word_count(found.get_text(" ")) >= MIN_WORDS:
            root = found
            break

    markdown = markdownify(str(root), heading_style="ATX", bullets="-", escape_asterisks=False, escape_underscores=False)
    markdown = re.sub(r"\n\s*\n\s*\n+", "\n\n", markdown).strip()
    return Page(here, title, markdown, list(links.values()), date=page_date, date_kind=kind)


def page_from_markdown(raw: str, page_url: str) -> Page:
    """Some sites (and Tavily) give us Markdown rather than HTML."""
    links: dict[str, Link] = {}

    def mark(match: re.Match) -> str:
        text, href = match[1], match[2]
        try:
            url = normalize_url(urljoin(page_url, href))
            parts = urlsplit(url)
        except ValueError:
            return text
        if parts.scheme not in ("http", "https") or SKIP_PATH.search(parts.path):
            return text
        link = links.setdefault(url, Link(f"L{len(links) + 1}", url, text[:90], "text"))
        return f"{text} [{link.id}]"

    markdown = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", raw)
    markdown = re.sub(r"\[([^\]]+)\]\(([^)\s]+)[^)]*\)", mark, markdown)
    heading = re.search(r"^#\s+(.+)$", raw, re.M)
    here = normalize_url(page_url)
    page_date, kind = find_date(here, _squash(markdown))
    return Page(here, (heading[1] if heading else page_url)[:140], markdown, list(links.values()), date=page_date, date_kind=kind)


async def _fetch(start_url: str) -> tuple[str, str, bool]:
    """Download a page, checking every redirect. Returns (final address, text, is it HTML)."""
    headers = {
        "user-agent": "Mozilla/5.0 (compatible; oauth-guide/0.1)",
        "accept": "text/html,application/xhtml+xml,text/plain;q=0.5",
        "accept-language": "en-US,en;q=0.9",  # without this, Google sent us a Turkish translation
    }
    current = start_url
    async with httpx.AsyncClient(headers=headers, timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
        for _ in range(6):
            url = await assert_public_url(current)
            async with client.stream("GET", url) as res:
                location = res.headers.get("location")
                if res.is_redirect and location:
                    current = urljoin(str(url), location)
                    continue
                if res.status_code >= 400:
                    raise ValueError(f"The page returned error {res.status_code}")
                content_type = res.headers.get("content-type", "text/html")
                if not re.search(r"text/|xhtml", content_type):
                    raise ValueError("Not a readable web page")
                body = bytearray()
                async for chunk in res.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise ValueError("The page is too large")
                return str(url), body.decode(res.charset_encoding or "utf-8", "replace"), "html" in content_type
    raise ValueError("Too many redirects")


async def _read_with_tavily(url: str) -> Page | None:
    """Backup for pages that need a real browser. Costs 2 Tavily credits per 5 pages."""
    key = os.getenv("TAVILY_API_KEY")
    if not key:
        return None
    await assert_public_url(url)
    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.post(
            "https://api.tavily.com/extract",
            headers={"authorization": f"Bearer {key}"},
            json={"urls": [url], "format": "markdown", "extract_depth": "advanced"},
        )
    if res.status_code != 200:
        return None
    results = res.json().get("results") or []
    raw = (results[0].get("raw_content") or "") if results else ""
    if word_count(raw) < MIN_WORDS:
        return None
    page = page_from_markdown(raw, url)
    page.via = "tavily"
    return page


async def read_page(url: str, copy: str = "") -> Page:
    """Read a page. If it will not open, use the search engine's copy, then Tavily's reader."""
    failure = "The page was almost empty"
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS + 10):
            final_url, text, is_html = await _fetch(url)
        # Parsing a big page takes a moment, so do it without blocking the website.
        page = await asyncio.to_thread(extract_page if is_html else page_from_markdown, text, final_url)
        if word_count(page.markdown) >= MIN_WORDS:
            return page
    except UnsafeUrl:
        raise
    except Exception as err:
        failure = str(err) or type(err).__name__

    if word_count(copy) >= MIN_WORDS:
        page = page_from_markdown(copy, url)
        page.via = "search copy"
        return page
    try:
        backup = await _read_with_tavily(url)
    except Exception:
        backup = None
    if backup:
        return backup
    raise ValueError(failure)


def focus_markdown(markdown: str, topic: re.Pattern, max_chars: int) -> str:
    """Shorten a long page: keep its opening plus the sections that mention our topic."""
    if len(markdown) <= max_chars:
        return markdown
    sections = []
    for section in re.split(r"\n(?=#{1,4} )", markdown):
        sections += [section[i : i + 4000] for i in range(0, len(section), 4000)] or [section]

    def score(i: int) -> float:
        return math.inf if i == 0 else len(topic.findall(sections[i])) / math.sqrt(len(sections[i]) or 1)

    kept, used = [], 0
    for i in sorted(range(len(sections)), key=score, reverse=True):
        if used + len(sections[i]) <= max_chars:
            kept.append(i)
            used += len(sections[i])
    return "\n\n[…]\n\n".join(sections[i] for i in sorted(kept))
