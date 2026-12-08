"""At which step does the agent lose a fact? Follows each key fact from the page to the summary.

    TEST_CACHE=1 python -m eval.stages HubSpot out/hubspot-1.json     (makes a guide, 2 to 6 cents)
    python -m eval.stages --score out/*.json                          (free)
"""

import asyncio
import json
import re
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from oauth_guide.research import Researcher

from .facts import KEY_FACTS

STEPS = ("opened", "noted", "guide", "summary")


def follow(app: str, guide: dict, pages: list[str]) -> dict[str, dict[str, bool]]:
    """For each key fact: did we open its page, note it, put it in the guide, and put it in the summary?"""
    out = {}
    for name, (address, wording) in KEY_FACTS[app].items():
        says = re.compile(wording, re.I)
        body = guide["body"].split("## What we could not confirm")[0]
        out[name] = {
            "opened": any(re.search(address, url, re.I) for url in pages),
            "noted": any(says.search(f["fact"]) for f in guide["facts"]),
            "guide": bool(says.search(body)),
            "summary": bool(says.search(f"{guide['summary']} {guide['wait']}")),
        }
    return out


def report(file: Path) -> str:
    run = json.loads(file.read_text(encoding="utf-8"))
    guide, facts = run["guide"], follow(run["app"], run["guide"], run["pages"])
    stats = guide["stats"]
    totals = ", ".join(f"{step} {sum(f[step] for f in facts.values())}" for step in STEPS)
    lines = [f"{file.stem}: of {len(facts)} key facts, {totals}. {guide['verdict']}, {stats['pages_read']} pages, {stats['searches']} searches, {len(guide['facts'])} notes, {run['seconds']}s, ${stats['cost_usd']:.3f}"]
    lines += [f"   {name:36} " + " ".join(step if got[step] else "-" * len(step) for step in STEPS) for name, got in facts.items()]
    return "\n".join(lines)


def make(app: str, file: Path) -> None:
    load_dotenv(".env.local")
    started, pages, log = time.monotonic(), [], []

    def watch(event: dict) -> None:
        if event["type"] == "page":
            pages.append(event["url"])
        if event["type"] != "fact":
            log.append({"after": round(time.monotonic() - started), **event})

    file.parent.mkdir(parents=True, exist_ok=True)
    agent = Researcher(app, watch)
    try:
        guide = asyncio.run(agent.run())
    except Exception:  # keep what we paid for
        file.with_suffix(".unfinished.json").write_text(json.dumps({"pages": pages, "facts": [f.public() for f in agent.notes.facts], "log": log}, indent=1), encoding="utf-8")
        raise
    run = {"app": app, "seconds": round(time.monotonic() - started), "pages": pages, "guide": guide.model_dump(), "log": log}
    file.write_text(json.dumps(run, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1] == "--score":
        for name in sys.argv[2:]:
            print(report(Path(name)))
    else:
        make(sys.argv[1], Path(sys.argv[2]))
        print(report(Path(sys.argv[2])))
