# OAuth Guide

## Idea

Before users can connect their accounts to your product, you often need to create an OAuth app with each provider and get it approved. The rules are different for every provider, change often, and are spread across many pages.

OAuth Guide does this research for you. Enter an app's name or link, and an AI agent reads the provider's documentation and writes a guide you can share. It tells you:

- where to start and what to do next
- how long it takes
- what you need and what could block you
- which steps an AI agent can do, and which need a person

## Architecture

![Architecture diagram: the agent identifies the app, searches the web, reads pages, checks for duplicates and real quotes, saves notes, compares them with a checklist, searches for what is missing, then writes and checks the guide](docs/architecture.svg)

Blue is an outside service, yellow is a check done by plain code, and gray is the agent.

1. **Search.** The agent works out which app you mean, which websites are official, and where the developer documentation is.
2. **Read.** It follows links through the documentation and developer terms, saving useful facts as notes. It chooses which links to open and when to stop. It sees its notes and the links, but not old pages, which keeps costs low.
3. **Duplicate check.** One page often has several links. A page is skipped if its final address, or at least 80% of its wording, matches a page already read.
4. **Quote check.** Every fact needs an exact quote from the page. If our code can't find the quote, the fact is dropped. This is the main protection against made-up answers.
5. **Checklist.** The agent rereads important pages in small pieces, because AI misses details in long text. It then checks its notes against six questions:
   - Where do you register the app?
   - Is review needed?
   - Is commercial use restricted?
   - How long does approval take?
   - What does it cost?
   - What needs extra approval?
6. **Search again.** It searches the web only for questions still unanswered, up to twice each. Facts from other developers are labeled and can't decide the verdict.
7. **Write and fact-check.** It writes the guide using only its notes. A separate AI call compares each section with its sources, and our code adds any checklist answer that was left out.
8. **Verdict.** The AI answers five yes/no questions three times, and we keep the majority answers. Fixed rules turn them into a verdict such as "Ready today" or "Long approval".

The website uses Python and FastAPI, and shows the agent's progress live. AI models run through OpenRouter, and web search uses Tavily. You can choose the model and effort in the search bar. Models use temperature 0, or a fixed seed if they don't support it, but guides can still differ from run to run.

## Key decisions

- **A few guides plus live research, instead of 100 guides.** Provider rules change often, so a guide made today is more useful than one saved months ago.
- **No proof, no fact.** A wrong rule can cost a developer weeks, so a fact without an exact quote is dropped, and the guide lists what we could not confirm.
- **One agent instead of several.** One agent keeps all its notes together, costs less, and is easier to follow. A separate AI call checks its work.
- **Read official pages first, then search for gaps.** The provider's own pages come first. Other websites only fill in what they leave out.
- **Fixed rules decide the verdict.** This lets developers compare one app with another.

## Setup

It is built for Windows, macOS and Linux, and has been tested on macOS. You need:

- Python 3.12 or newer
- an [OpenRouter](https://openrouter.ai) API key for the AI model
- a [Tavily](https://tavily.com) API key for web search (the free plan is enough)

**1. Clone the project**

```bash
git clone https://github.com/AdityaKaleeswarGK/OAuth-Dev.git
cd OAuth-Dev
```

**2. Install and run**

On macOS or Linux:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env.local
# optional: add your two API keys to .env.local
.venv/bin/python -m uvicorn oauth_guide.site:app --port 8000
```

On Windows:

```bat
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env.local
rem optional: add your two API keys to .env.local
.venv\Scripts\python -m uvicorn oauth_guide.site:app --port 8000
```

**3. Open http://localhost:8000**

If you did not add your keys to `.env.local`, click **API keys** at the top of the site and paste them there. They stay in your browser tab, and the site never saves them. Saved guides need no keys.

## Evaluation

| Question | How we tested it | Result |
|---|---|---|
| Does the code work? | Automated tests, with a fake AI and a fake web | 122 of 122 pass |
| Does the agent find what matters? | We wrote down 12 facts from official pages, then looked for them in its guides | 11 to 12 found, against 8 to 9 for the same AI without the web |
| Does the checklist help? | We made guides for three apps with and without it, then looked for 19 key facts | 17 found, against 13 without it |
| Are the guides correct? | We compared 24 important claims with their sources | 16 correct, 6 wrong or misleading and now fixed, 2 could not be confirmed |

These tests are small and use the default model at low effort. The 12 facts and 24 claims were tested on an earlier version, and some facts were also used to improve the agent, so it may do worse on other apps. Every claim we checked is in [`data/checks.json`](data/checks.json).

To run the automated tests, use `.venv/bin/python -m pytest` (on Windows, `.venv\Scripts\python -m pytest`). They are free and need no API keys.

**References:** exploring a site link by link comes from [WebWalker](https://arxiv.org/abs/2501.07572), keeping only notes between pages comes from [IterResearch](https://arxiv.org/abs/2511.07327), and searching for whatever lacks evidence comes from [ADORE](https://arxiv.org/abs/2601.18267).

## Limitations

- **It researches, but does not register.** The agent does not create apps or send them for review, so no guide has been tested that way.
- **It can still make mistakes.** It can miss or misread a rule, so check the linked sources before relying on a guide.
- **It only reads public pages.** It cannot see anything behind a login, and some websites block it.
- **Guides get old.** Each one shows the date it was made, but does not update itself.
- **Most saved guides are from an earlier version.** They were made before the checklist was added, and some were corrected by hand.

## Budget

- Once a guide's research costs **20 cents**, the agent stops exploring and writes the guide.
- If the site has its own keys, its total AI spending is capped at **$1.25**. This does not apply to keys typed in by visitors.
