"""Turn a guide into a web page, or into text to copy."""

import re
from html import escape
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

from .dates import is_old, nice_date
from .guide import CITATION, Guide

# Guides are based on pages written by strangers, so raw HTML and images are switched off.
_markdown = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")

WHO = {"what to submit": "submit", "you": "you", "agent": "agent"}


def body_text(guide: Guide) -> str:
    """The guide's text. Older guides used a different name for one of the labels."""
    return re.sub(r"\*\*Agent drafts, you submit\*\*", "**What to submit**", guide.body, flags=re.I)


def parse(text: str) -> list:
    return _markdown.parse(text)


def cite(html: str) -> str:
    """Turn [3] into a small link to note 3."""
    html = re.sub(r"\s*\[(\d+)\]", r'<a class="cite" href="#n\1" data-note="\1">\1</a>', html)
    return html


def body_html(guide: Guide) -> str:
    html = cite(_markdown.render(body_text(guide)))

    def badge(m: re.Match) -> str:
        title = (m[2] or "")[:1].upper() + (m[2] or "")[1:]
        return f'<span class="who who-{WHO[m[1].lower()]}">{m[1]}</span> ' + (f"<strong>{title}</strong>" if title else "")

    # "**You**:" or "**You — today: create the app.**"
    html = re.sub(r"<strong>(What to submit|You|Agent)(?:\s*[—–:.-]+\s*([^<]*))?</strong>:?", badge, html, flags=re.I)
    html = html.replace("<table>", '<div class="scroll"><table>').replace("</table>", "</table></div>")
    return re.sub(r'<a href="(https?:)', r'<a rel="noopener nofollow" href="\1', html)


def line_html(text: str) -> str:
    """One line of plain text with citations."""
    return cite(escape(text))


def without_citations(text: str) -> str:
    return re.sub(r"\s+([.,;])", r"\1", CITATION.sub("", text)).strip()


def cited_first(guide: Guide) -> tuple[list[dict], list[dict]]:
    used = {int(n) for text in (guide.body, guide.summary, guide.wait, guide.agent_can_do, guide.you_must_do) for n in re.findall(r"\[(\d+)\]", text)}
    return [f for f in guide.facts if f["id"] in used], [f for f in guide.facts if f["id"] not in used]


# ---- where the information came from


def page_dated(f: dict) -> str:
    """When the page behind a fact was written, such as "Updated 18 November 2026"."""
    return f"{f['page_date_kind']} {nice_date(f['page_date'])}" if f.get("page_date") else "No date shown"


def _page_name(title: str, url: str) -> str:
    """A readable name for a page."""
    title = re.sub(r"\s*Stay organized with collections.*$", "", title).split(" | ")[0].strip()
    if title and not title.startswith("http"):
        return title
    last = unquote(urlsplit(url).path.rstrip("/").split("/")[-1])
    words = re.sub(r"^\d+-?", "", last).replace("-", " ").strip()
    return words or f"Help article {last}" if last else urlsplit(url).hostname or url


def source_pages(guide: Guide) -> list[dict]:
    """The pages this guide's facts came from, most used first."""
    pages: dict[str, dict] = {}
    for f in cited_first(guide)[0]:
        page = pages.setdefault(
            f["url"],
            {
                "url": f["url"],
                "name": _page_name(f["page_title"], f["url"]),
                "site": (urlsplit(f["url"]).hostname or "").removeprefix("www."),
                "date": f.get("page_date", ""),
                "dated": page_dated(f),
                "old": is_old(f.get("page_date", ""), f.get("page_date_kind", ""), guide.created_at),
                "official": f.get("official", True),
                "facts": 0,
            },
        )
        page["facts"] += 1
    return sorted(pages.values(), key=lambda p: -p["facts"])


def where_from(guide: Guide) -> str:
    """A few plain sentences about the sources: which pages, whose they are, and how old."""
    pages = source_pages(guide)
    if not pages:
        return ""
    count, facts, own = len(pages), sum(p["facts"] for p in pages), sum(p["official"] for p in pages)
    names = list(dict.fromkeys(p["name"] for p in pages))[:3]
    named = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    if count == 1:
        out = [f"This report uses {facts} {'fact' if facts == 1 else 'facts'} from one page, {named}."]
        out.append(f"It is {'' if own else 'not '}on one of {guide.app}’s official sites.")
    else:
        out = [f"This report uses {facts} facts from {count} pages, {'including' if count > len(names) else 'namely'} {named}."]
        out.append(f"All of them are on {guide.app}’s official sites." if own == count else f"{'One' if own == 1 else own} of them {'is' if own == 1 else 'are'} on {guide.app}’s official sites; the rest are from other websites.")

    days = sorted(p["date"] for p in pages if p["date"])
    read = nice_date(guide.created_at)
    if not days:
        out.append(f"It shows no date, but it was online on {read}." if count == 1 else f"None of them shows a date, but all were online on {read}.")
    else:
        span = f"dated {nice_date(days[0])}" if days[0] == days[-1] else f"dated from {nice_date(days[0])} to {nice_date(days[-1])}"
        if len(days) == count:
            out.append(f"{'It is' if count == 1 else 'They are'} {span}.")
        else:
            rest = count - len(days)
            out.append(f"{'One' if len(days) == 1 else len(days)} of them {'is' if len(days) == 1 else 'are'} {span}. The other {'one shows' if rest == 1 else f'{rest} show'} no date, but {'was' if rest == 1 else 'were'} online on {read}.")
    old = sum(p["old"] for p in pages)
    if old:
        out.append(f"{'One' if old == 1 else old} {'page is' if old == 1 else 'pages are'} over two years old, so double-check what {'it says' if old == 1 else 'they say'}.")
    return " ".join(out)


def to_markdown(guide: Guide, link: str) -> str:
    used, _ = cited_first(guide)
    pages = "\n".join(f"- [{p['name']}]({p['url']}). {p['dated']}{' (over two years old)' if p['old'] else ''}" for p in source_pages(guide))
    sources = "\n".join(f"- [{f['id']}] {f['fact']} ({f['url']})" for f in used)
    return f"""# {guide.app}: creating an OAuth app and getting it approved

**{guide.verdict}.** {guide.summary}

- Your work: {guide.your_work}
- The wait: {guide.wait}
- An agent can: {guide.agent_can_do}
- Only you can: {guide.you_must_do}

## Where this information came from

{where_from(guide)}

{pages}

{body_text(guide)}

## Evidence

{sources}

Researched {guide.created_at[:10]}. Full evidence: {link}
"""
