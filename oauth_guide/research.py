"""The research agent: turns an app name into a guide.

    1 identify   which app is this, and which websites belong to it?
    2 search     five searches to get started
    3 explore    read a page, save notes, choose the next link, repeat
    4 sweep      look again for deadlines, limits and costs it missed
    5 write      write the guide using only the notes
    6 check      a second AI call compares each section with its sources
    7 box        the summary and verdict

At every step the AI sees only its notes and the page it is reading, never all
the old pages. That keeps each call small, cheap and focused.
"""

import asyncio
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit

from . import extras, prompts, web
from .guide import Box, Guide, clean_citations, cited_notes, proven_gates, slugify, verdict_for
from .llm import Llm, Reply
from .notes import Notes
from .page import Page, focus_markdown, normalize_url, page_from_markdown, word_count
from .spend import SpendLimitReached

MAX_PAGES = 12
GAP_PAGES = 4  # of the 12, kept back for a second round that fills gaps
MIN_PAGES = 4
MAX_DRY_PAGES = 3  # stop after this many pages in a row with nothing new
MAX_DEPTH = 3  # how many clicks away from a search result
EXTRA_SEARCHES = 6
EXPLORE_SECONDS = 165
PAGE_CHARS = 24_000

TOPIC = re.compile(
    r"oauth|app review|approv|verif|publish|marketplace|distribut|submi|scope|permission|quota|limit|regist"
    r"|client id|redirect|callback|privacy policy|security assessment|production|sandbox|partner",
    re.I,
)
# Wording that usually carries a deadline, a user limit, a cost or an eligibility rule.
KEY_DETAIL = re.compile(
    r"\b(\d+|one|two|three|four|five|six|seven|eight|ten|several|few)[ -]+(to \d+ |- ?\d+ )?"
    r"(business |working |calendar )?(days?|weeks?|months?)\b"
    r"|\b\d[\d,.]*k?[ -]+(\w+ ){0,2}(users?|MAUs?|installs?|accounts?|customers?)\b"
    r"|user cap|security assessment|paid plan|subscription|premium|\bfees?\b|\$\d|only accept|not eligible",
    re.I,
)
# Wording about what apps may no longer do, or may not do without approval.
RULE_CHANGE = re.compile(
    r"non-marketplace|unlisted|unapproved|unverified|not (been )?approved|no longer|deprecat|restrict(ed|ion)|per minute"
    r"|user cap|security assessment|only (appropriate|accept|available)|not eligible|starting (on )?\w+ \d",
    re.I,
)
OTHER_LANGUAGE = re.compile(r"^/(?:ja|de|fr|es|pt|ko|zh|it|ru|nl|pl|tr|id|vi|th|ar)(?:[-_][a-z]{2,4})?(?:/|$)", re.I)
LOOKS_LIKE_URL = re.compile(r"^(https?://)?[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?$", re.I)


# ---- the shapes the AI replies in


class Identity(Reply):
    status: Literal["found", "not_found"]
    app: str
    official_domains: list[str]
    reason: str


class NextLink(Reply):
    id: str
    why: str


class NewFact(Reply):
    heading: str
    fact: str
    quote: str


class WhereNext(Reply):
    next: list[NextLink]  # up to 3 links to open, best first
    search: str | None  # one new web search, only if no link looks useful


class Step(WhereNext):
    facts: list[NewFact]
    still_to_find: list[str]
    enough: bool


class MissedFact(NewFact):
    page: int


class Sweep(Reply):
    facts: list[MissedFact]


class Gaps(Reply):
    searches: list[str]


class Draft(Reply):
    body: str


class Checked(Reply):
    section: str
    problems: list[str]


# ---- the agent


class NotFound(Exception):
    """We could not find a real product with this name."""


@dataclass
class Candidate:
    """A link the agent could open."""

    id: str
    url: str
    text: str
    found_in: str  # "text", "next", "menu", "footer" or "search"
    depth: int


def _key_lines(markdown: str, wording: re.Pattern) -> list[str]:
    """Lines that use this wording, plus the short line after each one."""
    lines = [line for line in re.sub(r" ?\[L\d+\]", "", markdown).split("\n") if line.strip()]
    keep = [i for i, line in enumerate(lines) if wording.search(line)]
    keep += [i + 1 for i in keep if i + 1 < len(lines) and len(lines[i + 1]) < 200]
    return [lines[i][:600] for i in sorted(set(keep))]


def _same(url: str) -> str:
    """One name for a page that has several addresses, such as /docs/oauth and /docs/oauth.md."""
    return re.sub(r"^https?://(www\.)?|(/index)?\.(md|html?)$", "", url)


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


class Researcher:
    def __init__(self, typed: str, emit: Callable[[dict], None], model: str | None = None):
        self.typed = typed.strip()[:200]
        self.emit = emit  # sends live progress to whoever is watching
        self.llm = Llm(model)
        self.notes = Notes("")
        self.app = ""
        self.official: list[str] = []
        self.candidates: dict[str, Candidate] = {}
        self.visited: set[str] = set()
        self.copies: dict[str, str] = {}  # the search engine's copies of pages
        self.failures: Counter[str] = Counter()  # pages that would not open, per website
        self.pages: list[Page] = []
        self.corrections: list[str] = []
        self.extra_searches = 0
        self.stats = {"searches": 0, "pages_read": 0, "pages_failed": 0, "quotes_rejected": 0}

    async def run(self) -> Guide:
        started = time.monotonic()
        start_url = await self.identify()
        probe = asyncio.create_task(extras.find_self_registration(self.official))
        await self.first_searches()
        stopped = await self.explore(start_url)
        self.emit({"type": "stop", "reason": stopped})
        if not self.notes.facts:
            raise RuntimeError(f"We could not find any usable documentation for {self.app}.")
        await self.sweep()
        body = await self.check(await self.write())
        box = await self.make_box(body)

        ids = {f.id for f in self.notes.facts}
        gates = proven_gates(box.gates, ids)
        return Guide(
            slug=slugify(self.app),
            app=self.app,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            model=self.llm.model,
            verdict=verdict_for(gates),
            summary=clean_citations(box.summary, ids),
            your_work=clean_citations(box.your_work, ids),
            wait=clean_citations(box.wait, ids),
            agent_can_do=clean_citations(box.agent_can_do, ids),
            you_must_do=clean_citations(box.you_must_do, ids),
            gates=gates,
            body=clean_citations(body, ids),
            facts=[f.public() for f in self.notes.facts],
            corrections=self.corrections,
            stats={
                **self.stats,
                "seconds": round(time.monotonic() - started),
                "cost_usd": self.llm.cost_usd,
                "ai_calls": self.llm.calls,
                "stopped_because": stopped,
            },
            self_registration=await probe,
        )

    # ---- 1. identify

    async def identify(self) -> str | None:
        """Work out which app this is. Returns a page to start from, if the person gave us one."""
        self.status(f"Working out what “{self.typed}” is")
        start_url = None
        if LOOKS_LIKE_URL.match(self.typed):
            start_url = normalize_url(self.typed if re.match(r"https?://", self.typed, re.I) else f"https://{self.typed}")
        query = f"{_host(start_url)} developer API OAuth" if start_url else f"{self.typed} developer API OAuth documentation"
        results = await self.search(query)
        listing = "\n".join(f"- {r.title} <{r.url}> {r.snippet}" for r in results) or "(none)"
        who = await self.llm.ask(
            Identity, prompts.IDENTIFY, f'The developer typed: "{self.typed}"\n\nSearch results:\n{listing}', max_tokens=1500
        )
        if who.status == "not_found":
            raise NotFound(who.reason)

        self.app = self.notes.app = who.app.strip()[:60]
        for domain in who.official_domains:
            domain = re.sub(r"^(https?://)?(www\.)?|/.*$", "", domain.strip().lower())
            if "." in domain:
                self.official.append(domain)
        if start_url:
            self.official.append(_host(start_url).removeprefix("www."))
            self.add_candidate(start_url, "The page the developer gave us", "text", 0)
        return start_url

    # ---- 2. search

    async def first_searches(self) -> None:
        self.status(f"Finding {self.app}’s documentation")
        await asyncio.gather(
            self.search(f"{self.app} create register OAuth app developer docs"),
            self.search(f"{self.app} OAuth app review approval verification requirements"),
            self.search(f"{self.app} app limits before approval test users development mode"),
            self.search(f"{self.app} OAuth app approval how long rejected developer experience"),
            self.search(f"{self.app} developer changelog new restrictions unapproved unlisted apps rate limits terms"),
        )

    async def search(self, query: str) -> list[web.SearchResult]:
        self.stats["searches"] += 1
        try:
            results = await web.search_web(query)
        except Exception:
            results = []
        self.emit({"type": "search", "query": query, "found": len(results)})
        for r in results:
            self.copies.setdefault(r.url, r.text)
            self.add_candidate(r.url, f"{r.title}: {r.snippet}", "search", 0)
        return results

    # ---- 3. explore

    async def explore(self, start_url: str | None) -> str:
        """Read pages until there is nothing new to learn. Returns why it stopped."""
        deadline = time.monotonic() + EXPLORE_SECONDS
        queue = self.find_picks((await self.choose_next()).next)
        if start_url in self.candidates:
            queue.insert(0, (self.candidates[start_url], "You gave us this page"))
        dry, enough, gap_round = 0, False, False

        while True:
            page_limit = MAX_PAGES if gap_round else MAX_PAGES - GAP_PAGES
            stop = ""
            if self.stats["pages_read"] >= page_limit:
                stop = f"Read {self.stats['pages_read']} pages"
            elif time.monotonic() > deadline:
                stop = "Ran out of time"
            elif dry >= MAX_DRY_PAGES:
                stop = f"{MAX_DRY_PAGES} pages in a row added nothing new"
            elif enough and self.stats["pages_read"] >= MIN_PAGES:
                stop = "Found enough information"

            queue = [pick for pick in queue if self.can_open(pick[0])]
            if not stop and not queue:
                queue = await self.find_more_links()
                if not queue:
                    stop = "No useful links left"

            if stop:
                # Before finishing, use the pages we kept back to look for whatever is missing.
                if gap_round or time.monotonic() > deadline:
                    return stop
                gap_round, dry, enough = True, 0, False
                more = await self.links_for_gaps()
                if more is None:  # nothing important is missing
                    return stop
                queue = more or queue
                if not queue:
                    return stop
                continue

            candidate, why = queue.pop(0)
            page = await self.open(candidate, why)
            if page is None:
                continue
            try:
                step, saved = await self.read(page, candidate.depth)
            except SpendLimitReached:
                raise
            except Exception:  # one bad AI reply should not ruin the whole run
                self.emit({"type": "failed", "url": page.url, "error": "The AI could not read this page"})
                dry += 1
                continue
            dry = 0 if saved else dry + 1
            enough = step.enough
            queue = self.find_picks(step.next) or queue

    async def choose_next(self) -> WhereNext:
        prompt = f"{self.goal()}\n\nYOUR NOTES SO FAR\n{self.notes.to_markdown(False)}\n\n{self.link_list(set())}\n\nChoose where to go next."
        return await self.llm.ask(WhereNext, prompts.RESEARCH, prompt, max_tokens=1500)

    async def find_more_links(self) -> list[tuple[Candidate, str]]:
        choice = await self.choose_next()
        picks = self.find_picks(choice.next)
        if not picks and choice.search and self.extra_searches < EXTRA_SEARCHES:
            self.extra_searches += 1
            await self.search(choice.search)
            picks = self.find_picks((await self.choose_next()).next)
        return picks

    async def links_for_gaps(self) -> list[tuple[Candidate, str]] | None:
        """Ask what is still missing and search for it. None means nothing is missing."""
        self.status("Looking for anything it missed")
        gaps = await self.llm.ask(Gaps, prompts.GAPS, f"{self.goal()}\n\nNOTES\n{self.notes.to_markdown(False)}", max_tokens=1000)
        queries = gaps.searches[: min(3, EXTRA_SEARCHES - self.extra_searches)]
        if not queries:
            return None
        self.extra_searches += len(queries)
        await asyncio.gather(*(self.search(q) for q in queries))
        return self.find_picks((await self.choose_next()).next)

    async def open(self, candidate: Candidate, why: str) -> Page | None:
        self.visited.add(_same(candidate.url))
        self.emit({"type": "open", "url": candidate.url, "why": why})
        try:
            page = await web.open_page(candidate.url, self.copies.get(candidate.url, ""))
        except Exception as err:
            self.stats["pages_failed"] += 1
            self.failures[_host(candidate.url)] += 1
            self.emit({"type": "failed", "url": candidate.url, "error": str(err)})
            return None
        if _same(page.url) != _same(candidate.url) and _same(page.url) in self.visited:
            self.emit({"type": "failed", "url": candidate.url, "error": "Same page as one already read"})
            return None
        self.visited.add(_same(page.url))
        self.pages.append(page)
        self.stats["pages_read"] += 1
        return page

    async def read(self, page: Page, depth: int) -> tuple[Step, int]:
        """Show the AI one page. Save the facts it can prove. Returns its reply and how many were saved."""
        # Give every link we may follow one id, and show it where it appears in the text.
        here, new_ids = set(), {}
        for link in page.links:
            if self.is_official(link.url):
                c = self.add_candidate(link.url, link.text, link.place, depth + 1)
                if c:
                    here.add(c.url)
                    new_ids[link.id] = c.id
        text = focus_markdown(page.markdown, TOPIC, PAGE_CHARS)
        text = re.sub(r" ?\[(L\d+)\]", lambda m: f" [{new_ids[m[1]]}]" if m[1] in new_ids else "", text)

        owner = "the provider's own page" if self.is_official(page.url) else "NOT the provider's own page"
        step = await self.llm.ask(
            Step,
            prompts.RESEARCH,
            f"{self.goal()}\nPages read: {self.stats['pages_read']} of at most {MAX_PAGES}\n\n"
            f"YOUR NOTES SO FAR\n{self.notes.to_markdown(False)}\n\n{self.link_list(here)}\n\n"
            f"PAGE YOU ARE READING ({owner})\nTitle: {page.title}\nAddress: {page.url}\n<page>\n{text}\n</page>",
            max_tokens=5000,
        )
        saved = rejected = 0
        for f in step.facts[:10]:
            added, reason = self.save_fact(f, page)
            saved += added
            rejected += reason == "quote is not on the page"
        self.stats["quotes_rejected"] += rejected
        self.notes.open_questions = step.still_to_find[:5]
        self.emit({"type": "page", "url": page.url, "title": page.title, "words": word_count(page.markdown), "saved": saved, "rejected": rejected})
        return step, saved

    # ---- 4. sweep

    async def sweep(self) -> None:
        """Our code finds lines about deadlines, limits and costs. The AI checks none were missed.

        This also covers official search results we never opened, using the search engine's copy.
        """
        self.status("Double-checking the pages for missed details")
        read = sorted(self.pages, key=lambda p: not self.is_official(p.url))
        unopened = [
            page_from_markdown(text, url)
            for url, text in self.copies.items()
            if text and self.is_official(url) and _same(url) not in self.visited and not OTHER_LANGUAGE.match(urlsplit(url).path)
        ]
        pages, passages = read + unopened[-15:], []
        room = {"read": 16_000, "unopened": 12_000}
        for number, page in enumerate(pages, 1):
            kind = "read" if number <= len(read) else "unopened"
            most = min(3500 if kind == "read" else 1800, room[kind])
            text = "\n".join(_key_lines(page.markdown, KEY_DETAIL if kind == "read" else RULE_CHANGE))[:most]
            room[kind] -= len(text)
            if text:
                owner = "" if self.is_official(page.url) else " (NOT the provider's own page)"
                passages.append(f"PAGE {number}: {page.title}{owner}\n{text}")
        if not passages:
            return
        prompt = f"{self.goal()}\n\nNOTES\n{self.notes.to_markdown(False)}\n\nPASSAGES\n" + "\n\n".join(passages)
        found = await self.llm.ask(Sweep, prompts.SWEEP, prompt, max_tokens=3000)
        for f in found.facts[:10]:
            if 1 <= f.page <= len(pages):
                self.save_fact(f, pages[f.page - 1])

    # ---- 5. write

    async def write(self) -> str:
        self.status("Writing the guide")
        prompt = f"{self.goal()}\n\nNOTES\n{self.notes.to_markdown(False, with_questions=False)}"
        return (await self.llm.ask(Draft, prompts.WRITE, prompt, max_tokens=9000)).body

    # ---- 6. check

    async def check(self, body: str) -> str:
        self.status("Checking every section against its sources")
        sections = [s.strip() for s in re.split(r"\n(?=## )", body) if s.strip()]
        checked = await asyncio.gather(*(self.check_section(s) for s in sections))
        return "\n\n".join(s for s in checked if s)

    async def check_section(self, section: str) -> str:
        """Fact-check one section of the guide."""
        if re.match(r"## what we could not confirm", section, re.I):
            return section
        try:
            return await self.compare_with_sources(section, prompts.CHECK)
        except SpendLimitReached:
            raise
        except Exception:
            title = section.split("\n")[0].lstrip("# ")
            self.add_correction(f"The section “{title}” could not be checked automatically.")
            return section

    async def compare_with_sources(self, text: str, instructions: str) -> str:
        """Show the checker some text, the passages it cites, and a list of everything else we know."""
        numbers = cited_notes(text)
        cited = [f'[{f.id}] From "{f.page_title}": …{f.passage}…' for f in self.notes.facts if f.id in numbers]
        others = [f'[{f.id}] {f.fact} Quote: "{f.quote}"' for f in self.notes.facts if f.id not in numbers]
        result = await self.llm.ask(
            Checked,
            instructions,
            f"Provider: {self.app}\n\nCITED PASSAGES\n" + ("\n\n".join(cited) or "(none)")
            + "\n\nOTHER FACTS\n" + ("\n".join(others) or "(none)")
            + f"\n\nSECTION\n{text}",
        )
        for problem in result.problems:
            self.add_correction(problem)
        return result.section.strip()

    # ---- 7. box

    async def make_box(self, body: str) -> Box:
        """Written last, so it can only summarize what survived checking."""
        prompt = f"Provider: {self.app}\n\nNOTES\n{self.notes.to_markdown(False, with_questions=False)}\n\nFINISHED GUIDE\n{body}"
        box = await self.llm.ask(Box, prompts.BOX, prompt, max_tokens=2500)

        # The box is what people read first, so it gets checked too.
        parts = ("summary", "wait", "agent_can_do", "you_must_do")
        before = "\n".join(f"{name}: {' '.join(getattr(box, name).split())}" for name in parts)
        try:
            after = await self.compare_with_sources(before, prompts.CHECK_BOX)
        except SpendLimitReached:
            raise
        except Exception:
            self.add_correction("The summary could not be checked automatically.")
            return box
        found = dict(re.findall(rf"^\W*({'|'.join(parts)})\W*:\W*(\S.*)$", after, re.M))
        return box.model_copy(update=found)

    # ---- small helpers

    def status(self, text: str) -> None:
        self.emit({"type": "status", "text": text})

    def add_correction(self, text: str) -> None:
        self.corrections.append(text)
        self.emit({"type": "correction", "text": text})

    def goal(self) -> str:
        return f"Provider: {self.app}\nProvider's own sites: {', '.join(self.official) or 'unknown'}"

    def is_official(self, url: str) -> bool:
        host = _host(url)
        return any(host == d or host.endswith(f".{d}") for d in self.official)

    def save_fact(self, f: NewFact, page: Page) -> tuple[bool, str]:
        fact, reason = self.notes.add(f.heading, f.fact, f.quote, page, official=self.is_official(page.url))
        if fact:
            self.emit({"type": "fact", "fact": fact.public()})
        return fact is not None, reason

    def add_candidate(self, url: str, text: str, found_in: str, depth: int) -> Candidate | None:
        if _same(url) in self.visited or OTHER_LANGUAGE.match(urlsplit(url).path):
            return None
        c = self.candidates.get(url)
        if c:
            c.depth = min(c.depth, depth)
        else:
            c = self.candidates[url] = Candidate(f"C{len(self.candidates) + 1}", url, text, found_in, depth)
        return c

    def can_open(self, c: Candidate) -> bool:
        if _same(c.url) in self.visited or c.depth > MAX_DEPTH:
            return False
        # Two pages from this website would not open, so only try it again if we have a copy.
        return self.failures[_host(c.url)] < 2 or bool(self.copies.get(c.url))

    def find_picks(self, links: list[NextLink]) -> list[tuple[Candidate, str]]:
        """Match the AI's choices to real links. It cannot open an address we did not find."""
        by_id = {c.id: c for c in self.candidates.values()}
        picks = []
        for link in links:
            match = re.search(r"C\d+", link.id)
            c = (by_id.get(match[0]) if match else None) or self.candidates.get(link.id.strip())
            if c and self.can_open(c):
                picks.append((c, link.why))
        return picks

    def link_list(self, here: set[str]) -> str:
        """The links the agent may open, most relevant first."""

        def line(c: Candidate) -> str:
            owner = "" if self.is_official(c.url) else ", other people's site"
            return f"{c.id} ({c.found_in}{owner}) {c.text[:160]} <{c.url}>"

        links = sorted(filter(self.can_open, self.candidates.values()), key=lambda c: not TOPIC.search(f"{c.text} {c.url}"))
        on_page = [line(c) for c in links if c.url in here][:90]
        # Newest search results first. Otherwise the limit would hide what we just searched for.
        others = [c for c in links if c.url not in here]
        searched = [c for c in self.candidates.values() if c.found_in == "search" and c in others][::-1]
        earlier = [line(c) for c in searched[:40] + [c for c in others if c.found_in != "search"][:30]]
        return "LINKS ON THIS PAGE\n" + ("\n".join(on_page) or "(none)") + "\n\nLINKS FOUND EARLIER\n" + ("\n".join(earlier) or "(none)")
