"""Runs in progress. Each one keeps a list of events, so refreshing the page loses nothing."""

import asyncio
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator

from openai import APIStatusError

from . import keys, store
from .guide import slugify
from .llm import default_model, patience
from .research import NotFound, Researcher
from .spend import SpendLimit, SpendLimitReached

MAX_AT_ONCE = 3
PER_VISITOR_PER_HOUR = 6
PER_DAY = 25
MAX_SECONDS = 540  # at low effort
FINAL = {"done", "not_found", "error"}

log = logging.getLogger("oauth_guide")


class TooBusy(Exception):
    """A limit was reached. The message is shown to the visitor."""


class Run:
    def __init__(self, typed: str, model: str = "", effort: str = "low", run_id: str | None = None, own_keys: keys.Keys = keys.Keys()):
        self.id = run_id or secrets.token_hex(6)
        self.typed = typed
        self.model = model or default_model()
        self.effort = effort
        self.keys = own_keys  # the visitor's, if they gave us any. Only ever kept in memory.
        self.events: list[dict] = []
        self._wake = asyncio.Event()

    @property
    def file(self):
        return store.state_dir() / "runs" / f"{self.id}.jsonl"

    @property
    def finished(self) -> bool:
        return bool(self.events) and self.events[-1]["type"] in FINAL

    def emit(self, event: dict) -> None:
        self.events.append({**event, "at": round(time.time(), 1)})
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(self.events[-1]) + "\n")
        self._wake.set()  # tell everyone watching
        self._wake = asyncio.Event()

    async def follow(self, start: int = 0) -> AsyncIterator[tuple[int, dict] | None]:
        """Every event from `start` on, then new ones as they happen. None means "still here"."""
        i = start
        while True:
            while i < len(self.events):
                yield i, self.events[i]
                i += 1
            if self.finished:
                return
            wake = self._wake
            try:
                await asyncio.wait_for(wake.wait(), timeout=15)
            except TimeoutError:
                yield None

    async def work(self) -> None:
        keys.use(self.keys)
        private, self.keys = self.keys != keys.Keys(), keys.Keys()
        try:
            async with asyncio.timeout(MAX_SECONDS * patience(self.effort)):
                guide = await Researcher(self.typed, self.emit, self.model, self.effort).run()
            self.emit({"type": "done", "slug": store.save(guide, self.id).slug})
        except NotFound as err:
            self.emit({"type": "not_found", "text": str(err)})
        except SpendLimitReached:
            self.emit({"type": "error", "text": "This demo has used up its AI budget. The finished guides still work, and you can add your own keys to make more."})
        except asyncio.CancelledError:
            self.emit({"type": "error", "text": "The server stopped during this run. Please try again."})
            raise
        except TimeoutError:
            self.emit({"type": "error", "text": "This took too long, so we stopped it. Please try again."})
        except keys.KeyProblem as err:
            self.emit({"type": "error", "text": str(err)})
        except APIStatusError as err:
            log.error("Run %s failed: OpenRouter returned %s", self.id, err.status_code)
            text = {401: "OpenRouter didn't accept the API key.", 402: "The OpenRouter account doesn't have enough credit."}
            self.emit({"type": "error", "text": text.get(err.status_code, "The AI model had a problem. Please try again, or choose another model.")})
        except Exception as err:
            # An error's details could contain a visitor's key, so those stay out of the log.
            log.error("Run %s failed: %s", self.id, type(err).__name__, exc_info=not private)
            known = isinstance(err, RuntimeError) and str(err).startswith("We could not find")
            self.emit({"type": "error", "text": str(err) if known else "Something went wrong on our side. Please try again."})


class Runs:
    def __init__(self):
        self._runs: dict[str, Run] = {}
        self._tasks: set[asyncio.Task] = set()
        self._starts: list[tuple[float, str]] = []  # (when, visitor)

    def start(self, typed: str, visitor: str, model: str = "", effort: str = "low", own_keys: keys.Keys = keys.Keys()) -> Run:
        new = Run(typed, model, effort, own_keys=own_keys)
        running = [r for r in self._runs.values() if not r.finished]
        for run in running:
            if (slugify(run.typed), run.model, run.effort) == (slugify(typed), new.model, new.effort):
                return run  # someone is already researching this, so watch theirs

        now = time.time()
        self._starts = [s for s in self._starts if s[0] > now - 86_400]
        if len(running) >= MAX_AT_ONCE:
            raise TooBusy("Three guides are being made right now. Please try again in a minute.")
        if sum(who == visitor and when > now - 3600 for when, who in self._starts) >= PER_VISITOR_PER_HOUR:
            raise TooBusy("You've made several guides this hour. Please try again later.")
        if not own_keys.openrouter:  # these protect our own money
            if len(self._starts) >= PER_DAY:
                raise keys.KeyProblem("This site has reached its limit for today. To make a guide, add your own keys.")
            try:
                SpendLimit().assert_can_spend(0.05)
            except SpendLimitReached:
                raise keys.KeyProblem("This site has used up its AI budget. To make a guide, add your own keys.") from None

        self._starts.append((now, visitor))
        self._runs[new.id] = new
        task = asyncio.create_task(new.work())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return new

    def get(self, run_id: str) -> Run | None:
        if run_id in self._runs or not store.SAFE_NAME.match(run_id):
            return self._runs.get(run_id)
        run = Run("", run_id=run_id)
        if not run.file.is_file():
            return None
        # From before the server restarted.
        run.events = [json.loads(line) for line in run.file.read_text(encoding="utf-8").splitlines() if line]
        if not run.finished:
            run.events.append({"type": "error", "text": "The server restarted during this run. Please try again.", "at": time.time()})
        return run

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
