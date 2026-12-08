"""Find out how old a page is.

We trust only a date the page itself gives. A server's "last modified" time is no use:
most sites reset it for every page whenever they publish anything.
"""

import re
from datetime import date, datetime, timedelta

OLD_AFTER = timedelta(days=730)

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
_DAY = rf"(?:\d{{4}}-\d\d-\d\d|{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?,? \d{{4}}|\d{{1,2}} {_MONTH},? \d{{4}})"

# In the page's hidden details. The most useful comes first.
_HIDDEN = [
    ("Updated", re.compile(r'\\?"dateModified\\?"\s*:\s*\\?"(\d{4}-\d\d-\d\d)')),
    ("Updated", re.compile(r'(?:article:modified_time|og:updated_time|dateModified)["\']?\s+content=["\']?(\d{4}-\d\d-\d\d)')),
]
_HIDDEN_PUBLISHED = [
    ("Published", re.compile(r'\\?"datePublished\\?"\s*:\s*\\?"(\d{4}-\d\d-\d\d)')),
    ("Published", re.compile(r'(?:article:published_time|datePublished)["\']?\s+content=["\']?(\d{4}-\d\d-\d\d)')),
]
# In the words people can read.
_VISIBLE = [
    ("Updated", re.compile(rf"\b(?:last|page) (?:updated|modified|revised|reviewed|edited)\b(?: on)?[\s:]*({_DAY})", re.I)),
    ("In effect since", re.compile(rf"\beffective(?:(?: date)?:| as of:?) ?({_DAY})", re.I)),
]
_IN_ADDRESS = re.compile(r"/(20\d\d)[-/](\d\d)[-/](\d\d)(?:[-/]|$)")
_BLOG_YEAR = re.compile(r"<time[^>]*>\s*\d\d?[-/.]\d\d?[-/.](20\d\d)\s*<")  # 05-11-2022 could be May or November


def _read(text: str) -> date | None:
    try:
        if re.match(r"\d{4}-", text):
            return date.fromisoformat(text[:10])
        year = int(re.search(r"\d{4}", text)[0])
        day = int(re.search(r"\b\d{1,2}(?!\d)", text)[0])
        return date(year, _MONTHS.index(re.search(r"[A-Za-z]{3}", text)[0].lower()) + 1, day)
    except (ValueError, TypeError):
        return None


def find_date(url: str, text: str, html: str = "") -> tuple[str, str]:
    """When a page was written. Returns ("2026-11-18", "Updated"), or ("", "") if it does not say."""
    where = [(html, _HIDDEN), (text, _VISIBLE), (html, _HIDDEN_PUBLISHED)]
    for source, patterns in where:
        for kind, pattern in patterns:
            for m in pattern.finditer(source):
                found = _read(m[1])
                if found and 2005 <= found.year and found <= date.today() + timedelta(days=1):
                    return found.isoformat(), kind
    m = _IN_ADDRESS.search(url)
    if m and _read("-".join(m.groups())):
        return "-".join(m.groups()), "Published"
    m = _BLOG_YEAR.search(html) if "/blog" in url else None
    return (m[1], "Published") if m else ("", "")


def is_old(page_date: str, kind: str, today: str = "") -> bool:
    """Over two years old. Terms that are still in effect do not count."""
    if not page_date or kind == "In effect since":
        return False
    now = date.fromisoformat(today[:10]) if today else date.today()
    written = date.fromisoformat(page_date) if len(page_date) == 10 else date(int(page_date[:4]), 12, 31)
    return now - written > OLD_AFTER


def nice_date(iso: str) -> str:
    """2026-12-08 becomes 8 December 2026. A year on its own stays as it is."""
    if len(iso) < 10:
        return iso
    d = datetime.fromisoformat(iso[:10])
    return f"{d.day} {d:%B %Y}"
