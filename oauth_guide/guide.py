"""What a finished guide looks like, and the fixed rules that decide its verdict."""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel

from .llm import Reply


class Gate(Reply):
    answer: Literal["yes", "no", "unknown"]
    notes: list[int]


class Gates(Reply):
    supports_oauth: Gate
    self_serve: Gate
    review_before_customers: Gate
    security_assessment: Gate
    blocked_for_new_company: Gate


class Box(Reply):
    """The summary box at the top of a guide."""

    summary: str
    your_work: str
    wait: str
    agent_can_do: str
    you_must_do: str
    gates: Gates


class Guide(BaseModel):
    slug: str
    app: str
    created_at: str
    model: str
    verdict: str
    summary: str
    your_work: str
    wait: str
    agent_can_do: str
    you_must_do: str
    gates: Gates
    body: str
    facts: list[dict]
    corrections: list[str]  # what the checker changed before publishing
    stats: dict
    self_registration: str | None = None  # address where software can register itself, if any


def proven_gates(gates: Gates, note_ids: set[int]) -> Gates:
    """An answer only counts if it points at notes that really exist."""
    proven = {}
    for name in Gates.model_fields:
        gate: Gate = getattr(gates, name)
        notes = [n for n in gate.notes if n in note_ids]
        proven[name] = Gate(answer=gate.answer if notes else "unknown", notes=notes)
    return Gates(**proven)


def verdict_for(g: Gates) -> str:
    """Fixed rules, not the AI's opinion, so guides can be compared with each other."""
    if g.supports_oauth.answer == "no":
        return "No OAuth found"
    if g.blocked_for_new_company.answer == "yes":
        return "Probably blocked"
    if g.security_assessment.answer == "yes":
        return "Long approval"
    if g.review_before_customers.answer == "yes":
        return "Build now, approval later"
    if g.supports_oauth.answer == "yes" and g.review_before_customers.answer == "no":
        return "Ready today"
    if g.supports_oauth.answer == "yes" and g.self_serve.answer == "yes":
        return "No review found"
    return "Not enough evidence"


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60].strip("-") or "app"


CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


def cited_notes(text: str) -> list[int]:
    """Note numbers used in a piece of text, such as [3] or [3, 7]."""
    return list(dict.fromkeys(int(n) for group in CITATION.findall(text) for n in group.split(",")))


def clean_citations(text: str, note_ids: set[int]) -> str:
    """Write [3, 7] as [3][7] and remove numbers that match no note."""
    return CITATION.sub(lambda m: "".join(f"[{int(n)}]" for n in m[1].split(",") if int(n) in note_ids), text)
