"""What does the same AI know without our agent? (no web, no notes; about 1 cent)

    python -m eval.no_web
"""

import asyncio
import re

from dotenv import load_dotenv

from oauth_guide.llm import Llm
from oauth_guide.research import Draft

from .facts import MUST_FIND

load_dotenv(".env.local")

ASK = """Write a guide in Markdown for a developer who must create an OAuth app with this provider and get it approved:
where to start, what to do next, what is needed first, limits before approval, what review checks, how long it takes,
which permissions need extra approval, and what commonly blocks people. Be specific about numbers. Under 900 words."""


async def try_app(app: str) -> tuple[str, dict[str, bool]]:
    body = (await Llm().ask(Draft, ASK, f"Provider: {app}", max_tokens=6000)).body
    return app, {name: bool(re.search(p, body, re.I)) for name, p in MUST_FIND[app].items()}


async def main() -> None:
    results = await asyncio.gather(*(try_app(a) for a in MUST_FIND))
    for app, found in results:
        print(app, found)
    print(sum(sum(f.values()) for _, f in results), "of", sum(len(f) for _, f in results))


asyncio.run(main())
