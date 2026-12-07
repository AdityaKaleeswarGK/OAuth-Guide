"""The website. Run it with: uvicorn oauth_guide.site:app"""

import json
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as HttpError

from . import extras, render, store
from .guide import slugify
from .runs import Runs, TooBusy

load_dotenv(".env.local")

HERE = Path(__file__).parent
CHECKS = HERE.parent / "data" / "checks.json"
VERDICTS = {
    "Ready today": ("go", "You can connect customers without waiting for approval."),
    "No review found": ("go", "You can create the app yourself. We found no approval step, but the documentation does not say there is none."),
    "Build now, approval later": ("soon", "Start building today. Approval is needed before many customers can connect."),
    "Long approval": ("slow", "Approval includes an outside security audit. Plan for weeks or months."),
    "Probably blocked": ("stop", "The published rules would stop most new companies."),
    "No OAuth found": ("none", "We found no OAuth for outside apps."),
    "Not enough evidence": ("none", "The documentation we could read does not settle it."),
}

runs = Runs()


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await runs.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
pages = Jinja2Templates(directory=HERE / "templates")
pages.env.globals["verdicts"] = VERDICTS
pages.env.filters["plain"] = render.without_citations
pages.env.filters["cite"] = render.line_html


@app.middleware("http")
async def safety_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


def show(request: Request, name: str, status: int = 200, **data) -> HTMLResponse:
    return pages.TemplateResponse(request, name, data, status_code=status)


@app.exception_handler(HttpError)
async def problem(request: Request, err: HttpError):
    text = "We couldn't find that page." if err.status_code == 404 else str(err.detail)
    return show(request, "message.html", err.status_code, title=text)


@app.api_route("/", methods=["GET", "HEAD"])
async def home(request: Request):
    return show(request, "home.html", library=store.library(), recent=store.recent())


@app.post("/runs")
async def start_run(request: Request, typed: str = Form("", alias="app", max_length=200), again: bool = Form(False)):
    typed = " ".join(typed.split())
    if len(typed) < 2:
        return RedirectResponse("/", 303)
    if not again and store.load(slugify(typed)):
        return RedirectResponse(f"/guides/{slugify(typed)}", 303)
    try:
        run = runs.start(typed, request.client.host if request.client else "")
    except TooBusy as err:
        return show(request, "message.html", 429, title=str(err))
    return RedirectResponse(f"/runs/{run.id}", 303)


@app.get("/runs/{run_id}")
async def watch_run(request: Request, run_id: str):
    run = runs.get(run_id)
    if not run:
        raise HTTPException(404)
    if run.finished and run.events[-1]["type"] == "done":
        return RedirectResponse(f"/guides/{run.events[-1]['slug']}", 303)
    return show(request, "run.html", run=run)


@app.get("/runs/{run_id}/events")
async def run_events(request: Request, run_id: str):
    """Live progress. The browser tells us the last event it saw, so nothing is lost if it reconnects."""
    run = runs.get(run_id)
    if not run:
        raise HTTPException(404)
    last_seen = request.headers.get("last-event-id", "")
    start = int(last_seen) + 1 if last_seen.isdecimal() else 0

    async def stream():
        async for item in run.follow(start):
            yield f"id: {item[0]}\ndata: {json.dumps(item[1])}\n\n" if item else ": still here\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"cache-control": "no-cache", "x-accel-buffering": "no"})


@app.get("/guides/{slug}.md")
async def guide_as_markdown(request: Request, slug: str):
    guide = store.load(slug)
    if not guide:
        raise HTTPException(404)
    link = str(request.url_for("show_guide", slug=slug))
    return PlainTextResponse(render.to_markdown(guide, link), media_type="text/markdown; charset=utf-8")


@app.api_route("/guides/{slug}", methods=["GET", "HEAD"])
async def show_guide(request: Request, slug: str):
    guide = store.load(slug)
    if not guide:
        raise HTTPException(404)
    link = str(request.url)
    used, unused = render.cited_first(guide)
    checks = [c for c in _checks() if c["app"] == guide.app and c.get("guide", slug) == slug]
    return show(
        request,
        "guide.html",
        g=guide,
        body=render.body_html(guide),
        used=used,
        unused=unused,
        checks=checks,
        composio=await extras.composio_tip(guide.app),
        markdown=render.to_markdown(guide, link),
        for_agent=render.for_coding_agent(guide, link),
    )


def _checks() -> list[dict]:
    """Facts a person compared with the real source."""
    return json.loads(CHECKS.read_text()) if CHECKS.exists() else []


@app.get("/verification")
async def verification(request: Request):
    checks = _checks()
    return show(request, "verification.html", checks=checks)


@app.get("/health")
async def health():
    return {"ok": True}
