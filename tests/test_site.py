import asyncio
import re

import pytest
from fastapi.testclient import TestClient

from oauth_guide import extras, keys, llm, render, runs, site, store
from oauth_guide.guide import Gate, Gates, Guide
from oauth_guide.llm import MODELS, default_model
from oauth_guide.research import NotFound


def a_guide(**changes):
    unknown = Gate(answer="unknown", notes=[])
    fact = {"id": 1, "heading": "Setup", "fact": "It is free.", "quote": "free for everyone", "url": "https://acme.com/docs", "page_title": "Docs", "read_on": "2026-12-07", "official": True}
    values = dict(slug="acme", app="Acme", created_at="2026-12-07T10:00:00+00:00", model="m", verdict="Ready today", summary="Easy [1].", your_work="1 hour", wait="None", agent_can_do="a", you_must_do="b", gates=Gates(**{n: unknown for n in Gates.model_fields}), body="## Start\n1. **You**: Register [1].\n2. **Agent — now: build it.** Code.", facts=[fact], corrections=[], stats={"searches": 1, "pages_read": 1, "pages_failed": 0, "quotes_rejected": 0, "seconds": 9, "cost_usd": 0.02, "stopped_because": "Done"})
    return Guide(**{**values, **changes})


KEY = "a-visitors-secret-key"
BOTH = {"openrouter_key": f" {KEY} ", "tavily_key": KEY}


class FakeResearcher:
    def __init__(self, typed, emit, model, effort):
        self.typed, self.emit, self.made_with = typed, emit, {"model": model, "effort": effort}

    async def run(self):
        self.emit({"type": "status", "text": "Working"})
        if self.typed == "Nothing":
            raise NotFound("No such app")
        if self.typed == "Broken":
            raise ValueError("secret detail")
        if self.typed == "Keys":
            assert (keys.openrouter(), keys.tavily()) == (KEY, KEY), "the run did not get the visitor's keys"
        if self.typed == "Leak":
            raise ValueError(f"failed with {KEY}")
        if self.typed == "Slow":
            await asyncio.sleep(60)
        return a_guide(**self.made_with)


@pytest.fixture
def client(monkeypatch, tmp_path):
    async def no_tip(app):
        return None

    monkeypatch.setenv("STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OPENROUTER_API_KEY", "our-own-key")
    monkeypatch.setenv("TAVILY_API_KEY", "our-own-key")
    monkeypatch.setattr(store, "LIBRARY", tmp_path / "library")
    monkeypatch.setattr(extras, "composio_tip", no_tip)
    monkeypatch.setattr(runs, "Researcher", FakeResearcher)
    monkeypatch.setattr(site, "runs", runs.Runs())
    with TestClient(site.app, follow_redirects=False) as c:
        yield c


def start(client, name, **more):
    return client.post("/runs", data={"app": name, **more}).headers["location"]


def test_from_typing_a_name_to_a_shareable_guide(client):
    where = start(client, "Acme Inc")
    events = client.get(f"{where}/events").text
    assert '"type": "done", "slug": "acme"' in events
    assert client.get(where).headers["location"] == "/guides/acme"
    page = client.get("/guides/acme").text
    assert "Ready today" in page and 'data-note="1"' in page
    assert "https://acme.com/docs" in client.get("/guides/acme.md").text
    assert "Acme" in client.get("/").text
    assert start(client, "acme") == "/guides/acme"  # already have it


def test_refreshing_does_not_lose_progress(client):
    where = start(client, "Acme")
    client.get(f"{where}/events")
    assert "Working" in client.get(f"{where}/events").text
    assert "Working" not in client.get(f"{where}/events", headers={"last-event-id": "0"}).text


def test_shared_links_never_change(client):
    client.get(start(client, "Acme") + "/events")
    again = client.get(start(client, "Acme", again="true") + "/events").text
    assert re.search(r'"slug": "acme-[0-9a-f]{6}"', again)


def test_problems_are_explained_without_leaking_details(client):
    assert "No such app" in client.get(start(client, "Nothing") + "/events").text
    broken = client.get(start(client, "Broken") + "/events").text
    assert "Something went wrong" in broken and "secret detail" not in broken
    assert client.get("/guides/nope").status_code == 404
    assert client.get("/runs/nope").status_code == 404
    assert start(client, " ") == "/"


def test_limits(client):
    first = start(client, "Slow")
    assert start(client, "slow") == first  # joins the same run
    for i in range(runs.PER_VISITOR_PER_HOUR - 1):
        client.get(start(client, f"App {i}", again="true") + "/events")
    assert client.post("/runs", data={"app": "One more"}).status_code == 429
    assert client.post("/runs", data={"app": "One more"}, headers=IN_PAGE).json()["problem"]


def test_guides_cannot_carry_harmful_content():
    html = render.body_html(a_guide(body="<script>alert(1)</script> ![x](https://evil.com/x.png) [go](javascript:alert(1))"))
    assert "<script>" not in html and "<img" not in html and 'href="javascript' not in html


def test_who_does_each_step_is_labelled():
    html = render.body_html(a_guide())
    assert '<span class="who who-you">You</span>' in html
    assert '<span class="who who-agent">Agent</span> <strong>Now: build it.</strong>' in html


def test_composio_list():
    text = "## Composio-managed OAuth available (1)\n| [Google Sheets](/x.md) | `GOOGLESHEETS` |\n## Bring your own OAuth app (1)\n| [Xero](/x.md) | `XERO` |"
    assert extras.read_composio_list("google sheets", text) == "managed"
    assert extras.read_composio_list("Xero", text) == "bring your own"
    assert extras.read_composio_list("Acme", text) is None


def test_pdf_report(client):
    nasty = "## Start\n1. **You**: Register [1] <b>&</b> → 日本 [bad](javascript:x) [99].\n   - `code` & more\n\n| A | B |\n|---|---|\n| only one cell |\n| x | " + "long " * 2000 + "|\n\n```\na<b\n```"
    store.save(a_guide(slug="nasty", body=nasty), "abcdef")
    reply = client.get("/guides/nasty.pdf")
    assert reply.headers["content-type"] == "application/pdf" and reply.content.startswith(b"%PDF")
    assert "nasty-oauth-guide.pdf" in reply.headers["content-disposition"]
    assert client.get("/guides/nope.pdf").status_code == 404


def test_says_where_the_information_came_from(client):
    fact = a_guide().facts[0]
    other = {**fact, "id": 2, "url": "https://blog.com/8-My-post", "page_title": "https://blog.com/8-My-post", "official": False, "page_date": "2022", "page_date_kind": "Published"}
    guide = a_guide(facts=[fact, other], body="## Start\nRegister [1][2].")
    assert "One of them is dated 2022. The other one shows no date, but was online on 7 December 2026. One page is over two years old" in render.where_from(guide)
    assert "2 pages, namely Docs and My post. One of them is on Acme’s official sites" in render.where_from(guide)
    store.save(guide, "abcdef")
    assert "Where this information came from" in client.get("/guides/acme").text
    assert "Where this information came from" in client.get("/guides/acme.md").text


def test_home_lists_each_app_once(client):
    for slug in ("acme", "acme-2"):
        store.save(a_guide(slug=slug), "abcdef")
    assert client.get("/").text.count('class="card"') == 1


def test_old_label_is_renamed():
    guide = a_guide(body="1. **Agent drafts, you submit**: Policy [1].")
    assert '<span class="who who-submit">What to submit</span>' in render.body_html(guide)
    assert "drafts" not in render.to_markdown(guide, "x")


def test_pdf_text_shows_in_every_viewer(client):
    """Letters not stored inside the file go missing in some PDF viewers."""
    store.save(a_guide(body="1. One\n- Two"), "abcdef")
    fonts = set(re.findall(rb"/BaseFont /(\S+)", client.get("/guides/acme.pdf").content))
    assert fonts and all(b"Vera" in f or f == b"Helvetica" for f in fonts)  # reportlab always lists Helvetica, unused


def test_choosing_a_model_and_effort(client):
    client.get(start(client, "Acme", model="Qwen4 35B", effort="high") + "/events")
    made = store.load("acme")
    assert (made.model, made.effort) == (MODELS["Qwen4 35B"], "high")
    assert start(client, "Acme", model="Qwen4 35B", effort="high") == "/guides/acme"  # already have this one
    assert start(client, "Acme", model="GPT-6 Luna", effort="low").startswith("/runs/")  # but not this one


def test_nobody_can_pick_a_model_that_is_not_on_the_list(client):
    client.get(start(client, "Acme", model="openai/very-expensive", effort="extreme") + "/events")
    made = store.load("acme")
    assert made.model == default_model() and made.effort == "low"


def test_the_search_bar_offers_every_choice(client):
    home = client.get("/").text
    assert all(f">{name}</option>" in home for name in [*MODELS, "Low", "Medium", "High"])


@pytest.fixture
def no_keys(client, monkeypatch):
    """The site as it runs online, with no keys of its own. Every key the services are asked about is fine."""

    async def fine(name, key, url):
        assert key == KEY

    monkeypatch.delenv("OPENROUTER_API_KEY")
    monkeypatch.delenv("TAVILY_API_KEY")
    monkeypatch.setattr(keys, "_check_one", fine)
    return client


IN_PAGE = {"accept": "application/json"}  # what keys.js sends


def test_without_keys_visitors_are_asked_for_theirs(no_keys):
    for some in ({}, {"openrouter_key": KEY}, {"tavily_key": KEY}):
        form = {"app": "New <App>", "effort": "high", **some}
        reply = no_keys.post("/runs", data=form, headers=IN_PAGE)
        assert reply.status_code == 400 and reply.json()["keys"] and "add your OpenRouter and Tavily keys" in reply.json()["problem"]
        assert no_keys.post("/keys", data=some).status_code == 400
        page = no_keys.post("/runs", data=form)  # with JavaScript off
        assert page.status_code == 400 and 'role="alert">' in page.text and "add your OpenRouter and Tavily keys" in page.text
        assert 'value="New &lt;App&gt;"' in page.text and '<option value="high" selected>' in page.text
        assert KEY not in page.text + reply.text


def test_the_key_box_is_on_every_page_but_not_in_the_search_box(no_keys):
    for path in ("/", "/verification", "/nowhere"):
        page = no_keys.get(path).text
        assert 'id="keys-button"' in page and 'id="toast" class="toast" role="alert" hidden' in page
        assert page.count('id="openrouter_key"') == 1 and "Optional." not in page
    search = re.search(r'<form class="search".*?</form>', no_keys.get("/").text, re.S)[0]
    assert "key" not in search


def test_our_own_script_is_told_where_to_go(no_keys):
    assert no_keys.post("/keys", data=BOTH).json() == {"ok": True}
    reply = no_keys.post("/runs", data={"app": "Acme", **BOTH}, headers=IN_PAGE).json()
    no_keys.get(f"{reply['go']}/events")
    assert no_keys.post("/runs", data={"app": "acme"}, headers=IN_PAGE).json() == {"go": "/guides/acme"}


def test_finished_guides_need_no_keys(no_keys):
    no_keys.get(f"{start(no_keys, 'Acme', **BOTH)}/events")
    assert start(no_keys, "acme") == "/guides/acme" and no_keys.get("/guides/acme").status_code == 200


def test_a_visitors_keys_are_used_and_then_forgotten(no_keys, tmp_path, caplog):
    for name, ending in (("Keys", '"type": "done"'), ("Leak", "Something went wrong on our side")):
        where = start(no_keys, name, **BOTH)
        events = no_keys.get(f"{where}/events").text
        assert ending in events and KEY not in events and KEY not in where and KEY not in no_keys.get(where).text
        assert site.runs.get(where.split("/")[-1]).keys == keys.Keys()
    assert not [f for f in tmp_path.rglob("*") if f.is_file() and KEY in f.read_text()]
    assert KEY not in caplog.text and KEY not in repr(keys.Keys(KEY, KEY))
    assert keys.openrouter() == ""  # and the next visitor does not get them


def test_a_key_that_does_not_work(monkeypatch):
    class Refuses:
        def __init__(self, **_): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *_): ...
        async def get(self, url, headers): return type("Reply", (), {"status_code": 401})

    monkeypatch.setattr(keys.httpx, "AsyncClient", Refuses)
    with pytest.raises(keys.KeyProblem, match="didn't accept"):
        asyncio.run(keys.check(keys.Keys(KEY, KEY)))
    for odd in ("short", "two words in it", "new\nline-in-the-key"):
        with pytest.raises(keys.KeyProblem, match="doesn't look like"):
            asyncio.run(keys.check(keys.Keys(odd, KEY)))


def test_a_visitors_guide_does_not_use_our_budget(client, monkeypatch):
    async def fine(*_): ...

    monkeypatch.setattr(keys, "_check_one", fine)
    monkeypatch.setenv("SPEND_CAP_USD", "0")
    assert "used up its AI budget" in client.post("/runs", data={"app": "Keys"}).text
    assert '"type": "done"' in client.get(f"{start(client, 'Keys', **BOTH)}/events").text

    async def look():
        ours = llm.Llm()
        keys.use(keys.Keys(KEY, KEY))
        return ours, llm.Llm()

    ours, theirs = asyncio.run(look())
    assert ours._spend and not theirs._spend and theirs._client.api_key == KEY
