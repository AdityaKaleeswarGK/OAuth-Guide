"""The website. Run it with: uvicorn oauth_guide.site:app"""

import asyncio
import json
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as HttpError

from . import extras, keys, pdf, render, store
from .llm import EFFORTS, MODELS, default_model
from .runs import Runs, TooBusy

load_dotenv(".env.local")

# Some Windows computers have these wrong, and then the browser refuses the files.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")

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
pages.env.globals.update(verdicts=VERDICTS, models=MODELS, efforts=list(EFFORTS), default_model=default_model, keys_needed=keys.needed)
pages.env.filters["plain"] = render.without_citations
pages.env.filters["cite"] = render.line_html
pages.env.filters["nice_date"] = render.nice_date
pages.env.filters["page_dated"] = render.page_dated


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
    return show(request, "home.html", guides=store.everything())


@app.post("/keys")
async def check_keys(openrouter_key: str = Form("", max_length=400), tavily_key: str = Form("", max_length=400)):
    """Do these keys work? We don't keep them."""
    try:
        await keys.check(keys.Keys(openrouter_key.strip(), tavily_key.strip()))
    except keys.KeyProblem as err:
        return JSONResponse({"problem": str(err)}, 400)
    return {"ok": True}


@app.post("/runs")
async def start_run(
    request: Request,
    typed: str = Form("", alias="app", max_length=200),
    again: bool = Form(False),
    model: str = Form("", max_length=40),
    effort: str = Form("", max_length=10),
    openrouter_key: str = Form("", max_length=400),
    tavily_key: str = Form("", max_length=400),
):
    in_page = "application/json" in request.headers.get("accept", "")  # our own script asks, and stays on the page

    def go(url: str):
        return JSONResponse({"go": url}) if in_page else RedirectResponse(url, 303)

    typed = " ".join(typed.split())
    if len(typed) < 2:
        return go("/")
    # Only models on our list, so nobody can spend our budget on an expensive one.
    model_id, effort = MODELS.get(model), effort if effort in EFFORTS else None
    saved = None if again else store.find(typed, model_id, effort)
    if saved:
        return go(f"/guides/{saved.slug}")
    own_keys = keys.Keys(openrouter_key.strip(), tavily_key.strip())
    try:
        await keys.check(own_keys)
        run = runs.start(typed, request.client.host if request.client else "", model_id or default_model(), effort or "low", own_keys)
    except keys.KeyProblem as err:
        if in_page:
            return JSONResponse({"problem": str(err), "keys": True}, 400)
        return show(request, "home.html", 400, guides=store.everything(), problem=str(err), typed=typed, again=again, chosen_model=model_id, chosen_effort=effort)
    except TooBusy as err:
        if in_page:
            return JSONResponse({"problem": str(err)}, 429)
        return show(request, "message.html", 429, title=str(err))
    return go(f"/runs/{run.id}")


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


@app.get("/guides/{slug}.pdf")
async def guide_as_pdf(request: Request, slug: str):
    guide = store.load(slug)
    if not guide:
        raise HTTPException(404)
    link = str(request.url_for("show_guide", slug=slug))
    file = await asyncio.to_thread(pdf.to_pdf, guide, link)
    return Response(file, media_type="application/pdf", headers={"content-disposition": f'attachment; filename="{slug}-oauth-guide.pdf"'})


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
        where_from=render.where_from(guide),
        sources=render.source_pages(guide),
    )


def _checks() -> list[dict]:
    """Facts a person compared with the real source."""
    return json.loads(CHECKS.read_text(encoding="utf-8")) if CHECKS.exists() else []


@app.get("/verification")
async def verification(request: Request):
    checks = _checks()
    return show(request, "verification.html", checks=checks)


@app.get("/health")
async def health():
    return {"ok": True}
