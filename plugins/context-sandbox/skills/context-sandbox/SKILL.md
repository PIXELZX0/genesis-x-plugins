---
name: context-sandbox
description: Keep big output out of your context. Before running a command, reading a file or fetching a page whose output may be large (logs, test or build output, git log/diff, find/grep over a tree, JSON or CSV data, API responses, long docs or web pages), run it through the context-sandbox tools - they index the full output on the computer and return only a summary and the parts you ask for. Also use it to search output you indexed earlier.
---

# Working with large output through context-sandbox

Every byte a tool returns stays in your context for the rest of the run. The `context-sandbox:ctx` MCP server runs work on the computer, keeps the full output in a local search index, and gives you back only what you need. Use it through the `mcp` tool, with the arguments in `args`:

```json
{"command": "call context-sandbox:ctx ctx_execute", "args": {"language": "bash", "code": "cd ~/app && npm test 2>&1", "intent": "failing tests and their error messages"}}
```

## When to use it

Use the plain `bash`/`read` tools for output you know is small (a short file, `ls` of one folder, `git status`). Use context-sandbox when output may be over a few KB:

| Instead of | Use |
|---|---|
| a command with long output (tests, builds, logs, `git log`, `find`, `docker logs`) | `ctx_execute` with an `intent` |
| several such commands to gather context | `ctx_batch` with `commands` and `queries` |
| reading a large file, a folder of docs, or a web page | `ctx_index` with `path` or `url` and `queries` |
| looking at something indexed earlier | `ctx_search` |

## The tools

- **`ctx_execute`** `{language, code, intent?, cwd?, timeout?, label?, max_inline?}`: runs `bash`, `python` or `node` code. Output up to 4 KB comes back whole. Larger output is indexed: you get its size, the label, and the parts matching `intent` (or its first and last lines when there is no intent). Timeout 60 s by default, 120 s at most; start longer jobs in the background with your own tools.
- **`ctx_batch`** `{commands: [..] or [{label, command}], queries: [..]}`: runs the bash commands one after another, indexes each output, and answers every query over them in one reply.
- **`ctx_index`** `{path | url | content, source?, queries?}`: indexes a file, a folder of text files (skipping `.git`, `node_modules`, binaries), a web page (turned into text with its headings) or a text, and searches it right away when you give `queries`. Indexing the same source again replaces it.
- **`ctx_search`** `{queries, source?, limit?, offset?}`: searches the index; `source` is a label, a prefix ending in `*` (`"exec:*"`, `"docs/*"`) or a list. A `More: offset N` line pages on. `{source, chunk}` reads one chunk whole.
- **`ctx_sources`**, **`ctx_stats`**, **`ctx_purge`** `{source? | older_than_days? | all?}`: list what is indexed, see how much was kept out of context, delete sources.

## Write code that prints the answer

The best result is a script that prints only what you need, so nothing large is returned at all:

```json
{"command": "call context-sandbox:ctx ctx_execute", "args": {"language": "python", "code": "import json\nd = json.load(open('/home/me/data/orders.json'))\nbad = [o['id'] for o in d if o['total'] < 0]\nprint(len(d), 'orders;', len(bad), 'negative:', bad[:20])"}}
```

- Count, filter and aggregate in the script (`grep -c`, `wc -l`, `jq`, Python) instead of printing raw data.
- When you do need raw output, give a precise `intent`: words that will appear in the lines you want (`"error FAILED panicked"`, `"migration 0046"`), not a question.
- Give each run a short `label` (`"api-tests"`) so you can search it later: `ctx_search {"queries": ["timeout"], "source": "exec:api-tests"}`.
- The search matches stemmed words and parts of words, so file paths, ids and function names work as queries.

## When a hook steps in

- A whole-file `read_file` of a large file is refused, with its size: read a range (`offset`, `limit`), or `ctx_index` the file with `queries`.
- Large `bash` or `grep` output is replaced by a summary that names its label: search it with `ctx_search` and that `source` (or read a chunk whole with `chunk`) rather than running the command again.

## Notes

- The index is a SQLite file on the computer (`~/.genesis-x/context-sandbox/context.db`), shared by this agent's runs on that computer. Sources older than 14 days are dropped (the plugin's `CTX_RETENTION_DAYS` setting).
- Code runs as you, with your files and network, like your `bash` tool. It is not an isolation boundary: do not run what you would not run in `bash`.
- If a call fails because the server is missing, run `mcp list` to check that `context-sandbox:ctx` is there; it needs `python3` on the default computer.
