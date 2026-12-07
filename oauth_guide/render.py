"""Turn a guide into a web page, or into text to copy."""

import re
from html import escape

from markdown_it import MarkdownIt

from .guide import CITATION, Guide

# Guides are based on pages written by strangers, so raw HTML and images are switched off.
_markdown = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")

WHO = {"agent drafts, you submit": "both", "you": "you", "agent": "agent"}


def cite(html: str) -> str:
    """Turn [3] into a small link to note 3."""
    html = re.sub(r"\s*\[(\d+)\]", r'<a class="cite" href="#n\1" data-note="\1">\1</a>', html)
    return html


def body_html(guide: Guide) -> str:
    html = cite(_markdown.render(guide.body))

    def badge(m: re.Match) -> str:
        title = (m[2] or "")[:1].upper() + (m[2] or "")[1:]
        return f'<span class="who who-{WHO[m[1].lower()]}">{m[1]}</span> ' + (f"<strong>{title}</strong>" if title else "")

    # "**You**:" or "**You — today: create the app.**"
    html = re.sub(r"<strong>(Agent drafts, you submit|You|Agent)(?:\s*[—–:.-]+\s*([^<]*))?</strong>:?", badge, html, flags=re.I)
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


def to_markdown(guide: Guide, link: str) -> str:
    used, _ = cited_first(guide)
    sources = "\n".join(f"- [{f['id']}] {f['fact']} ({f['url']})" for f in used)
    return f"""# {guide.app}: creating an OAuth app and getting it approved

**{guide.verdict}.** {guide.summary}

- Your work: {guide.your_work}
- The wait: {guide.wait}
- An agent can: {guide.agent_can_do}
- Only you can: {guide.you_must_do}

{guide.body}

## Sources

{sources}

Researched {guide.created_at[:10]}. Full evidence: {link}
"""


def for_coding_agent(guide: Guide, link: str) -> str:
    return f"""Help me create an OAuth app with {guide.app} and get it approved. Use the guide below.

How to work:
1. First ask me what my app does, which {guide.app} data it needs, and my website address.
2. Do the steps marked "Agent" yourself.
3. For steps marked "Agent drafts, you submit", write the text and show it to me. I will submit it.
4. For steps marked "You", tell me exactly what to do, then wait.
5. Never ask me to paste a client secret into this chat. Tell me which environment variable to put it in.
6. The guide was researched on {guide.created_at[:10]}. If what I see on screen differs, trust the screen and tell me.

---

{to_markdown(guide, link)}"""
