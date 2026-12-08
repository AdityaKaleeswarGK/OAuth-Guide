"""Turn a guide into a PDF report."""

import io
import re
import unicodedata
from html import escape

from markdown_it.tree import SyntaxTreeNode as Node
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import render
from .guide import Guide

INK, MUTED, LINK, LINE, SOFT = (HexColor(c) for c in ("#17191c", "#5d656e", "#0b5cad", "#d5d9dd", "#f5f6f7"))
WIDTH = A4[0] - 40 * mm - 12  # reportlab adds 6 points of space on each side

# These fonts come with reportlab. They are stored inside the PDF, so it looks the same everywhere.
for name in ("Vera", "VeraBd", "VeraIt", "VeraBI"):
    pdfmetrics.registerFont(TTFont(name, f"{name}.ttf"))
pdfmetrics.registerFontFamily("Vera", normal="Vera", bold="VeraBd", italic="VeraIt", boldItalic="VeraBI")
_letters = pdfmetrics.getFont("Vera").face.charToGlyph

_text = ParagraphStyle("text", fontName="Vera", bulletFontName="Vera", bulletFontSize=9, fontSize=9, leading=14, textColor=INK, spaceAfter=6)
_small = ParagraphStyle("small", _text, fontSize=7.5, leading=11.5, spaceAfter=3)
_quiet = ParagraphStyle("quiet", _small, textColor=MUTED)
_cell = ParagraphStyle("cell", _text, fontSize=8, leading=12, spaceAfter=0)
_head = ParagraphStyle("head", _cell, fontName="VeraBd", textColor=MUTED)
_title = ParagraphStyle("title", _text, fontName="VeraBd", fontSize=24, leading=30, spaceAfter=4)
_h2 = ParagraphStyle("h2", _text, fontName="VeraBd", fontSize=13, leading=17, spaceBefore=14, spaceAfter=7, keepWithNext=1)
_h3 = ParagraphStyle("h3", _h2, fontSize=10, leading=14, spaceBefore=8, spaceAfter=4)

def _printable(text: str) -> str:
    """Swap letters the font does not have."""
    text = text.replace("→", "›")
    return "".join(c if ord(c) in _letters or c.isspace() else unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode() or "?" for c in text)


def _safe(text: str) -> str:
    """Text that is safe to place in a paragraph, whatever a web page contained."""
    return escape(_printable(text))


def _code(text: str) -> str:
    return f'<font backColor="#eceff1">{_safe(text)}</font>'


class _Report:
    def __init__(self, guide: Guide, link: str):
        self.guide, self.link = guide, link
        self.used, _ = render.cited_first(guide)
        self.ids = {f["id"] for f in self.used}
        self.story: list = []

    def add(self, html: str, style=_text, **more) -> None:
        self.story.append(Paragraph(html, style, **more))

    def cite(self, html: str) -> str:
        """Turn [3] into a small link to note 3."""

        def link(m: re.Match) -> str:
            n = int(m[1])
            return f' <a href="#n{n}" color="#0b5cad"><super size="6">{n}</super></a>' if n in self.ids else ""

        return re.sub(r"\s*\[(\d+)\]", link, html)

    def line(self, text: str) -> str:
        return self.cite(_safe(text))

    def web_link(self, url: str, html: str) -> str:
        return f'<a href="{escape(url)}" color="#0b5cad">{html}</a>' if re.match(r"https?://", url) else html

    # ---- the Markdown part

    def inline(self, node: Node) -> str:
        out = ""
        for c in node.children:
            if c.type == "text":
                out += _safe(c.content)
            elif c.type in ("softbreak", "hardbreak"):
                out += " "
            elif c.type == "code_inline":
                out += _code(c.content)
            elif c.type in ("strong", "em"):
                tag = "b" if c.type == "strong" else "i"
                out += f"<{tag}>{self.inline(c)}</{tag}>"
            elif c.type == "link":
                out += self.web_link(str(c.attrs.get("href", "")), self.inline(c))
            elif c.children:
                out += self.inline(c)
            else:
                out += _safe(c.content or "")
        return out

    def words(self, node: Node) -> str:
        return self.cite("".join(self.inline(c) for c in node.children if c.type == "inline"))

    def block(self, node: Node, depth: int = 0, bullet: str = "") -> None:
        style = ParagraphStyle("item", _text, leftIndent=18 * depth, bulletIndent=18 * (depth - 1), spaceAfter=4) if depth else _text
        if node.type == "heading":
            self.add(self.words(node), _h2 if node.tag in ("h1", "h2") else _h3)
        elif node.type == "paragraph":
            self.add(self.words(node), style, **({"bulletText": bullet} if bullet else {}))
        elif node.type in ("ordered_list", "bullet_list"):
            number = int(node.attrs.get("start", 1))
            for item in node.children:
                mark = f"{number}." if node.type == "ordered_list" else "•"
                for child in item.children:
                    self.block(child, depth + 1, mark)
                    mark = ""
                number += 1
        elif node.type == "table":
            self.table(node)
        elif node.type in ("fence", "code_block"):
            self.add(_code(node.content).replace("\n", "<br/>"), _small)
        else:
            for child in node.children:
                self.block(child, depth, bullet)

    def table(self, node: Node) -> None:
        rows = [row for part in node.children for row in part.children]
        cells = [[Paragraph(self.words(c), _cell if c.type == "td" else _head) for c in row.children] for row in rows]
        count = max(map(len, cells))
        first = WIDTH * (0.28 if count < 4 else 1 / count)
        widths = [first] + [(WIDTH - first) / (count - 1)] * (count - 1) if count > 1 else [WIDTH]
        self.grid([row + [""] * (count - len(row)) for row in cells], widths, header=True)

    def grid(self, cells: list, widths: list, header: bool = False) -> None:
        look = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.5, LINE)]
        look += [(side, (0, 0), (-1, -1), 6) for side in ("TOPPADDING", "BOTTOMPADDING")]
        if header:
            look.append(("BACKGROUND", (0, 0), (-1, 0), SOFT))
        self.story += [Table(cells, widths, repeatRows=int(header), splitInRow=1, style=TableStyle(look)), Spacer(1, 10)]

    # ---- the whole report

    def build(self) -> bytes:
        g = self.guide
        self.add("OAuth app report", _quiet)
        self.add(_safe(g.app), _title)
        self.add(f"<b>{_safe(g.verdict)}</b> &nbsp;|&nbsp; Researched {render.nice_date(g.created_at)}", _quiet)
        self.story.append(Spacer(1, 8))
        self.add(self.line(g.summary))
        self.story.append(Spacer(1, 4))

        def fact(label: str, text: str) -> Paragraph:
            return Paragraph(f'<font color="#5d656e" size="7">{label}</font><br/>{self.line(text)}', _cell)

        self.grid(
            [[fact("Your work", g.your_work), fact("The wait", g.wait)], [fact("An agent can", g.agent_can_do), fact("Only you can", g.you_must_do)]],
            [WIDTH / 2] * 2,
        )

        pages = render.source_pages(g)
        if pages:
            self.add("Where this information came from", _h2)
            self.add(_safe(render.where_from(g)))
            for p in pages:
                self.add(f'{self.web_link(p["url"], _safe(p["name"]))} <font color="#5d656e">{_safe(p["site"])}. {p["dated"]}{" (over two years old)" if p["old"] else ""}</font>', ParagraphStyle("page", _small, leftIndent=12), bulletText="•")

        for node in Node(render.parse(render.body_text(g))).children:
            self.block(node)

        if self.used:
            self.add("Evidence", _h2)
            self.add("Each number in this report points to one of these. Rules change, so open the source before you rely on it.", _quiet)
            for f in self.used:
                self.add(f'<a name="n{f["id"]}"/><b>{f["id"]}.</b> {_safe(f["fact"])}<br/><font color="#5d656e">“{_safe(f["quote"])}”</font><br/>{self.web_link(f["url"], _safe(f["url"]))} <font color="#5d656e">{render.page_dated(f)}</font>', _small)
                self.story.append(Spacer(1, 4))
        self.add(f"Live version: {self.web_link(self.link, _safe(self.link))}", _quiet)

        def footer(canvas, doc):
            canvas.setFont("Vera", 7)
            canvas.setFillColor(MUTED)
            canvas.drawString(20 * mm, 11 * mm, _printable(f"OAuth Guide: {g.app}"))
            canvas.drawRightString(A4[0] - 20 * mm, 11 * mm, str(doc.page))

        out = io.BytesIO()
        doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=20 * mm, title=f"{g.app}: getting an OAuth app approved", author="OAuth Guide")
        doc.build(self.story, onFirstPage=footer, onLaterPages=footer)
        return out.getvalue()


def to_pdf(guide: Guide, link: str) -> bytes:
    return _Report(guide, link).build()
