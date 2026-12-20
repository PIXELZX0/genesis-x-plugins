#!/usr/bin/env python3
"""context-sandbox: keep large tool output out of the agent's context.

An MCP server over stdio (one JSON-RPC message per line) for Genesis X. Commands and
scripts run here, on the agent's computer; their full output goes into a local SQLite
FTS5 index, and the agent gets back only a short summary and the parts that match what
it is looking for. It can search the index for more at any time.

Only the Python standard library is used. Settings come from the environment:

  CTX_DB              the index file (default ~/.genesis-x/context-sandbox/context.db)
  CTX_INLINE_BYTES    output up to this size is returned whole (default 4096)
  CTX_RETENTION_DAYS  sources older than this are dropped at start (default 14, 0 = never)
  CTX_HOOK_BYTES      the PostToolUse hook indexes bash/grep output larger than this
                      (default 8192, 0 = off)
  CTX_READ_BYTES      the PreToolUse hook refuses whole-file reads of larger files
                      (default 32768, 0 = off)

Run with `--hook` it is a Genesis X / Claude Code command hook instead: it reads one
event as JSON on stdin and prints its answer (see hooks/hooks.json).

The idea follows mksglu/context-mode (sandboxed runs, an FTS5 index, BM25 ranking fused
with a trigram index by Reciprocal Rank Fusion); this is an independent implementation.
"""
import html.parser
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

VERSION = "1.1.0"
UA = "GenesisX-ContextSandbox/" + VERSION


def env_int(name, default):
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


DB_PATH = os.path.expanduser(os.environ.get("CTX_DB", "").strip() or "~/.genesis-x/context-sandbox/context.db")
INLINE_BYTES = max(256, env_int("CTX_INLINE_BYTES", 4096))
RETENTION_DAYS = env_int("CTX_RETENTION_DAYS", 14)
HOOK_BYTES = env_int("CTX_HOOK_BYTES", 8192)
READ_BYTES = env_int("CTX_READ_BYTES", 32768)

# The control plane waits 150 s for one MCP call, so a run must finish well before that.
MAX_TIMEOUT = 120
DEFAULT_TIMEOUT = 60
CHUNK_BYTES = 4096        # largest chunk stored in the index
SNIPPET_BYTES = 800       # largest part of one chunk shown in a reply
REPLY_BYTES = 16384       # largest reply of any tool
PREVIEW_BYTES = 1500      # head + tail shown for an indexed run without an intent
MAX_CAPTURE = 64 << 20    # output kept from one run
MAX_FILE = 4 << 20        # largest file indexed from a folder
MAX_URL = 16 << 20        # largest page fetched
RRF_K = 60

LANGS = {
    "bash": (["bash"], ".sh"),
    "sh": (["sh"], ".sh"),
    "shell": (["bash"], ".sh"),
    "python": (["python3"], ".py"),
    "python3": (["python3"], ".py"),
    "node": (["node"], ".js"),
    "javascript": (["node"], ".js"),
    "js": (["node"], ".js"),
}


def log(*a):
    print("[context-sandbox]", *a, file=sys.stderr, flush=True)


class ToolError(Exception):
    pass


# ---------------------------------------------------------------------------- text


def nbytes(s):
    return len(s.encode("utf-8", "replace"))


def cut(s, limit):
    """At most `limit` bytes of s, cut on a whole character."""
    b = s.encode("utf-8", "replace")
    if len(b) <= limit:
        return s
    return b[:limit].decode("utf-8", "ignore")


def human(n):
    return f"{n:,} B"


def decode(b):
    return b.decode("utf-8", "replace")


def looks_binary(b):
    return b"\0" in b[:8192]


HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")


MD_SIGNAL = re.compile(r"^\s*([-*+] |\d+\. |\||```|> )|\*\*|\]\(")


def looks_markdown(lines):
    """Headings that stand alone (a blank line before, no '#' line after) and other
    Markdown on the page: so '#' comments in code, configs and logs are not headings."""
    head = lines[:2000]
    good = [
        i
        for i, l in enumerate(head)
        if HEADING.match(l)
        and (i == 0 or not head[i - 1].strip())
        and (i + 1 >= len(head) or not head[i + 1].lstrip().startswith("#"))
    ]
    filled = [l for l in head if l.strip()]
    indented = sum(1 for l in filled if l[:1] in (" ", "\t"))
    if filled and indented > len(filled) * 0.4:  # code
        return False
    return len(good) >= 2 and any(MD_SIGNAL.search(l) for l in head)


def chunk_text(text, markdown=None):
    """Split text into (title, body) chunks of at most CHUNK_BYTES.

    Markdown is split on headings and each chunk is titled with its heading path; a code
    fence is kept whole when it fits. Other text is split on lines, preferring blank
    lines, and titled with its line range."""
    lines = text.splitlines()
    if markdown is None:
        markdown = looks_markdown(lines)
    sections = []  # (title, [(lineno, line)])
    if markdown:
        path, cur, fenced = [], [], False
        title = ""
        for i, line in enumerate(lines, 1):
            if FENCE.match(line):
                fenced = not fenced
            m = None if fenced else HEADING.match(line)
            if m:
                if cur:
                    sections.append((title, cur))
                level = len(m.group(1))
                path = path[: level - 1] + [m.group(2).strip()]
                title = " › ".join(path)
                cur = [(i, line)]
            else:
                cur.append((i, line))
        if cur:
            sections.append((title, cur))
    else:
        sections = [("", list(enumerate(lines, 1)))]

    chunks = []
    for title, sec in sections:
        buf, size, start = [], 0, None
        fenced = False

        def flush():
            nonlocal buf, size, start
            if buf and any(l.strip() for _, l in buf):
                body = "\n".join(l for _, l in buf)
                t = title or f"lines {buf[0][0]}-{buf[-1][0]}"
                chunks.append((t, body))
            buf, size, start = [], 0, None

        for no, line in sec:
            lb = nbytes(line) + 1
            if lb > CHUNK_BYTES:  # one huge line (minified JSON, a long log line)
                flush()
                rest = line
                while rest:
                    part = cut(rest, CHUNK_BYTES - 1)
                    if not part:
                        break
                    chunks.append((title or f"line {no}", part))
                    rest = rest[len(part):]
                continue
            if FENCE.match(line):
                fenced = not fenced
            # Past half a chunk, break at a blank line outside a fence.
            if buf and not fenced and not line.strip() and size > CHUNK_BYTES // 2:
                flush()
                continue
            if size + lb > CHUNK_BYTES:
                flush()
            buf.append((no, line))
            size += lb
        flush()
    return chunks


WORD = re.compile(r"[\w][\w.\-/:]*", re.UNICODE)


def terms(query):
    """Words of a query, lowercased, without FTS5 syntax."""
    out = []
    for w in WORD.findall(query or ""):
        w = w.strip(".-/:").lower()
        if w and w not in out:
            out.append(w)
    return out


def fts_or(words, min_len=1):
    words = [w for w in words if len(w) >= min_len]
    return " OR ".join('"' + w.replace('"', '""') + '"' for w in words)


def snippet(body, words, limit=SNIPPET_BYTES):
    """The part of a chunk that shows the query's words: matching lines with one line of
    context around them, or the start of the chunk when no line matches."""
    if nbytes(body) <= limit:
        return body.strip("\n")
    lines = body.split("\n")
    lw = [w.lower() for w in words]
    hits = [i for i, l in enumerate(lines) if any(w in l.lower() for w in lw)]
    if not hits:
        return cut(body, limit).rstrip() + " …"
    keep = []
    for i in hits:
        for j in (i - 1, i, i + 1):
            if 0 <= j < len(lines) and j not in keep and (j == i or lines[j].strip()):
                keep.append(j)
    keep.sort()
    out, size, prev = [], 0, None
    for j in keep:
        piece = lines[j]
        if prev is not None and j != prev + 1:
            piece = "…\n" + piece
        if size + nbytes(piece) + 1 > limit:
            if not out:
                out.append(cut(piece, limit))
            out.append("…")
            break
        out.append(piece)
        size += nbytes(piece) + 1
        prev = j
    return "\n".join(out)


class TextOf(html.parser.HTMLParser):
    """Readable text of an HTML page, with headings kept as Markdown."""

    SKIP = {"script", "style", "noscript", "svg", "template", "head"}
    BLOCK = {"p", "div", "section", "article", "li", "tr", "br", "pre", "table", "ul", "ol", "header", "footer", "nav", "main", "aside", "blockquote", "dd", "dt"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.pre, self.title = [], 0, 0, ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag == "pre":
            self.pre += 1
            if self.pre == 1:
                self.out.append("\n```\n")
        elif re.fullmatch(r"h[1-6]", tag) and not self.pre:
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in self.BLOCK and not self.pre:
            self.out.append("\n")
        elif tag == "td" or tag == "th":
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False
        if tag == "pre" and self.pre:
            self.pre -= 1
            if not self.pre:
                self.out.append("\n```\n")
        elif (re.fullmatch(r"h[1-6]", tag) or tag in self.BLOCK) and not self.pre:
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self.skip:
            return
        self.out.append(data)

    def text(self):
        parts = re.split(r"(\n```\n.*?\n```\n)", "".join(self.out), flags=re.S)
        for i in range(0, len(parts), 2):  # prose: squeeze whitespace; code: keep it
            t = re.sub(r"[ \t\r\f\v]+", " ", parts[i].replace("\u00b6", ""))
            parts[i] = re.sub(r" *\n *", "\n", t)
        return re.sub(r"\n{3,}", "\n\n", "".join(parts)).strip()


# ---------------------------------------------------------------------------- store


class Store:
    def __init__(self, path):
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS sources(
              id INTEGER PRIMARY KEY, label TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
              bytes INTEGER NOT NULL, chunks INTEGER NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS chunks(
              id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL, seq INTEGER NOT NULL,
              title TEXT NOT NULL, body TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS chunks_source ON chunks(source_id);
            CREATE VIRTUAL TABLE IF NOT EXISTS fts_words USING fts5(
              title, body, content='chunks', content_rowid='id', tokenize='porter unicode61');
            CREATE TABLE IF NOT EXISTS stats(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
            """
        )
        # The trigram tokenizer needs SQLite 3.34; without it, search uses words only.
        try:
            self.db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS fts_tri USING fts5("
                "title, body, content='chunks', content_rowid='id', tokenize='trigram')"
            )
            self.tables = ("fts_words", "fts_tri")
        except sqlite3.OperationalError as e:
            log("no trigram index:", e)
            self.tables = ("fts_words",)

    def bump(self, **kv):
        for k, v in kv.items():
            self.db.execute(
                "INSERT INTO stats(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = value + excluded.value",
                (k, int(v)),
            )

    def stat(self, key):
        r = self.db.execute("SELECT value FROM stats WHERE key = ?", (key,)).fetchone()
        return r[0] if r else 0

    def _drop(self, source_id):
        for cid, title, body in self.db.execute(
            "SELECT id, title, body FROM chunks WHERE source_id = ?", (source_id,)
        ).fetchall():
            for t in self.tables:
                self.db.execute(f"INSERT INTO {t}({t}, rowid, title, body) VALUES('delete', ?, ?, ?)", (cid, title, body))
        self.db.execute("DELETE FROM chunks WHERE source_id = ?", (source_id,))
        self.db.execute("DELETE FROM sources WHERE id = ?", (source_id,))

    def put(self, label, kind, text, markdown=None):
        """Index text under label, replacing what was there. Returns the chunk count."""
        chunks = chunk_text(text, markdown)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            old = self.db.execute("SELECT id FROM sources WHERE label = ?", (label,)).fetchone()
            if old:
                self._drop(old[0])
            cur = self.db.execute(
                "INSERT INTO sources(label, kind, bytes, chunks, created) VALUES(?, ?, ?, ?, ?)",
                (label, kind, nbytes(text), len(chunks), time.time()),
            )
            sid = cur.lastrowid
            for seq, (title, body) in enumerate(chunks):
                c = self.db.execute(
                    "INSERT INTO chunks(source_id, seq, title, body) VALUES(?, ?, ?, ?)", (sid, seq, title, body)
                )
                for t in self.tables:
                    self.db.execute(f"INSERT INTO {t}(rowid, title, body) VALUES(?, ?, ?)", (c.lastrowid, title, body))
            self.bump(indexed_bytes=nbytes(text), indexed_sources=1)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return len(chunks)

    def unique_label(self, base):
        label, n = base, 2
        while self.db.execute("SELECT 1 FROM sources WHERE label = ?", (label,)).fetchone():
            label = f"{base}#{n}"
            n += 1
        return label

    def source_filter(self, source):
        """SQL and parameters limiting chunks to a source: an exact label, or a prefix
        when it ends with '*'. A list matches any of its entries."""
        if not source:
            return "", []
        items = source if isinstance(source, list) else [source]
        parts, params = [], []
        for s in items:
            s = str(s)
            if s.endswith("*"):
                parts.append("s.label LIKE ? ESCAPE '\\'")
                params.append(s[:-1].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
            else:
                parts.append("s.label = ?")
                params.append(s)
        return " AND (" + " OR ".join(parts) + ")", params

    def _ranked(self, table, match, source, limit):
        where, params = self.source_filter(source)
        sql = (
            f"SELECT c.id FROM {table} f JOIN chunks c ON c.id = f.rowid JOIN sources s ON s.id = c.source_id "
            f"WHERE {table} MATCH ?{where} ORDER BY bm25({table}, 2.0, 1.0) LIMIT ?"
        )
        try:
            return [r[0] for r in self.db.execute(sql, [match] + params + [limit]).fetchall()]
        except sqlite3.OperationalError as e:
            log("search", table, e)
            return []

    def search(self, query, source=None, limit=5, offset=0):
        """Chunks for a query, best first: BM25 on stemmed words and on trigrams, joined by
        Reciprocal Rank Fusion. Returns (rows, words, more)."""
        words = terms(query)
        if not words:
            return [], words, False
        want = offset + limit + 1
        pool = max(50, want * 4)
        lists = []
        m = fts_or(words)
        if m:
            lists.append(self._ranked("fts_words", m, source, pool))
        m = fts_or(words, min_len=3)
        if m and "fts_tri" in self.tables:
            lists.append(self._ranked("fts_tri", m, source, pool))
        score = {}
        for ranked in lists:
            for rank, cid in enumerate(ranked):
                score[cid] = score.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
        ids = sorted(score, key=lambda c: -score[c])
        page = ids[offset: offset + limit]
        more = len(ids) > offset + limit
        rows = []
        for cid in page:
            r = self.db.execute(
                "SELECT s.label, c.seq, s.chunks, c.title, c.body FROM chunks c JOIN sources s ON s.id = c.source_id WHERE c.id = ?",
                (cid,),
            ).fetchone()
            if r:
                rows.append(r)
        return rows, words, more

    def chunk(self, label, seq):
        return self.db.execute(
            "SELECT s.label, c.seq, s.chunks, c.title, c.body FROM chunks c JOIN sources s ON s.id = c.source_id WHERE s.label = ? AND c.seq = ?",
            (label, seq),
        ).fetchone()

    def sources(self, source=None, limit=50):
        where, params = self.source_filter(source)
        return self.db.execute(
            f"SELECT s.label, s.kind, s.bytes, s.chunks, s.created FROM sources s WHERE 1=1{where} ORDER BY s.created DESC LIMIT ?",
            params + [limit],
        ).fetchall()

    def purge(self, source=None, older_than=None):
        where, params = self.source_filter(source)
        if older_than is not None:
            where += " AND s.created < ?"
            params.append(time.time() - older_than)
        ids = [r[0] for r in self.db.execute(f"SELECT s.id FROM sources s WHERE 1=1{where}", params).fetchall()]
        if not ids:
            return 0
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for i in ids:
                self._drop(i)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return len(ids)


_store = None


def store():
    global _store
    if _store is None:
        _store = Store(DB_PATH)
        if RETENTION_DAYS > 0:
            try:
                n = _store.purge(older_than=RETENTION_DAYS * 86400)
                if n:
                    log(f"dropped {n} sources older than {RETENTION_DAYS} days")
            except sqlite3.Error as e:
                log("retention", e)
    return _store


# ---------------------------------------------------------------------------- running


def child_env():
    env = dict(os.environ)
    for k in ("NODE_OPTIONS", "PYTHONSTARTUP", "PYTHONINSPECT", "BASH_ENV", "ENV"):
        env.pop(k, None)
    env.setdefault("PAGER", "cat")
    env.setdefault("GIT_PAGER", "cat")
    env["NO_COLOR"] = "1"
    return env


def run(argv, cwd, timeout):
    """Run argv in its own process group. Returns (exit, stdout, stderr, seconds, timed_out)."""
    start = time.time()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(
            argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=child_env(), start_new_session=True
        )
        timed_out = False
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        if timed_out:
            # Kill the whole process group, not just the shell.
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            p.wait()
        out.seek(0)
        err.seek(0)
        o, e = out.read(MAX_CAPTURE), err.read(MAX_CAPTURE)
    return p.returncode, decode(o), decode(e), time.time() - start, timed_out


def workdir(cwd):
    d = os.path.expanduser(cwd) if cwd else os.path.expanduser("~")
    if not os.path.isdir(d):
        raise ToolError(f"cwd {cwd!r} is not a folder")
    return d


def clamp_timeout(v):
    try:
        t = float(v) if v is not None else DEFAULT_TIMEOUT
    except (TypeError, ValueError):
        raise ToolError("timeout must be a number of seconds")
    return max(1.0, min(float(MAX_TIMEOUT), t))


def render_hits(rows, words, total_limit):
    out, size = [], 0
    for label, seq, count, title, body in rows:
        head = f"[{label} · chunk {seq + 1}/{count}" + (f" · {title}" if title else "") + "]"
        piece = head + "\n" + snippet(body, words)
        if size + nbytes(piece) > total_limit:
            if not out:
                out.append(cut(piece, total_limit))
            break
        out.append(piece)
        size += nbytes(piece) + 2
    return out


def preview(text, limit=PREVIEW_BYTES):
    lines = text.rstrip("\n").split("\n")
    head, tail, size = [], [], 0
    i, j = 0, len(lines) - 1
    while i <= j:
        for side in (0, 1):
            if i > j:
                break
            line = cut(lines[i] if side == 0 else lines[j], 300)
            if size + nbytes(line) + 1 > limit:
                i = j + 1
                break
            size += nbytes(line) + 1
            if side == 0:
                head.append(line)
                i += 1
            else:
                tail.insert(0, line)
                j -= 1
    skipped = len(lines) - len(head) - len(tail)
    if skipped <= 0:
        return "\n".join(head + tail)
    return "\n".join(head) + f"\n… {skipped:,} lines not shown …\n" + "\n".join(tail)


def label_for(prefix, hint, given=None):
    """A source label: `prefix:given` as is (indexing it again replaces it), or a new
    label made from the hint."""
    if given and str(given).strip():
        return f"{prefix}:{str(given).strip()[:80]}"
    hint = re.sub(r"\s+", " ", (hint or "").strip())[:60].strip()
    return store().unique_label(f"{prefix}:{hint}" if hint else prefix)


def report_output(kind, hint, given, text, intent, inline_limit):
    """Text whole when small, otherwise indexed with a summary and the matching parts."""
    st = store()
    raw = nbytes(text)
    if raw <= inline_limit:
        st.bump(raw_bytes=raw, returned_bytes=raw, calls=1)
        return text.rstrip("\n"), None
    label = label_for(kind, hint, given)
    n = st.put(label, kind, text)
    lines = text.count("\n") + 1
    parts = [f"{human(raw)}, {lines:,} lines: indexed as {label!r} ({n} chunks)."]
    if intent:
        rows, words, _ = st.search(intent, source=label, limit=4)
        hits = render_hits(rows, words, 3000)
        if hits:
            parts.append(f"Best matches for {intent!r}:\n\n" + "\n\n".join(hits))
        else:
            parts.append(f"Nothing matched {intent!r}. Start and end of the output:\n\n" + preview(text))
    else:
        parts.append("Start and end of the output:\n\n" + preview(text))
    parts.append(f'More: ctx_search {{"queries": ["…"], "source": {json.dumps(label)}}}')
    reply = "\n\n".join(parts)
    st.bump(raw_bytes=raw, returned_bytes=nbytes(reply), calls=1)
    return reply, label


# ---------------------------------------------------------------------------- tools


def tool_execute(a):
    lang = str(a.get("language") or "bash").lower()
    if lang not in LANGS:
        raise ToolError(f"language must be one of {', '.join(sorted(LANGS))}")
    code = a.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ToolError("code is required")
    cwd = workdir(a.get("cwd"))
    timeout = clamp_timeout(a.get("timeout"))
    inline = int(a.get("max_inline") or INLINE_BYTES)
    inline = max(0, min(REPLY_BYTES, inline))
    argv, ext = LANGS[lang]
    fd, path = tempfile.mkstemp(prefix="ctx-", suffix=ext)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(code)
        code_rc, out, err, secs, timed_out = run(argv + [path], cwd, timeout)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    status = f"timed out after {timeout:g} s" if timed_out else f"exit {code_rc}"
    head = f"{status} · {secs:.1f} s" + ("" if out.strip() else " · no output")
    first = code.strip().split("\n")[0]
    body, _ = report_output("exec", first, a.get("label"), out, a.get("intent"), inline)
    parts = [head]
    if body.strip():
        parts.append(body)
    if err.strip():
        e = err.rstrip("\n")
        if nbytes(e) > 2000:
            label = label_for("stderr", first, a.get("label"))
            store().put(label, "stderr", err)
            e = "…\n" + cut(e[-3000:], 2000) + f"\n(stderr is {human(nbytes(err))}; whole text indexed as {label!r})"
        parts.append("stderr:\n" + e)
    return "\n\n".join(parts), code_rc != 0 or timed_out


def tool_batch(a):
    cmds = a.get("commands")
    if not isinstance(cmds, list) or not cmds:
        raise ToolError("commands must be a non-empty list")
    queries = a.get("queries") or []
    if isinstance(queries, str):
        queries = [queries]
    cwd = workdir(a.get("cwd"))
    budget = clamp_timeout(a.get("timeout") or MAX_TIMEOUT)
    deadline = time.time() + budget
    st = store()
    lines, labels, raw = [], [], 0
    for i, c in enumerate(cmds):
        if isinstance(c, dict):
            command, name = c.get("command"), c.get("label")
        else:
            command, name = c, None
        if not isinstance(command, str) or not command.strip():
            raise ToolError(f"command {i + 1} is empty")
        given = name
        name = name or command.strip().split("\n")[0]
        left = deadline - time.time()
        if left < 1:
            lines.append(f"- {name[:80]}: not run, the batch ran out of time")
            continue
        rc, out, err, secs, timed_out = run(["bash", "-c", command], cwd, left)
        text = out + (("\n--- stderr ---\n" + err) if err.strip() else "")
        label = label_for("batch", name, given)
        n = st.put(label, "batch", text) if text.strip() else 0
        labels.append(label)
        raw += nbytes(text)
        status = "timed out" if timed_out else f"exit {rc}"
        lines.append(f"- {label}: {status} · {secs:.1f} s · {human(nbytes(text))} · {n} chunks")
    parts = ["Ran " + str(len(cmds)) + " commands:\n" + "\n".join(lines)]
    per = max(1500, (REPLY_BYTES - 2000) // max(1, len(queries)))
    for q in queries:
        rows, words, _ = st.search(str(q), source=labels, limit=int(a.get("limit") or 3))
        hits = render_hits(rows, words, per)
        parts.append(f"## {q}\n\n" + ("\n\n".join(hits) if hits else "(no match)"))
    if not queries:
        parts.append("No queries given. Search the output with ctx_search, source \"batch:*\" or one of the labels above.")
    reply = cut("\n\n".join(parts), REPLY_BYTES)
    st.bump(raw_bytes=raw, returned_bytes=nbytes(reply), calls=1)
    return reply, False


TEXT_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build", ".next", ".cache"}


def fetch_url(url):
    if not re.match(r"^https?://", url):
        raise ToolError("url must start with http:// or https://")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,text/plain,application/json,*/*;q=0.5"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read(MAX_URL + 1)
            ctype = r.headers.get("content-type", "")
    except urllib.error.HTTPError as e:
        raise ToolError(f"{url}: HTTP {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise ToolError(f"{url}: {getattr(e, 'reason', e)}")
    if len(data) > MAX_URL:
        raise ToolError(f"{url} is larger than {human(MAX_URL)}")
    m = re.search(r"charset=([\w-]+)", ctype)
    text = data.decode(m.group(1) if m else "utf-8", "replace")
    if "html" in ctype or re.match(r"\s*<(!doctype|html)", text[:200], re.I):
        p = TextOf()
        p.feed(text)
        title = re.sub(r"\s+", " ", p.title).strip()
        text = (f"# {title}\n\n" if title else "") + p.text()
    elif "json" in ctype:
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except ValueError:
            pass
    return text


def tool_index(a):
    st = store()
    given = [k for k in ("path", "content", "url") if a.get(k)]
    if len(given) != 1:
        raise ToolError("give exactly one of path, content or url")
    indexed = []  # (label, bytes, chunks)
    if a.get("content"):
        text = str(a["content"])
        label = str(a.get("source") or "") or label_for("text", text.strip().split("\n")[0])
        indexed.append((label, nbytes(text), st.put(label, "text", text)))
    elif a.get("url"):
        url = str(a["url"])
        text = fetch_url(url)
        label = str(a.get("source") or url)
        indexed.append((label, nbytes(text), st.put(label, "url", text, markdown=True)))
    else:
        path = os.path.abspath(os.path.expanduser(str(a["path"])))
        if os.path.isfile(path):
            files = [path]
        elif os.path.isdir(path):
            files = []
            for root, dirs, names in os.walk(path):
                dirs[:] = sorted(d for d in dirs if d not in TEXT_SKIP_DIRS and not d.startswith("."))
                for n in sorted(names):
                    files.append(os.path.join(root, n))
                if len(files) > 5000:
                    raise ToolError(f"{path} has more than 5000 files; index a smaller folder")
        else:
            raise ToolError(f"{path} does not exist")
        prefix = a.get("source")
        skipped = 0
        for f in files:
            try:
                if os.path.getsize(f) > MAX_FILE:
                    skipped += 1
                    continue
                with open(f, "rb") as h:
                    data = h.read()
            except OSError:
                skipped += 1
                continue
            if looks_binary(data):
                skipped += 1
                continue
            text = decode(data)
            rel = os.path.relpath(f, path) if f != path else os.path.basename(f)
            label = f"{prefix}/{rel}" if prefix and len(files) > 1 else (prefix or f)
            md = True if f.lower().endswith((".md", ".markdown", ".mdx")) else None if f.lower().endswith(".txt") else False
            indexed.append((label, len(data), st.put(label, "file", text, markdown=md)))
        if not indexed:
            raise ToolError(f"no text files to index in {path}")
        if skipped:
            indexed.append((f"({skipped} binary, unreadable or larger than {human(MAX_FILE)} files skipped)", 0, 0))
    total = sum(b for _, b, _ in indexed)
    shown = indexed[:20]
    lines = [f"- {l}: {human(b)}, {n} chunks" if n else f"- {l}" for l, b, n in shown]
    if len(indexed) > len(shown):
        lines.append(f"- … and {len(indexed) - len(shown)} more")
    parts = [f"Indexed {human(total)}:\n" + "\n".join(lines)]
    queries = a.get("queries") or []
    if isinstance(queries, str):
        queries = [queries]
    labels = [l for l, _, n in indexed if n]
    src = labels if len(labels) <= 50 else [str(a.get("source")) + "/*"] if a.get("source") else None
    for q in queries:
        rows, words, _ = st.search(str(q), source=src, limit=int(a.get("limit") or 3))
        hits = render_hits(rows, words, max(1500, (REPLY_BYTES - 2000) // len(queries)))
        parts.append(f"## {q}\n\n" + ("\n\n".join(hits) if hits else "(no match)"))
    reply = cut("\n\n".join(parts), REPLY_BYTES)
    st.bump(raw_bytes=total, returned_bytes=nbytes(reply), calls=1)
    return reply, False


def tool_search(a):
    st = store()
    if a.get("source") and a.get("chunk") is not None:
        r = st.chunk(str(a["source"]), int(a["chunk"]) - 1)
        if not r:
            raise ToolError(f"{a['source']!r} has no chunk {a['chunk']}")
        label, seq, count, title, body = r
        text = f"[{label} · chunk {seq + 1}/{count}" + (f" · {title}" if title else "") + "]\n" + body
        st.bump(returned_bytes=nbytes(text), calls=1)
        return text, False
    queries = a.get("queries")
    if isinstance(queries, str):
        queries = [queries]
    if not queries:
        raise ToolError("queries is required (or source and chunk to read one chunk whole)")
    limit = max(1, min(20, int(a.get("limit") or 5)))
    offset = max(0, int(a.get("offset") or 0))
    per = max(1500, (REPLY_BYTES - 1000) // len(queries))
    parts = []
    for q in queries:
        rows, words, more = st.search(str(q), source=a.get("source"), limit=limit, offset=offset)
        hits = render_hits(rows, words, per)
        body = "\n\n".join(hits) if hits else "(no match)"
        if more:
            body += f"\n\nMore: offset {offset + limit}"
        parts.append(f"## {q}\n\n{body}" if len(queries) > 1 else body)
    reply = cut("\n\n".join(parts), REPLY_BYTES)
    st.bump(returned_bytes=nbytes(reply), calls=1)
    return reply, False


def tool_sources(a):
    rows = store().sources(a.get("source"), limit=max(1, min(200, int(a.get("limit") or 50))))
    if not rows:
        return "The index is empty.", False
    now = time.time()
    out = [f"{len(rows)} sources, newest first:"]
    for label, kind, b, n, created in rows:
        age = now - created
        when = f"{int(age // 60)} min ago" if age < 3600 else f"{age / 3600:.1f} h ago" if age < 86400 else f"{age / 86400:.1f} d ago"
        out.append(f"- {label} ({kind}): {human(b)}, {n} chunks, {when}")
    return "\n".join(out), False


def tool_stats(a):
    st = store()
    raw, ret, calls = st.stat("raw_bytes"), st.stat("returned_bytes"), st.stat("calls")
    n, b = st.db.execute("SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM sources").fetchone()
    saved = f"{100 * (1 - ret / raw):.1f}%" if raw else "n/a"
    try:
        size = os.path.getsize(DB_PATH)
    except OSError:
        size = 0
    keep = f"Sources older than {RETENTION_DAYS} days are dropped." if RETENTION_DAYS > 0 else "Sources are kept until purged."
    return (
        f"{calls:,} calls. Output produced: {human(raw)}; returned to the agent: {human(ret)} ({saved} kept out of context, "
        f"about {max(0, raw - ret) // 4:,} tokens at 4 B a token).\n"
        f"Index: {n:,} sources, {human(b)} of text, database {human(size)} at {DB_PATH}. {keep}",
        False,
    )


def tool_purge(a):
    st = store()
    if a.get("all"):
        n = st.purge()
    elif a.get("source") or a.get("older_than_days") is not None:
        older = a.get("older_than_days")
        n = st.purge(a.get("source"), float(older) * 86400 if older is not None else None)
    else:
        raise ToolError("give source, older_than_days, or all: true")
    return f"Deleted {n} sources.", False


S_SOURCE = {
    "description": "A source label, a prefix ending in * (e.g. \"exec:*\"), or a list of them.",
    "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
}
S_QUERIES = {
    "description": "What to look for, one or more queries. Words are matched stemmed and as parts of words (paths, names, ids).",
    "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
}

TOOLS = [
    {
        "name": "ctx_execute",
        "description": (
            "Run a script or shell command on this computer and return only a small part of its output. "
            f"Output up to {INLINE_BYTES:,} B comes back whole; larger output is indexed and you get its size, "
            "the parts that match `intent` (or its first and last lines) and the label to search it with ctx_search. "
            "Best: write code that prints only the answer (counts, the matching lines, a short JSON) instead of dumping data. "
            f"Timeout {DEFAULT_TIMEOUT} s by default, at most {MAX_TIMEOUT} s."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "language": {"type": "string", "enum": sorted(LANGS), "description": "Default bash."},
                "code": {"type": "string", "description": "The script or command."},
                "intent": {"type": "string", "description": "What you are looking for in the output, e.g. \"failing tests and their errors\". Picks the parts returned when the output is large."},
                "cwd": {"type": "string", "description": "Folder to run in. Default: home."},
                "timeout": {"type": "number", "description": f"Seconds, at most {MAX_TIMEOUT}."},
                "label": {"type": "string", "description": "Short name for the indexed output (indexed as exec:<label>; a later run with the same label replaces it)."},
                "max_inline": {"type": "integer", "description": f"Return output whole up to this many bytes (default {INLINE_BYTES}, at most {REPLY_BYTES})."},
            },
            "required": ["code"],
        },
    },
    {
        "name": "ctx_batch",
        "description": (
            "Run several shell commands, index all their output, and answer several queries over it in one call. "
            "Use it to gather context (logs, git history, test output, listings) when you know what you are looking for."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "commands": {
                    "type": "array",
                    "items": {"anyOf": [{"type": "string"}, {"type": "object", "properties": {"label": {"type": "string"}, "command": {"type": "string"}}, "required": ["command"]}]},
                    "description": "bash commands, or {label, command}.",
                },
                "queries": S_QUERIES,
                "cwd": {"type": "string"},
                "timeout": {"type": "number", "description": f"Seconds for the whole batch, at most {MAX_TIMEOUT}."},
                "limit": {"type": "integer", "description": "Matches per query (default 3)."},
            },
            "required": ["commands"],
        },
    },
    {
        "name": "ctx_index",
        "description": (
            "Index a file, a folder of text files, a web page or a text into the search index without reading it into context, "
            "and optionally search it right away with `queries`. Indexing a source again replaces it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "A file or folder on this computer."},
                "url": {"type": "string", "description": "An http(s) page; HTML is turned into text with its headings."},
                "content": {"type": "string", "description": "Text to index."},
                "source": {"type": "string", "description": "Label for it (default: the path, URL or first line). For a folder, the prefix of each file's label."},
                "queries": S_QUERIES,
                "limit": {"type": "integer", "description": "Matches per query (default 3)."},
            },
        },
    },
    {
        "name": "ctx_search",
        "description": (
            "Search everything indexed (run output, files, pages) and return the matching parts, best first. "
            "Give `source` and `chunk` instead of queries to read one chunk whole."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "queries": S_QUERIES,
                "source": S_SOURCE,
                "limit": {"type": "integer", "description": "Matches per query (default 5, at most 20)."},
                "offset": {"type": "integer", "description": "Skip this many matches (paging)."},
                "chunk": {"type": "integer", "description": "With source: read this chunk (1-based) whole."},
            },
        },
    },
    {
        "name": "ctx_sources",
        "description": "List indexed sources, newest first, with their size and chunk count.",
        "inputSchema": {"type": "object", "properties": {"source": S_SOURCE, "limit": {"type": "integer"}}},
    },
    {
        "name": "ctx_stats",
        "description": "How much output was kept out of context, and the size of the index.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ctx_purge",
        "description": "Delete indexed sources: by label or prefix, older than some days, or all.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": S_SOURCE,
                "older_than_days": {"type": "number"},
                "all": {"type": "boolean"},
            },
        },
    },
]

CALLS = {
    "ctx_execute": tool_execute,
    "ctx_batch": tool_batch,
    "ctx_index": tool_index,
    "ctx_search": tool_search,
    "ctx_sources": tool_sources,
    "ctx_stats": tool_stats,
    "ctx_purge": tool_purge,
}


def handle(msg):
    method = msg.get("method")
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "context-sandbox", "version": VERSION},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        p = msg.get("params") or {}
        fn = CALLS.get(p.get("name"))
        if not fn:
            return {"content": [{"type": "text", "text": f"unknown tool {p.get('name')!r}"}], "isError": True}
        args = p.get("arguments") or {}
        if not isinstance(args, dict):
            return {"content": [{"type": "text", "text": "arguments must be an object"}], "isError": True}
        try:
            text, is_error = fn(args)
            return {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}
        except ToolError as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except Exception as e:  # keep the server alive whatever happens
            log("error in", p.get("name"), repr(e))
            return {"content": [{"type": "text", "text": "%s: %s" % (type(e).__name__, e)}], "isError": True}
    raise LookupError(method)


# ---------------------------------------------------------------------------- hooks

ERROR_WORDS = "error errors failed failure fail panic panicked exception traceback fatal denied refused"


def hook_pre(ev):
    """Refuse a whole-file read of a large file, and say how to get at it instead."""
    tool, inp = ev.get("tool_name"), ev.get("tool_input") or {}
    if READ_BYTES <= 0 or tool not in ("read_file", "Read"):
        return None
    path = inp.get("path") or inp.get("file_path")
    if not isinstance(path, str) or inp.get("offset") or inp.get("limit"):
        return None
    full = os.path.abspath(os.path.expanduser(path))
    try:
        size = os.path.getsize(full)
    except OSError:
        return None
    if size <= READ_BYTES:
        return None
    try:
        with open(full, "rb") as f:
            lines = sum(chunk.count(b"\n") for chunk in iter(lambda: f.read(1 << 20), b""))
    except OSError:
        lines = 0
    why = (
        f"{path} is {human(size)}"
        + (f" ({lines:,} lines)" if lines else "")
        + f", too much to read whole into context. Read the part you need with offset and limit "
        f"(e.g. offset 1, limit 200), or index it and search it: "
        f'mcp call context-sandbox:ctx ctx_index {{"path": {json.dumps(full)}, "queries": ["what you look for"]}}. '
        f"To answer a question about it, run a script with ctx_execute that prints only the answer."
    )
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}}


def hook_post(ev):
    """Index a large bash or grep output and show the model a summary instead."""
    tool, inp = ev.get("tool_name"), ev.get("tool_input") or {}
    if HOOK_BYTES <= 0 or tool not in ("bash", "grep", "Bash", "Grep"):
        return None
    resp = ev.get("tool_response") or {}
    out = resp.get("output") if isinstance(resp, dict) else resp
    if not isinstance(out, str) or nbytes(out) <= HOOK_BYTES:
        return None
    what = inp.get("command") if tool in ("bash", "Bash") else inp.get("pattern")
    what = str(what or tool)
    st = store()
    label = label_for(tool.lower(), what.strip().split("\n")[0])
    n = st.put(label, "hook", out)
    lines = out.count("\n") + 1
    parts = [
        f"[context-sandbox] The output was {human(nbytes(out))} ({lines:,} lines). It is indexed as {label!r} ({n} chunks); "
        "what follows is a summary."
    ]
    words = ERROR_WORDS if resp.get("is_error") else ""
    hits = []
    if words:
        rows, w, _ = st.search(words, source=label, limit=3)
        hits = render_hits(rows, w, 2500)
    if hits:
        parts.append("Lines about errors:\n\n" + "\n\n".join(hits))
    parts.append("Start and end of the output:\n\n" + preview(out, 2000))
    parts.append(
        f'Search the rest: mcp call context-sandbox:ctx ctx_search {{"queries": ["…"], "source": {json.dumps(label)}}}. '
        "Next time, run such commands with ctx_execute and an intent, or print only what you need."
    )
    reply = "\n\n".join(parts)
    st.bump(raw_bytes=nbytes(out), returned_bytes=nbytes(reply), calls=1)
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": reply}}


def hook_main():
    """A command hook never fails the call: any error lets it run unchanged."""
    try:
        ev = json.load(sys.stdin)
        event = ev.get("hook_event_name")
        reply = hook_pre(ev) if event == "PreToolUse" else hook_post(ev) if event == "PostToolUse" else None
        if reply:
            sys.stdout.write(json.dumps(reply))
    except Exception as e:
        log("hook:", repr(e))
    sys.exit(0)


def main():
    if "--hook" in sys.argv[1:]:
        return hook_main()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if "id" not in msg or msg.get("method") is None:
            continue  # a notification or a stray response
        try:
            reply = {"jsonrpc": "2.0", "id": msg["id"], "result": handle(msg)}
        except LookupError:
            reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "method not found"}}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
