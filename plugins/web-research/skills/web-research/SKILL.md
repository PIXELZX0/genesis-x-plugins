---
name: web-research
description: Research a question on the web and answer it with cited sources. Use when the user asks about current events, prices, releases, documentation, or anything that needs facts from the web rather than memory, or asks you to "look up", "research", "find out" or "compare" something.
---

# Web research

Answer from sources you have actually read in this session, and cite them.

## Tools

- With the `browser` tool: `navigate` to a search page, `get_text` to read results and pages, `click` to follow links. Search with `https://duckduckgo.com/html/?q=<words>` (plain HTML, no scripts needed) or `https://www.bing.com/search?q=<words>`.
- Without a browser, use `bash`: `curl -sL --max-time 20 -A "Mozilla/5.0" "<url>" | python3 -c "import sys,html,re; t=re.sub(r'(?s)<(script|style).*?</\1>','',sys.stdin.read()); print(html.unescape(re.sub(r'<[^>]+>',' ',t))[:20000])"`.

## Method

1. Split the question into the facts you need. Write them down before searching.
2. Search for each fact with specific words: names, version numbers, dates. Try a second phrasing when the first gives nothing useful.
3. Open the primary source: official sites, documentation, papers, filings and changelogs before blogs and aggregators. Check each page's date.
4. Keep notes as you go: the claim, the URL, and the date of the page.
5. Where sources disagree, say so and say which one you trust and why.
6. Stop when every fact has a source, or when two more searches turned up nothing new.

## Answer

- Lead with the answer in one or two sentences.
- Then the details, each claim followed by its source as a Markdown link: `([Title](https://…))`.
- Say plainly what you could not confirm.
- Give dates for anything that changes over time ("as of 2026-03-01").
- Never cite a page you did not open.
