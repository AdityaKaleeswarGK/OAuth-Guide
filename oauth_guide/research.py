"""The research agent: turns an app name into a guide.

    1 identify   which app is this, and which websites belong to it?
    2 search     six searches to get started
    3 explore    follow links through the documentation and terms, saving notes, until nothing useful is left
    4 reread     go back over the important pages in small pieces for anything missed
    5 checklist  which of the questions every developer has do the notes answer?
    6 fill gaps  search the web for the ones they do not, once
    7 write      write the guide using only the notes
    8 check      a second AI call compares each section with its sources
    9 box        the summary and verdict

At every step the AI sees its notes, a list of the pages it has read, and the page
it is reading, never the old pages themselves. That keeps each call cheap and focused.
"""

import asyncio
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Literal
from urllib.parse import urlsplit

from . import extras, keys, prompts, web
from .dates import nice_date
from .guide import Box, Gates, Guide, clean_citations, cited_notes, majority, proven_gates, slugify, verdict_for
from .llm import Llm, Reply, patience
from .notes import Notes, fingerprint, same_text
from .page import Page, focus_markdown, normalize_url, page_from_markdown, word_count
from .spend import SpendLimitReached

# The agent decides for itself when to stop. These are only a safety net.
MAX_PAGES = 30
MAX_SEARCHES = 16
RESEARCH_DOLLARS = 0.20  # once this much is spent, it stops exploring and writes what it has
MAX_WASTED = 3  # moves in a row that led nowhere
EXPLORE_SECONDS = 180  # for following links, at low effort
GAP_SECONDS = 90  # for searching for what is still unknown
GAP_PAGES = 8  # pages it may open while doing that
TERMS_SEARCHES = 2  # while following links, it may only search for the developer terms
PIECE_CHARS = 8_000  # AI misses details in long documents, so important pages are read again in pieces
MAX_PIECES = 12
VOTES = 3  # one AI answer can be a fluke, so the questions behind the verdict are asked three times
PAGE_CHARS = 120_000  # far longer than any page we have met; only a guard against freak pages

TOPIC = re.compile(
    r"oauth|app review|approv|verif|publish|marketplace|distribut|submi|scope|permission|quota|limit|regist"
    r"|client id|redirect|callback|privacy policy|security assessment|production|sandbox|partner|agreement|terms|polic(y|ies)",
    re.I,
)
# Pages whose rules matter most, by title and address: legal ones first.
LEGAL = re.compile(r"agreement|terms|polic(y|ies)|legal", re.I)
RULES = re.compile(r"review|approv|verif|publish|submi|distribut|listing|require|install|limit|quota|restrict|faq|pricing", re.I)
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


class Move(Reply):
    """The agent's three tools: open a link, search the web, or stop."""

    reason: str
    tool: Literal["open", "search", "stop"]
    links: list[NextLink]  # for "open": up to 3, best first. If one will not open we try the next.
    query: str  # for "search"


class Step(Reply):
    facts: list[NewFact]
    still_to_find: list[str]
    move: Move


class Answer(Reply):
    """What the notes say about one question on the checklist."""

    number: int
    question: str
    status: Literal["answered", "conflicting", "not found"]
    answer: str
    notes: list[int]
    searches: list[str]  # if it is not settled: two ways to ask a search engine


class Checklist(Reply):
    answers: list[Answer]


class Reread(Reply):
    facts: list[NewFact]


class MissedFact(NewFact):
    page: int


class Sweep(Reply):
    facts: list[MissedFact]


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


def _key_lines(markdown: str, wording: re.Pattern) -> list[str]:
    """Lines that use this wording, plus the short line after each one."""
    lines = [line for line in re.sub(r" ?\[L\d+\]", "", markdown).split("\n") if line.strip()]
    keep = [i for i, line in enumerate(lines) if wording.search(line)]
    keep += [i + 1 for i in keep if i + 1 < len(lines) and len(lines[i + 1]) < 200]
    return [lines[i][:600] for i in sorted(set(keep))]


def in_pieces(text: str, size: int) -> list[str]:
    """Cut a long text into pieces, between lines where possible."""
    pieces = [""]
    for line in text.split("\n"):
        for part in [line[i : i + size] for i in range(0, len(line), size)] or [""]:
            if pieces[-1] and len(pieces[-1]) + len(part) >= size:
                pieces.append("")
            pieces[-1] += part + "\n"
    return [p for p in pieces if p.strip()]


def _same(url: str) -> str:
    """One name for a page that has several addresses, such as /docs/oauth and /docs/oauth.md."""
    return re.sub(r"^https?://(www\.)?|(/index)?\.(md|html?)$", "", url)


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


class Researcher:
    def __init__(self, typed: str, emit: Callable[[dict], None], model: str | None = None, effort: str = "low"):
        self.typed = typed.strip()[:200]
        self.emit = emit  # sends live progress to whoever is watching
        self.effort = effort
        self.llm = Llm(model, effort)
        self.notes = Notes("")
        self.app = ""
        self.official: list[str] = []
        self.candidates: dict[str, Candidate] = {}
        self.visited: set[str] = set()
        self.copies: dict[str, str] = {}  # the search engine's copies of pages
        self.failures: Counter[str] = Counter()  # pages that would not open, per website
        self.pages: list[Page] = []
        self.fingerprints: dict[str, set[int]] = {}  # page address -> its wording
        self.other_addresses: dict[str, list[str]] = {}  # page address -> links that led to the same page
        self.dead_ends: list[str] = []
        self.corrections: list[str] = []
        self.searched: list[str] = []
        self.checklist: list[Answer] = []
        self.search_limit = TERMS_SEARCHES  # how many searches of its own the agent may do so far
        self.filling_gaps = False  # has it finished following links and started searching for what is missing?
        self.own_searches: list[str] = []  # the ones the agent chose, not our broad starter ones
        self.result = "(this is your first move)"  # what the agent's last tool gave back
        self.new_facts: list[int] = []  # how many each page gave us, so the agent can see when they dry up
        self.stats = {"searches": 0, "pages_read": 0, "pages_failed": 0, "quotes_rejected": 0}

    async def run(self) -> Guide:
        started = time.monotonic()
        start_url = await self.identify()
        probe = asyncio.create_task(extras.find_self_registration(self.official))
        await self.first_searches()
        stopped = await self.explore(start_url)
        if self.pages:
            await self.look_again()
        await self.fill_checklist()
        if self.gaps() and self.llm.cost_usd < RESEARCH_DOLLARS:
            stopped = f"{stopped.rstrip('.')}, then it searched for {len(self.gaps())} unanswered question{'s' * (len(self.gaps()) != 1)}"
            try:
                await self.fill_gaps()
            except SpendLimitReached:
                raise
            except Exception as err:  # what we already know is still worth publishing
                self.emit({"type": "failed", "url": "", "error": f"The last searches failed: {err}"})
            await self.fill_checklist()
        self.emit({"type": "stop", "reason": stopped})
        if not self.notes.facts:
            raise RuntimeError(f"We could not find any usable documentation for {self.app}.")
        body = await self.add_left_out(await self.check(await self.write()))
        box, gates = await asyncio.gather(self.make_box(body), self.answer_gates())

        ids = {f.id for f in self.notes.facts}
        return Guide(
            slug=slugify(self.app),
            app=self.app,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            model=self.llm.model,
            effort=self.effort,
            verdict=verdict_for(gates),
            summary=clean_citations(box.summary, ids),
            your_work=clean_citations(box.your_work, ids),
            wait=clean_citations(box.wait, ids),
            agent_can_do=clean_citations(box.agent_can_do, ids),
            you_must_do=clean_citations(box.you_must_do, ids),
            gates=gates,
            body=clean_citations(body, ids),
            facts=[f.public() for f in self.notes.facts],
            checklist=[a.model_dump(include={"question", "status", "answer", "notes"}) for a in self.checklist],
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
            self.add_candidate(start_url, "The page the developer gave us", "text")
        return start_url

    # ---- 2. search

    async def first_searches(self) -> None:
        self.status(f"Finding {self.app}’s documentation")
        await asyncio.gather(
            self.search(f"{self.app} create register OAuth app developer docs"),
            self.search(f"{self.app} OAuth app review approval verification requirements"),
            self.search(f"{self.app} app limits before approval test users development mode"),
            self.search(f"{self.app} OAuth app approval how long rejected developer experience"),
            self.search(f"{self.app} developer agreement API terms of service commercial use"),
            self.search(f"{self.app} developer changelog new restrictions unapproved unlisted apps rate limits terms"),
        )

    async def search(self, query: str) -> list[web.SearchResult]:
        self.stats["searches"] += 1
        self.searched.append(query)
        try:
            results = await web.search_web(query)
        except keys.KeyProblem:
            if not self.app:  # the very first search: nothing will work
                raise
            results = []
        except Exception:
            results = []
        self.emit({"type": "search", "query": query, "found": len(results)})
        for r in results:
            self.copies.setdefault(r.url, r.text)
            self.add_candidate(r.url, f"{r.title}: {r.snippet}", "search")
        return results

    # ---- 3. explore

    async def explore(self, start_url: str | None) -> str:
        """Let the agent follow links until nothing useful is left. Returns why it stopped."""
        if start_url in self.candidates:
            link = NextLink(id=self.candidates[start_url].id, why="You gave us this page")
            move = Move(reason="", tool="open", links=[link], query="")
        else:
            move = await self.choose()
        return await self.move_around(move, EXPLORE_SECONDS, MAX_PAGES)

    async def fill_gaps(self) -> None:
        """Let the agent search the web for what the notes do not answer. It gets one go at this."""
        self.status("Searching for what is still unclear")
        self.filling_gaps = True
        self.search_limit = len(self.own_searches) + 2 * len(self.gaps())
        self.result = "You have finished following links. Now search for the questions above, then stop."
        await self.move_around(await self.choose(), GAP_SECONDS, self.stats["pages_read"] + GAP_PAGES)

    async def move_around(self, move: Move, seconds: float, most_pages: int) -> str:
        """Open links and search, as the agent chooses, until it stops. Returns why it stopped."""
        deadline = time.monotonic() + seconds * patience(self.effort)
        wasted = 0
        while True:
            if move.tool == "stop" and (self.pages or self.filling_gaps):
                return f"The agent decided it had enough. {move.reason}".strip()
            if wasted >= MAX_WASTED:
                return "No useful links left"
            if self.llm.cost_usd >= RESEARCH_DOLLARS:
                return f"Research had cost {RESEARCH_DOLLARS * 100:.0f} cents, so it moved on to writing"
            if self.stats["pages_read"] >= most_pages:
                return f"Reached the safety limit of {most_pages} pages"
            if time.monotonic() > deadline:
                return "Ran out of time"

            next_move = None
            if move.tool == "search":
                useful = await self.search_again(move.query)
            else:
                useful, next_move = await self.visit(move.links)
            wasted = 0 if useful else wasted + 1
            move = next_move or await self.choose()

    async def choose(self) -> Move:
        """Ask the agent for its next move when it is not on a page."""
        return await self.llm.ask(Move, self.instructions(), f"{self.situation()}\n\nRESULT OF YOUR LAST MOVE\n{self.result}\n\nChoose your next move.", max_tokens=1500)

    def instructions(self) -> str:
        return prompts.RESEARCH + (prompts.FILL_GAPS if self.filling_gaps else prompts.FOLLOW_LINKS)

    async def search_again(self, query: str) -> bool:
        """The agent's search tool. Returns whether it turned up any new links."""
        query = re.sub(r"\bsite:\S+|\bOR\b|\"", " ", query)  # Tavily wants plain words
        query, before = " ".join(query.split())[:200], len(self.candidates)
        if self.stats["searches"] >= MAX_SEARCHES:
            self.result = "You have used all your searches. Open a link or stop."
            return False
        if not query or query.lower() in map(str.lower, self.searched):
            self.result = f"You already searched for “{query}”, so it was not run again. Try something different, or let it go and stop."
            return False
        if len(self.own_searches) >= self.search_limit:
            self.result = "You have used all your searches for this stage. Open a link or stop." + ("" if self.filling_gaps else " You can search for what is missing later.")
            return False
        self.own_searches.append(query)
        found = [self.candidates[r.url] for r in await self.search(query) if r.url in self.candidates]
        new = [f"{c.id} {c.text[:300]} <{c.url}>" for c in found if self.can_open(c)]
        self.result = f"Your search for “{query}” found:\n" + ("\n".join(new) or "nothing you have not already read")
        return len(self.candidates) > before

    async def visit(self, links: list[NextLink]) -> tuple[bool, Move | None]:
        """Open the first of these links that works and read it. Returns whether it worked, and the agent's next move."""
        for candidate, why in self.find_picks(links[:3]):
            page = await self.open(candidate, why)
            if page is None:
                continue
            try:
                step, _ = await self.read(page)
                return True, step.move
            except SpendLimitReached:
                raise
            except Exception:  # one bad AI reply should not ruin the whole run
                self.emit({"type": "failed", "url": page.url, "error": "The AI could not read this page"})
                break
        self.result = "None of those links could be read. Choose other links, search, or stop."
        return False, None

    async def open(self, candidate: Candidate, why: str) -> Page | None:
        self.visited.add(_same(candidate.url))
        self.emit({"type": "open", "url": candidate.url, "why": why})
        try:
            page = await web.open_page(candidate.url, self.copies.get(candidate.url, ""))
        except Exception as err:
            self.stats["pages_failed"] += 1
            self.failures[_host(candidate.url)] += 1
            self.dead_ends.append(candidate.url)
            self.emit({"type": "failed", "url": candidate.url, "error": str(err)})
            return None
        words = await asyncio.to_thread(fingerprint, page.markdown)
        before = self.already_read(page, words)
        if before:
            self.visited.add(_same(page.url))
            self.other_addresses.setdefault(before.url, []).append(candidate.url)
            self.emit({"type": "failed", "url": candidate.url, "error": "Same page as one already read"})
            return None
        self.visited.add(_same(page.url))
        self.pages.append(page)
        self.fingerprints[page.url] = words
        if _same(page.url) != _same(candidate.url):
            self.other_addresses.setdefault(page.url, []).append(candidate.url)
        self.stats["pages_read"] += 1
        return page

    def already_read(self, page: Page, words: set[int]) -> Page | None:
        """One page can have many links. Compare where the link really led, then the wording itself."""
        for old in self.pages:
            if _same(old.url) == _same(page.url) or same_text(self.fingerprints[old.url], words):
                return old
        return None

    async def read(self, page: Page) -> tuple[Step, int]:
        """Show the AI one page. Save the facts it can prove. Returns its reply and how many were saved."""
        # Give every link we may follow one id, and show it where it appears in the text.
        here, new_ids = set(), {}
        for link in page.links:
            if self.is_official(link.url):
                c = self.add_candidate(link.url, link.text, link.place)
                if c:
                    here.add(c.url)
                    new_ids[link.id] = c.id
        text = focus_markdown(page.markdown, TOPIC, PAGE_CHARS)
        text = re.sub(r" ?\[(L\d+)\]", lambda m: f" [{new_ids[m[1]]}]" if m[1] in new_ids else "", text)

        owner = "the provider's own page" if self.is_official(page.url) else "NOT the provider's own page"
        step = await self.llm.ask(
            Step,
            self.instructions(),
            f"{self.situation(page, here)}\n\n"
            f"PAGE YOU ARE READING ({owner})\nTitle: {page.title}\nAddress: {page.url}\nDate: {f'{page.date_kind} {nice_date(page.date)}' if page.date else 'not shown'}. Today is {nice_date(date.today().isoformat())}.\n<page>\n{text}\n</page>",
            max_tokens=12_000,
        )
        saved = rejected = 0
        for f in step.facts:
            added, reason = self.save_fact(f, page)
            saved += added
            rejected += reason == "quote is not on the page"
        self.stats["quotes_rejected"] += rejected
        self.new_facts.append(saved)
        self.notes.open_questions = step.still_to_find
        self.emit({"type": "page", "url": page.url, "title": page.title, "words": word_count(page.markdown), "saved": saved, "rejected": rejected})
        return step, saved

    # ---- 4. reread

    async def look_again(self) -> None:
        """Check the pages we read for anything missed. Important ones in full, the rest only where the wording stands out."""
        self.status("Reading the important pages again")
        pieces = self.important_pieces()
        results = await asyncio.gather(
            self.sweep(skip={page.url for page, _ in pieces}), *(self.reread(page, text) for page, text in pieces), return_exceptions=True
        )
        for r in results:
            if isinstance(r, SpendLimitReached):
                raise r  # any other failure only means we missed a second look

    def important_pieces(self) -> list[tuple[Page, str]]:
        """Pieces of the pages whose rules matter most."""
        found: list[tuple[Page, str]] = []

        def rank(page: Page) -> int:
            name = f"{page.title} {urlsplit(page.url).path}"
            return 0 if LEGAL.search(name) else 1 if RULES.search(name) else 2

        for page in sorted(self.pages, key=rank):
            pieces = in_pieces(re.sub(r" ?\[L\d+\]", "", page.markdown), PIECE_CHARS)
            if rank(page) < 2 and self.is_official(page.url):
                found += [(page, piece) for piece in pieces]
        return found[:MAX_PIECES]

    async def reread(self, page: Page, text: str) -> None:
        known = "\n".join(f"- {f.fact}" for f in self.notes.facts if f.url == page.url) or "(none)"
        prompt = f"{self.goal()}\n\nALREADY NOTED FROM THIS PAGE\n{known}\n\nPIECE OF THE PAGE \"{page.title}\"\n<page>\n{text}\n</page>"
        for f in (await self.llm.ask(Reread, prompts.REREAD, prompt, max_tokens=4000)).facts:
            self.save_fact(f, page)

    async def sweep(self, skip: set[str] = frozenset()) -> None:
        """Our code finds lines about deadlines, limits and costs. The AI checks none were missed.

        This also covers official search results we never opened, using the search engine's copy.
        """
        read = sorted((p for p in self.pages if p.url not in skip), key=lambda p: not self.is_official(p.url))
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
        found = await self.llm.ask(Sweep, prompts.SWEEP, prompt, max_tokens=6000)
        for f in found.facts:
            if 1 <= f.page <= len(pages):
                self.save_fact(f, pages[f.page - 1])

    # ---- 5. checklist

    async def fill_checklist(self) -> None:
        """Compare the notes with the questions every developer has."""
        self.status("Checking the notes against the checklist")
        prompt = f"{self.goal()}\n\nNOTES\n{self.notes.to_markdown(False, with_questions=False)}"
        if self.checklist:  # keep the extra questions it thought of last time
            prompt += "\n\nQUESTIONS LAST TIME\n" + "\n".join(f"{a.number}. {a.question}" for a in self.checklist)
        try:
            replies = (await self.llm.ask(Checklist, prompts.CHECKLIST, prompt, max_tokens=4000)).answers
        except SpendLimitReached:
            raise
        except Exception:
            return  # we can still write a guide without it
        by_number = {a.number: a for a in replies}
        ids = {f.id for f in self.notes.facts}
        self.checklist = []
        for number in range(1, len(prompts.QUESTIONS) + prompts.EXTRA_QUESTIONS + 1):
            a = by_number.get(number)
            if number <= len(prompts.QUESTIONS):
                question = prompts.QUESTIONS[number - 1]
                a = a or Answer(number=number, question="", status="not found", answer="", notes=[], searches=[])
                a = a.model_copy(update={"question": question, "searches": a.searches or [f"{self.app} OAuth app: {question}"]})
            if a:
                notes = [n for n in a.notes if n in ids]
                self.checklist.append(a.model_copy(update={"notes": notes, "status": a.status if notes else "not found"}))

    def gaps(self) -> list[Answer]:
        return [a for a in self.checklist if a.status != "answered"]

    def settled(self) -> str:
        """The finished checklist, as the writer sees it."""
        return "\n".join(
            f"- {a.question} {a.status.upper()}" + (f": {a.answer} {''.join(f'[{n}]' for n in a.notes)}" if a.notes else "") for a in self.checklist
        )

    # ---- 7. write

    async def write(self) -> str:
        self.status("Writing the guide")
        prompt = f"{self.goal()}\n\nCHECKLIST\n{self.settled()}\n\nNOTES\n{self.notes.to_markdown(False, with_questions=False)}"
        return (await self.llm.ask(Draft, prompts.WRITE, prompt, max_tokens=9000)).body

    # ---- 8. check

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
            max_tokens=8000,
        )
        for problem in result.problems:
            self.add_correction(problem)
        return result.section.strip()

    async def add_left_out(self, body: str) -> str:
        """If the guide skips an answer that is on the checklist, add it."""
        cited = set(cited_notes(body))
        left_out = [a for a in self.checklist if a.notes and not cited & set(a.notes)]
        if not left_out:
            return body
        lines = [f"- {a.answer.rstrip('. ')}. {''.join(f'[{n}]' for n in a.notes[:3])}" for a in left_out]
        section = await self.check_section("## Also important\n\n" + "\n".join(lines))
        # It goes before the closing sections, where people will still see it.
        end = re.search(r"^## (technical details|what we could not confirm)", body, re.I | re.M)
        at = end.start() if end else len(body)
        return f"{body[:at].rstrip()}\n\n{section}\n\n{body[at:]}".strip()

    # ---- 9. box

    async def make_box(self, body: str) -> Box:
        """Written last, so it can only summarize what survived checking."""
        prompt = f"Provider: {self.app}\n\nCHECKLIST\n{self.settled()}\n\nNOTES\n{self.notes.to_markdown(False, with_questions=False)}\n\nFINISHED GUIDE\n{body}"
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

    async def answer_gates(self) -> Gates:
        """The yes/no questions that decide the verdict."""
        ids = {f.id for f in self.notes.facts if not f.hearsay}  # what other developers say cannot decide the verdict
        prompt = f"Provider: {self.app}\n\nNOTES\n{self.notes.to_markdown(False, with_questions=False)}"
        # Each vote is a different variant. Three copies of one answer would prove nothing.
        asks = (self.llm.ask(Gates, prompts.GATES, prompt, max_tokens=1500, variant=n) for n in range(1, VOTES + 1))
        replies = await asyncio.gather(*asks, return_exceptions=True)
        votes = [proven_gates(r, ids) for r in replies if isinstance(r, Gates)]
        if not votes:
            raise replies[0]
        return majority(votes)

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

    def add_candidate(self, url: str, text: str, found_in: str) -> Candidate | None:
        if _same(url) in self.visited or OTHER_LANGUAGE.match(urlsplit(url).path):
            return None
        return self.candidates.setdefault(url, Candidate(f"C{len(self.candidates) + 1}", url, text, found_in))

    def can_open(self, c: Candidate) -> bool:
        if _same(c.url) in self.visited:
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

    def situation(self, now: Page | None = None, here: set[str] = frozenset()) -> str:
        """Everything the agent needs to decide: its notes, where it has been, and where it could go."""
        return "\n\n".join([
            self.goal(),
            f"YOUR NOTES SO FAR\n{self.notes.to_markdown(False)}",
            self.pages_read(now),
            f"New facts from each page so far: {', '.join(map(str, self.new_facts)) or 'none yet'}",
            "SEARCHES YOU HAVE DONE\n" + ("\n".join(f"- {q}" for q in self.own_searches) or "(none yet)"),
            *([self.gap_list()] if self.filling_gaps else []),
            self.link_list(here),
        ])

    def gap_list(self) -> str:
        out = ["QUESTIONS STILL UNANSWERED (with two ways to search for each)"]
        for a in self.gaps():
            so_far = f" The notes disagree: {a.answer}" if a.status == "conflicting" else ""
            out += [f"- {a.question}{so_far}", *(f"  - {s}" for s in a.searches[:2])]
        return "\n".join(out)

    def pages_read(self, now: Page | None = None) -> str:
        """Where the agent has been, so it does not go back."""
        out = ["PAGES YOU HAVE ALREADY READ"]
        for page in self.pages:
            if page is not now:
                out.append(f"- {page.title} <{page.url}>")
                out += [f"  - same page: <{url}>" for url in self.other_addresses.get(page.url, [])]
        if len(out) == 1:
            out.append("(none)")
        if self.dead_ends:
            out += ["LINKS THAT WOULD NOT OPEN", *(f"- <{url}>" for url in self.dead_ends)]
        return "\n".join(out)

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
        return "LINKS YOU HAVE NOT VISITED: ON THIS PAGE\n" + ("\n".join(on_page) or "(none)") + "\n\nLINKS YOU HAVE NOT VISITED: FOUND EARLIER\n" + ("\n".join(earlier) or "(none)")
