"""Try the page reader on real documentation: python -m scripts.try_pages"""
import asyncio, re, time
from collections import Counter

from dotenv import load_dotenv

from oauth_guide.page import read_page, word_count

load_dotenv(".env.local")
CASES = [  # address, a phrase that must be readable, a link that must be found
    ("https://developer.spotify.com/documentation/web-api/concepts/quota-modes", "Up to 5 authenticated Spotify users", r"concepts/apps$"),
    ("https://pipedrive.readme.io/docs/getting-started", "developer sandbox account", r"app-approval-process$"),
    ("https://docs.slack.dev/authentication/installing-with-oauth", "OAuth", r"slack-marketplace$"),
    ("https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification", "security assessment", r"sensitive-scope-verification"),
    ("https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/creating-an-oauth-app", "New OAuth app", r"scopes-for-oauth-apps$"),
    ("https://www.w3schools.com/python/python_intro.asp", "created by Guido van Rossum", r"python_getstarted"),
]

async def main():
    for url, phrase, pattern in CASES:
        start = time.time()
        try:
            p = await read_page(url)
            link = next((l for l in p.links if re.search(pattern, l.url)), None)
            text = re.sub(r"[*_`]|\s*\[L\d+\]", "", p.markdown)
            print("OK  " if phrase.lower() in re.sub(r"\s+", " ", text).lower() else "MISS", "text |", f"OK link ({link.place})" if link else "MISS link", "|", word_count(p.markdown), "words |", dict(Counter(l.place for l in p.links)), "|", p.via, f"| {time.time() - start:.1f}s |", p.title[:50])
        except Exception as err:
            print("FAIL", url, repr(err))

asyncio.run(main())
