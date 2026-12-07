import asyncio
import re

import pytest
from fastapi.testclient import TestClient

from oauth_guide import extras, render, runs, site, store
from oauth_guide.guide import Gate, Gates, Guide
from oauth_guide.research import NotFound


def a_guide(**changes):
    unknown = Gate(answer="unknown", notes=[])
    fact = {"id": 1, "heading": "Setup", "fact": "It is free.", "quote": "free for everyone", "url": "https://acme.com/docs", "page_title": "Docs", "read_on": "2026-12-07", "official": True}
    values = dict(slug="acme", app="Acme", created_at="2026-12-07T10:00:00+00:00", model="m", verdict="Ready today", summary="Easy [1].", your_work="1 hour", wait="None", agent_can_do="a", you_must_do="b", gates=Gates(**{n: unknown for n in Gates.model_fields}), body="## Start\n1. **You**: Register [1].\n2. **Agent — now: build it.** Code.", facts=[fact], corrections=[], stats={"searches": 1, "pages_read": 1, "pages_failed": 0, "quotes_rejected": 0, "seconds": 9, "cost_usd": 0.02, "stopped_because": "Done"})
    return Guide(**{**values, **changes})


class FakeResearcher:
    def __init__(self, typed, emit):
        self.typed, self.emit = typed, emit

    async def run(self):
        self.emit({"type": "status", "text": "Working"})
        if self.typed == "Nothing":
            raise NotFound("No such app")
        if self.typed == "Broken":
            raise ValueError("secret detail")
        if self.typed == "Slow":
            await asyncio.sleep(60)
        return a_guide()


@pytest.fixture
def client(monkeypatch, tmp_path):
    async def no_tip(app):
        return None

    monkeypatch.setenv("STATE_DIR", str(tmp_path))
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
