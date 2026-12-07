"""The agent's notes.md.

The agent invents the headings as it reads. A fact only gets in if its quote
really appears on the page the agent just read. This is our main defense
against the AI making things up.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from .page import Page


@dataclass
class Fact:
    id: int
    heading: str
    fact: str
    quote: str
    url: str
    page_title: str
    read_on: str
    official: bool  # from the provider's own site?
    passage: str  # text around the quote, used for checking and never published

    def public(self) -> dict:
        return {k: v for k, v in vars(self).items() if k != "passage"}


def _readable(text: str) -> str:
    """Wording only: no Markdown symbols, link ids, odd spacing or fancy quotes."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\[[LC]\d+\]", " ", text)
    text = re.sub(r"[‘’]", "'", text)
    text = re.sub(r"[“”]", '"', text)
    text = re.sub(r"[‐-―]", "-", text)
    text = re.sub(r"[*_`#>|\\\[\]]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return re.sub(r" ([.,;:!?)])", r"\1", text).strip()


def plain(text: str) -> str:
    return _readable(text).lower()


def _plain_quote(quote: str) -> str:
    return re.sub(r"^[\"']|[\"']$", "", plain(quote))


def quote_is_on_page(quote: str, markdown: str) -> bool:
    q = _plain_quote(quote)
    if len(q) < 15 or len(q.split()) < 3:  # too short to prove anything
        return False
    return q in plain(markdown)


def passage_around(quote: str, markdown: str) -> str:
    text, q = _readable(markdown), _plain_quote(quote)
    at = text.lower().find(q)
    return quote if at < 0 else text[max(0, at - 450) : at + len(q) + 700]


class Notes:
    def __init__(self, app: str):
        self.app = app
        self.facts: list[Fact] = []
        self.open_questions: list[str] = []

    def add(self, heading: str, fact: str, quote: str, page: Page, official: bool = True) -> tuple[Fact | None, str]:
        """Save a fact. Returns (the fact, "") or (None, why it was refused)."""
        heading, fact = re.sub(r"^#+\s*", "", heading.strip()), fact.strip()
        if not heading or not fact:
            return None, "empty note"
        if not quote_is_on_page(quote, page.markdown):
            return None, "quote is not on the page"
        for f in self.facts:
            if plain(f.fact) == plain(fact) or (f.url == page.url and plain(f.quote) == plain(quote)):
                return None, "already noted"

        # Reuse an existing heading if this is the same one spelled differently.
        heading = next((h for h in self.headings() if plain(h) == plain(heading)), heading)
        saved = Fact(
            id=len(self.facts) + 1,
            heading=heading,
            fact=fact,
            quote=re.sub(r"\s*\[[LC]\d+\]", "", quote).strip(),
            url=page.url,
            page_title=page.title,
            read_on=date.today().isoformat(),
            official=official,
            passage=passage_around(quote, page.markdown),
        )
        self.facts.append(saved)
        return saved, ""

    def headings(self) -> list[str]:
        return list(dict.fromkeys(f.heading for f in self.facts))

    def to_markdown(self, with_quotes: bool = True, with_questions: bool = True) -> str:
        out = [f"# {self.app}"]
        for heading in self.headings():
            out += ["", f"## {heading}"]
            for f in self.facts:
                if f.heading == heading:
                    out.append(f"- [{f.id}] {f.fact}")
                    if with_quotes:
                        out += [f'  - Quote: "{f.quote}"', f"  - Source: {f.url}"]
        if not self.facts:
            out += ["", "(nothing useful yet)"]
        if self.open_questions and with_questions:
            out += ["", "## Still to find out", *(f"- {q}" for q in self.open_questions)]
        return "\n".join(out)
