# context-sandbox

Keeps large tool output out of an agent's context window. Commands and scripts run on the agent's default computer; their full output goes into a local SQLite FTS5 index, and the agent gets back only a short summary and the parts that match what it is looking for. It can search the index for more later.

- **MCP server** `context-sandbox:ctx` (`server/ctx_server.py`, Python standard library only): `ctx_execute`, `ctx_batch`, `ctx_index`, `ctx_search`, `ctx_sources`, `ctx_stats`, `ctx_purge`.
- **Skill** `context-sandbox:context-sandbox`: when to use the tools and how to write scripts that print only the answer.
- **Hooks** (`hooks/hooks.json`, Genesis X 0.9.4 or later; Claude Code's format):
  - `PreToolUse` on `read_file`: a whole-file read of a file over `CTX_READ_BYTES` (32 KB) is refused, with the file's size and how to read a range or index it instead. Reads with `offset` or `limit` run as usual.
  - `PostToolUse` on `bash` and `grep`: output over `CTX_HOOK_BYTES` (8 KB) is indexed whole, and the agent sees its size, the label, the lines about errors (for failed commands) and its first and last lines instead.

## How it works

1. `ctx_execute` writes the code to a temporary file and runs it (`bash`, `python3` or `node`) in its own process group, killed as a group on timeout (60 s by default, 120 s at most).
2. Output up to `CTX_INLINE_BYTES` (4 KB) is returned whole. Larger output is split into chunks of at most 4 KB (Markdown on headings, with the heading path as the chunk's title; other text on lines, preferring blank lines) and indexed twice: Porter-stemmed words and trigrams.
3. The reply is the output's size and label, plus the chunks that best match the call's `intent`, or the output's first and last lines without one.
4. `ctx_search` ranks each index with BM25 and joins the two rankings with Reciprocal Rank Fusion (1/(60 + rank)), so stemmed words and parts of paths, ids and names both find their chunks. Each hit shows the matching lines of its chunk with one line of context, at most 800 B.

The index lives in `~/.genesis-x/context-sandbox/context.db` on the computer (WAL mode). Sources older than `CTX_RETENTION_DAYS` (14) are dropped when the server starts.

## Settings

| Setting | Default | |
|---|---|---|
| `CTX_INLINE_BYTES` | `4096` | Output up to this size is returned whole |
| `CTX_RETENTION_DAYS` | `14` | Drop sources older than this; `0` keeps them |
| `CTX_HOOK_BYTES` | `8192` | The hook indexes `bash`/`grep` output larger than this; `0` turns it off |
| `CTX_READ_BYTES` | `32768` | The hook refuses whole-file reads of larger files; `0` turns it off |

The `bash` tool returns at most 30 KB of a command's output, so that is the most the hook indexes; run commands with `ctx_execute` to index everything they print.

The design follows [mksglu/context-mode](https://github.com/mksglu/context-mode) (sandboxed runs, an FTS5 index, BM25 and trigram rankings joined by RRF). This is an independent implementation; no code is taken from it.
