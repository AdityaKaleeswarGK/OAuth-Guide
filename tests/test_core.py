import asyncio
import re
from concurrent.futures import ProcessPoolExecutor

import pytest

from oauth_guide import page
from oauth_guide.dates import find_date, is_old
from oauth_guide.notes import Notes, plain, quote_is_on_page
from oauth_guide.page import Page, extract_page, focus_markdown, normalize_url, page_from_markdown
from oauth_guide.spend import SpendLimit, SpendLimitReached
from oauth_guide.url_guard import UnsafeUrl, assert_public_url, is_private_address

HTML = f"""<html><head><title>Docs</title></head><body>
<nav><a href="/quota">Quota modes</a><a href="/apps">Apps</a></nav>
<div class="has-sidebar"><main><h1>Create an app</h1>
<p>Up to <b>5 authenticated</b> users can use an app. For limits, see <a href="/apps">the apps page</a>.
{"Some ordinary filler words for this page. " * 12}</p>
<a href="/part-2">Next ❯</a><a href="/login">Log in</a></main></div>
<footer><a href="/careers">Careers</a></footer></body></html>"""
PAGE = extract_page(HTML, "https://docs.example.com/start/")
QUOTE = "Up to 5 authenticated users can use an app"


def link(path):
    return next((l for l in PAGE.links if l.url.endswith(path)), None)


# ---- reading a page


def test_menu_links_are_kept_but_menu_text_is_removed():
    assert link("/quota").place == "menu"
    assert "Quota modes" not in PAGE.markdown


def test_link_in_menu_and_text_counts_as_text():
    assert link("/apps").place == "text"


def test_next_and_footer_links_are_spotted_and_logins_dropped():
    assert link("/part-2").place == "next"
    assert link("/careers").place == "footer"
    assert link("/login") is None


def test_links_are_marked_where_they_appear():
    assert f"the apps page [{link('/apps').id}]" in PAGE.markdown


def test_one_spelling_per_address():
    assert normalize_url("https://a.com/x/?utm_source=q#top") == "https://a.com/x"
    assert normalize_url("https://A.com") == normalize_url("https://a.com/")


def test_markdown_pages_keep_their_links():
    page = page_from_markdown("# Hi\nSee [limits](/limits) and ![logo](/l.png)", "https://a.com/docs")
    assert [l.url for l in page.links] == ["https://a.com/limits"]
    assert "limits [L1]" in page.markdown


def test_long_pages_keep_the_relevant_section():
    long = f"# Intro\nhello\n## Colors\n{'blue ' * 500}\n## OAuth review\nOAuth review takes six weeks."
    short = focus_markdown(long, re.compile("oauth|review", re.I), 400)
    assert "six weeks" in short and "blue blue" not in short


# ---- the quote check


def test_real_quotes_pass_despite_formatting():
    assert quote_is_on_page(QUOTE, PAGE.markdown)
    assert quote_is_on_page("For limits, see the apps page.", PAGE.markdown)


@pytest.mark.parametrize(
    "fake",
    [
        "Up to 25 authenticated users can use an app",  # changed number
        "Review takes six weeks to complete",  # invented
        "Up to 5 ... filler words for this page",  # two pieces joined together
        "5",  # too short to prove anything
    ],
)
def test_fake_quotes_fail(fake):
    assert not quote_is_on_page(fake, PAGE.markdown)


# ---- notes.md


def test_notes_only_save_proven_new_facts():
    notes = Notes("Example")
    assert notes.add("Who can use it", "Only 5 test users", QUOTE, PAGE)[0]
    assert notes.add("Who can use it", "Only 5 test users", QUOTE, PAGE) == (None, "already noted")
    assert notes.add("Cost", "Free", "It is completely free forever", PAGE) == (None, "quote is not on the page")
    assert notes.add("## who can use it", "See the apps page", "For limits, see the apps page", PAGE)[0]
    assert notes.headings() == ["Who can use it"]
    assert "- [1] Only 5 test users" in notes.to_markdown()


def test_passages_give_context_but_are_never_published():
    notes = Notes("Example")
    fact, _ = notes.add("Limits", "Only 5 test users", QUOTE, PAGE)
    assert "For limits, see the apps page" in fact.passage
    assert "passage" not in fact.public()


# ---- safety


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "192.168.0.1", "100.64.0.1", "224.0.0.1", "::1", "::ffff:127.0.0.1", "fd00::1", "64:ff9b::7f00:1", "nonsense"])
def test_private_addresses(ip):
    assert is_private_address(ip)


@pytest.mark.parametrize("ip", ["8.8.8.8", "2606:4700::1111"])
def test_public_addresses(ip):
    assert not is_private_address(ip)


@pytest.mark.parametrize(
    "url",
    ["http://localhost/", "http://127.0.0.1/", "http://2130706433/", "http://0x7f.1/", "http://[::1]/", "http://169.254.169.254/latest", "file:///etc/passwd", "https://u:p@example.com", "https://example.com:8080", "nonsense"],
)
def test_unsafe_addresses_are_refused(url):
    with pytest.raises(UnsafeUrl):
        asyncio.run(assert_public_url(url))


def test_spending_limit(tmp_path):
    limit = SpendLimit(tmp_path / "spend.json", cap=0.05)
    limit.assert_can_spend()
    limit.record(0.045)
    with pytest.raises(SpendLimitReached):
        limit.assert_can_spend()


@pytest.mark.parametrize("damaged", ["broken", "[]", '{"totalUsd": "NaN"}'])
def test_damaged_spending_record_stops_spending(tmp_path, damaged):
    (tmp_path / "spend.json").write_text(damaged, encoding="utf-8")
    with pytest.raises(SpendLimitReached):
        SpendLimit(tmp_path / "spend.json", cap=0.05).assert_can_spend()


def _spend_many(file):
    for _ in range(100):
        SpendLimit(file, cap=100).record(0.01)


def test_many_runs_can_spend_at_once(tmp_path):
    file = tmp_path / "spend.json"
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(_spend_many, [file] * 4))
    assert SpendLimit(file, cap=100).total() == pytest.approx(4.0)


def test_uses_the_search_copy_when_a_page_will_not_open(monkeypatch):
    async def broken(url):
        raise ValueError("The page returned error 403")

    monkeypatch.setattr(page, "_fetch", broken)
    found = asyncio.run(page.read_page("https://help.example.com/x", "# Help\n" + "Create an external client app here. " * 20))
    assert found.via == "search copy" and "external client app" in found.markdown


# ---- how old a page is


@pytest.mark.parametrize(
    "url, text, html, found",
    [
        ("https://a.com", "Last updated 2026-11-18 UTC.", "", ("2026-11-18", "Updated")),
        ("https://a.com", "Last modified: August 5, 2026", "", ("2026-08-05", "Updated")),
        ("https://a.com", "Version 10 , effective as of 15 May, 2025", "", ("2025-05-15", "In effect since")),
        ("https://a.com", "", '{"datePublished":"2023-01-02T00","dateModified":"2026-11-30T09:49"}', ("2026-11-30", "Updated")),
        ("https://a.com", "", '<meta property="article:published_time" content="2022-10-12T15:19">', ("2022-10-12", "Published")),
        ("https://a.com/changelog/2025/05/29/rate-limits", "", "", ("2025-05-29", "Published")),
        ("https://a.com/blog/wait", "", "<time>05-11-2022</time>", ("2022", "Published")),
        ("https://a.com", "Starting January 5, 2027, apps must change. Last updated 2099-01-01", "", ("", "")),  # not about the page, or impossible
    ],
)
def test_finds_when_a_page_was_written(url, text, html, found):
    assert find_date(url, text, html) == found


def test_old_pages():
    assert is_old("2022", "Published", "2026-12-08") and is_old("2023-12-05", "Updated", "2026-12-08")
    assert not is_old("2025-04-15", "Published", "2026-12-08") and not is_old("", "", "2026-12-08")
    assert not is_old("2019-01-01", "In effect since", "2026-12-08")  # terms still in force


def test_a_date_in_the_footer_is_found_before_the_footer_is_removed():
    page = extract_page(HTML.replace("<footer>", "<footer>Last updated <b>May 2, 2026</b>"), "https://a.com/x")
    assert (page.date, page.date_kind) == ("2026-05-02", "Updated") and "May 2" not in page.markdown
    notes = Notes("Example")
    page.date = "2020-01-01"
    assert notes.add("Limits", "Only 5 test users", QUOTE, page)[0].public()["page_date"] == "2020-01-01"
    assert "OLD: from a page dated 2020" in notes.to_markdown(False)


def test_notes_say_when_a_fact_is_not_from_the_provider():
    notes, page = Notes("Acme"), Page("https://blog.com/acme", "A blog", "Acme takes about two weeks to review apps.")
    notes.add("Wait", "It takes two weeks.", "takes about two weeks to review", page, official=False)
    assert "It takes two weeks. (from ANOTHER WEBSITE, not the provider)" in notes.to_markdown()


def test_names_keep_their_underscores():
    assert plain(r"**Send** `error=user_denied` or user\_denied to _this_ page") == "send error=user_denied or user_denied to this page"
