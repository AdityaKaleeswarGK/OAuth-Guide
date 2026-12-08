"""Does the agent find facts we confirmed on official pages beforehand?

    TEST_CACHE=1 python -m eval.known_facts            (about 6 cents)
    APPS=Gmail TEST_CACHE=1 python -m eval.known_facts
"""

import asyncio
import os
import re
from pathlib import Path

from dotenv import load_dotenv

from oauth_guide.research import Researcher
from oauth_guide.spend import SpendLimit

from .facts import MUST_FIND

load_dotenv(".env.local")


async def try_app(app: str) -> str:
    trail = []

    def watch(e: dict) -> None:
        if e["type"] == "page":
            trail.append(f"  {e['saved']} facts, {e['rejected']} rejected: {e['url'][-80:]}")
        elif e["type"] == "failed":
            trail.append(f"  FAILED {e['url']} {e['error']}")

    agent = Researcher(app, watch)
    try:
        g = await agent.run()
    except Exception as err:
        return f"### {app}\nERROR {err!r}\n" + "\n".join(trail)
    Path("data/runs").mkdir(parents=True, exist_ok=True)
    Path(f"data/runs/{g.slug}.json").write_text(g.model_dump_json(indent=2), encoding="utf-8")
    Path(f"data/runs/{g.slug}.md").write_text(f"{g.summary}\n\n{g.body}\n\n---\n{agent.notes.to_markdown()}", encoding="utf-8")
    text = "\n".join([g.summary, g.wait, g.body])
    found = [f"{name}={'guide' if re.search(p, text, re.I) else 'notes only' if any(re.search(p, f['fact'], re.I) for f in g.facts) else 'MISSED'}" for name, p in MUST_FIND[app].items()]
    gates = {k: v["answer"] for k, v in g.gates.model_dump().items()}
    return f"### {app}: {g.verdict}\n{'; '.join(found)}\n{g.summary} | wait: {g.wait}\n{gates}\n{g.stats} facts={len(g.facts)} corrections={len(g.corrections)}\n" + "\n".join(trail)


async def main() -> None:
    apps = os.environ["APPS"].split(",") if os.getenv("APPS") else list(MUST_FIND)
    for report in await asyncio.gather(*(try_app(a) for a in apps)):
        print(report, "\n")
    print(f"Total AI spend so far: ${SpendLimit().total():.4f}")


asyncio.run(main())
