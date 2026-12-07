# OAuth Guide

Before users can click "Connect Gmail" in your product, you often have to **create an OAuth app and get it approved**. That takes minutes for some providers and months for others.

Type any app's name or website. An AI agent reads its documentation while you watch, then publishes a guide you can share: where to start, what to do next, how long it takes, what could stop you, and which steps an agent can do for you.

## Run it

You need Python 3.12, an [OpenRouter](https://openrouter.ai) key and a free [Tavily](https://tavily.com) key.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env.local        # then add your two keys
.venv/bin/uvicorn oauth_guide.site:app --port 8000
```

Open http://localhost:8000. A guide takes about two minutes and costs about 2.5 cents.

```bash
.venv/bin/python -m oauth_guide "Pipedrive"   # make a guide in the terminal
.venv/bin/python -m pytest                    # tests (free, no keys needed)
.venv/bin/python -m eval.known_facts          # does it find 12 known facts? (about 8 cents)
```

## How it works

```
name or website
   │
1  identify    which app is this, and which websites are its own?
2  search      five web searches
3  explore     read a page → save notes → choose the next link → repeat
4  sweep       look again for deadlines, limits and rule changes it missed
5  write       write the guide using only the notes
6  check       a second AI call compares every section with its sources
7  box         the summary (also checked) and the verdict
   │
shareable guide
```

Start reading at [`research.py`](oauth_guide/research.py). Every AI instruction is in [`prompts.py`](oauth_guide/prompts.py).

## Key decisions

| Decision | Why |
|---|---|
| **No proof, no fact.** Each fact needs an exact quote, and our code checks that the quote is really on the page. | This is the main defense against made-up facts. |
| **Code picks the verdict, not the AI.** The AI answers five yes/no questions and must cite its notes. Fixed rules do the rest. | Guides can be compared with each other. |
| **Explore live; no database of answers.** The agent picks links by meaning, from the text, the menu and "Next" buttons. | Rules change often. In our small test, using all three link types found 10 of 12 target pages; text links alone found 7. |
| **The AI sees only its notes and the current page.** | Each call stays small, cheap and focused. |
| **One agent, not a team.** | Simpler and cheaper. Research we read found small gains from teams for several times the cost. |
| **GPT-6 Luna.** | More accurate than Gemini 2.5 Flash Lite in our test (8 of 8 known facts, against 5 of 8). |
| **Files, not a database.** A saved guide is never overwritten. | A shared link never changes, and anyone can read the guides in [`data/guides`](data/guides). |

## What we checked

We compared 24 important claims with their official sources: **16 were correct, 5 were wrong or misleading (now fixed), and 3 could not be confirmed.** Each one is on the site's "How we checked" page and in [`data/checks.json`](data/checks.json).

- **Corrected:** Slack's guide missed a 2025 rule that badly limits commercial apps outside its Marketplace. The agent now looks for rule changes on every app and finds that one by itself.
- **Corrected:** Zoom's summary claimed any customer could connect through a private app. The summary is now fact-checked like the rest.
- **Could not confirm:** Slack's own pages disagree on how many workspaces you need before applying.

**Not tested by hand:** nobody has created these apps or sent them for review yet. The checking was done by Claude reading the sources.

## Limitations

- **A real quote can still be misread.** The final check catches some of this, not all.
- **Two runs can differ.** The agent reads at most 12 pages and may choose different ones.
- **Some documentation is hard to read.** Salesforce's help pages need a real browser. We fall back to the search engine's copy, but that guide is weaker, so it is not in the library.
- **It cannot see past a login**, so it knows what the documentation says, not what the dashboard shows.
- **It was tuned on a few apps**, so expect it to do worse on others.
- **One server only.** A run in progress is lost if the server restarts.
- **Spending stops at $1.25** (`SPEND_CAP_USD`), with limits on runs per visitor and per day.

## Credits

The exploring method follows [WebWalker](https://arxiv.org/abs/2501.07572), and keeping only notes between steps follows [IterResearch](https://arxiv.org/abs/2511.07327). We also learned from [node-DeepResearch](https://github.com/jina-ai/node-DeepResearch), [Crawl4AI](https://github.com/unclecode/crawl4ai) and [deep-research](https://github.com/dzhng/deep-research). No code was copied. Built with Claude Code.
