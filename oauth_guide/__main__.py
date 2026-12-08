"""Make one guide from the command line: python -m oauth_guide "Pipedrive" """

import asyncio
import json
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from .research import NotFound, Researcher
from .spend import SpendLimit

load_dotenv(".env.local")
sys.stdout.reconfigure(encoding="utf-8")
if len(sys.argv) < 2:
    sys.exit('Usage: python -m oauth_guide "App name or website"')
start = time.monotonic()


def show(event: dict) -> None:
    f = event.get("fact")
    text = f"  + [{f['id']}] ({f['heading']}) {f['fact']}" if f else json.dumps(event, ensure_ascii=False)
    print(f"{time.monotonic() - start:4.0f}s {text}", flush=True)


researcher = Researcher(sys.argv[1], show)
try:
    guide = asyncio.run(researcher.run())
    folder = Path("data/runs")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{guide.slug}.json").write_text(guide.model_dump_json(indent=2), encoding="utf-8")
    (folder / f"{guide.slug}.notes.md").write_text(researcher.notes.to_markdown(), encoding="utf-8")
    print(f"\n{guide.app}: {guide.verdict}\n{guide.summary}\nWait: {guide.wait}\nWork: {guide.your_work}\n\n{guide.body}\n\n{guide.stats}")
except NotFound as err:
    print(f"NOT FOUND: {err}")
print(f"\nTotal AI spend so far: ${SpendLimit().total():.4f}")
