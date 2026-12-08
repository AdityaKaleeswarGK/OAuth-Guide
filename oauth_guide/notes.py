"""The agent's notes.md.

The agent invents the headings as it reads. A fact only gets in if its quote
really appears on the page the agent just read. This is our main defense
against the AI making things up.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from .dates import is_old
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
    page_date: str = ""  # when the page was written, if it says
    page_date_kind: str = ""

    @property
    def hearsay(self) -> bool:
        """Told by other developers, not by the provider."""
        return self.fact.lower().startswith("reported by developers")

    def public(self) -> dict:
        return {k: v for k, v in vars(self).items() if k != "passage"}


def _readable(text: str) -> str:
    """Wording only: no Markdown symbols, link ids, odd spacing or fancy quotes."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\[[LC]\d+\]", " ", text)
    text = re.sub(r"[‘’]", "'", text)
    text = re.sub(r"[“”]", '"', text)
    text = re.sub(r"[‐-―]", "-", text)
    text = text.replace("\\_", "_")
    text = re.sub(r"[*`#>|\\\[\]]|(?<![^\W_])_+|_+(?![^\W_])", " ", text)  # but keep the _ in names such as user_denied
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


def fingerprint(markdown: str) -> set[int]:
    """Every run of six words on a page. Two pages that share nearly all of them are the same page."""
    words = re.findall(r"\w+", plain(markdown))
    return {hash(tuple(words[i : i + 6])) for i in range(max(1, len(words) - 5))}


def same_text(a: set[int], b: set[int]) -> bool:
    # On 93 real pages, copies of one page shared over 80% and different pages under 56%.
    return len(a & b) >= 0.8 * len(a | b)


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
            page_date=page.date,
            page_date_kind=page.date_kind,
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
                    old = f" (OLD: from a page dated {f.page_date[:4]})" if is_old(f.page_date, f.page_date_kind) else ""
                    other = "" if f.official else " (from ANOTHER WEBSITE, not the provider)"
                    out.append(f"- [{f.id}] {f.fact}{old}{other}")
                    if with_quotes:
                        out += [f'  - Quote: "{f.quote}"', f"  - Source: {f.url}"]
        if not self.facts:
            out += ["", "(nothing useful yet)"]
        if self.open_questions and with_questions:
            out += ["", "## Still to find out", *(f"- {q}" for q in self.open_questions)]
        return "\n".join(out)
