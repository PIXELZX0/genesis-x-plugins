#!/usr/bin/env python3
"""Matrix channel bridge for Genesis X.

An MCP server over stdio (one JSON-RPC message per line) with the tools Genesis X calls
for a plugin channel: identify, poll, send and send_file. Only the Python standard
library is used. Settings come from the environment:

  MATRIX_HOMESERVER    the homeserver, e.g. https://matrix.org (or just matrix.org)
  MATRIX_ACCESS_TOKEN  the bot account's access token

The bot joins rooms it is invited to. In a direct chat (two members) it answers every
message; in a larger room only when mentioned, when someone replies to it, or in a
thread where it was mentioned. Encrypted rooms cannot be read: the bot says so once.
"""
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

VERSION = "1.0.0"
# Longest message sent in one event (Matrix events are limited to 64 KiB).
MAX_MESSAGE = 12000
UA = "GenesisX-Matrix/" + VERSION


class BridgeError(Exception):
    pass


def log(*a):
    print("[matrix]", *a, file=sys.stderr, flush=True)


TOKEN = os.environ.get("MATRIX_ACCESS_TOKEN", "").strip()
_base = None


def raw_request(method, url, data=None, headers=None, timeout=60):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return json.loads(body) if body else {}


def base():
    """The client API's base URL, found through .well-known when it is published."""
    global _base
    if _base:
        return _base
    hs = os.environ.get("MATRIX_HOMESERVER", "").strip().rstrip("/")
    if not hs:
        raise BridgeError("MATRIX_HOMESERVER is not set")
    if not re.match(r"^https?://", hs):
        hs = "https://" + hs
    found = hs
    try:
        wk = raw_request("GET", hs + "/.well-known/matrix/client", headers={"User-Agent": UA}, timeout=10)
        url = (wk.get("m.homeserver") or {}).get("base_url")
        if isinstance(url, str) and url.startswith("http"):
            found = url.rstrip("/")
    except Exception:
        pass
    _base = found
    return _base


def api(method, path, body=None, query=None, timeout=60, raw=None, content_type=None, media=False):
    if not TOKEN:
        raise BridgeError("MATRIX_ACCESS_TOKEN is not set")
    prefix = "/_matrix/media/v3" if media else "/_matrix/client/v3"
    url = base() + prefix + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {"Authorization": "Bearer " + TOKEN, "User-Agent": UA}
    data = None
    if raw is not None:
        data = raw
        headers["Content-Type"] = content_type or "application/octet-stream"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    for attempt in range(3):
        try:
            return raw_request(method, url, data, headers, timeout)
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read() or b"{}")
            except Exception:
                err = {}
            if e.code == 429 and attempt < 2:
                wait = err.get("retry_after_ms") or 1000
                time.sleep(min(wait, 10000) / 1000)
                continue
            why = err.get("error") or "HTTP %d" % e.code
            code = err.get("errcode")
            raise BridgeError("Matrix %s %s: %s%s" % (method, path.split("?")[0], why, " (%s)" % code if code else ""))
        except urllib.error.URLError as e:
            raise BridgeError("cannot reach %s: %s" % (base(), e.reason))
    raise BridgeError("Matrix kept rate-limiting the bot")


def q(s):
    return urllib.parse.quote(s, safe="")


# --- who the bot is ------------------------------------------------------------------

_me = {}


def me():
    if not _me:
        who = api("GET", "/account/whoami")
        uid = who.get("user_id")
        if not uid:
            raise BridgeError("the homeserver did not say who the token belongs to")
        _me["user_id"] = uid
        _me["localpart"] = uid[1:].split(":", 1)[0]
        try:
            _me["display"] = api("GET", "/profile/%s/displayname" % q(uid)).get("displayname") or ""
        except BridgeError:
            _me["display"] = ""
    return _me


def identify(_args):
    m = me()
    return {
        "name": m["user_id"],
        "info": {"user_id": m["user_id"], "display_name": m["display"], "homeserver": base()},
    }


# --- receiving -----------------------------------------------------------------------

FILTER = json.dumps(
    {
        "presence": {"not_types": ["*"]},
        "account_data": {"not_types": ["*"]},
        "room": {
            "timeline": {"limit": 50, "types": ["m.room.message", "m.room.encrypted", "m.room.member"]},
            "state": {"types": ["m.room.member", "m.room.encryption"], "lazy_load_members": True},
            "ephemeral": {"not_types": ["*"]},
            "account_data": {"not_types": ["*"]},
        },
    },
    separators=(",", ":"),
)

members = {}  # room -> joined member count
names = {}  # (room, user) -> display name
told_encrypted = set()
threads = set()  # (room, thread root) where the bot was addressed
reply_senders = {}  # (room, event) -> sender


def member_count(room):
    if room not in members:
        try:
            members[room] = len(api("GET", "/rooms/%s/joined_members" % q(room)).get("joined", {}))
        except BridgeError:
            members[room] = 2
    return members[room]


def sender_of(room, event_id):
    key = (room, event_id)
    if key not in reply_senders:
        try:
            reply_senders[key] = api("GET", "/rooms/%s/event/%s" % (q(room), q(event_id))).get("sender")
        except BridgeError:
            reply_senders[key] = None
    return reply_senders[key]


def strip_reply_fallback(body):
    """Drop the quoted message ("> <@user> …" lines) that replies start with."""
    lines = body.split("\n")
    i = 0
    while i < len(lines) and lines[i].startswith(">"):
        i += 1
    if i and i < len(lines) and lines[i].strip() == "":
        i += 1
    return "\n".join(lines[i:]) if i else body


def mention_patterns():
    m = me()
    pats = [m["user_id"], "@" + m["localpart"], m["localpart"]]
    if m["display"]:
        pats.insert(1, m["display"])
    return [p for p in pats if p]


def addressed(room, ev, content, body):
    """Whether a message in a group room is meant for the bot, and its text without the mention."""
    m = me()
    rel = content.get("m.relates_to") or {}
    thread = rel.get("event_id") if rel.get("rel_type") == "m.thread" else None
    hit = m["user_id"] in ((content.get("m.mentions") or {}).get("user_ids") or [])
    text = body
    for p in mention_patterns():
        idx = text.lower().find(p.lower())
        if idx >= 0:
            # A name only counts at the start or as a whole word.
            before = text[idx - 1] if idx > 0 else " "
            after = text[idx + len(p)] if idx + len(p) < len(text) else " "
            if not (before.isalnum() or after.isalnum()):
                hit = True
                text = (text[:idx] + text[idx + len(p):]).strip()
                text = text.lstrip(":,").strip()
                break
    reply_to = (rel.get("m.in_reply_to") or {}).get("event_id")
    if not hit and reply_to and not rel.get("is_falling_back") and sender_of(room, reply_to) == m["user_id"]:
        hit = True
    if not hit and thread and (room, thread) in threads:
        hit = True
    if hit and thread:
        threads.add((room, thread))
    if hit and not thread and rel.get("rel_type") != "m.thread":
        # A mention outside a thread may start one: replies to this event's thread count too.
        threads.add((room, ev.get("event_id")))
    return hit, text


def notice(room, text):
    try:
        api("PUT", "/rooms/%s/send/m.room.message/%s" % (q(room), uuid.uuid4().hex), {"msgtype": "m.notice", "body": text})
    except BridgeError as e:
        log("notice failed:", e)


def poll(args):
    m = me()
    cursor = args.get("cursor")
    wait = max(0, min(int(args.get("timeout") or 25), 60))
    groups = args.get("groups", True)
    query = {"filter": FILTER, "timeout": 0 if not cursor else wait * 1000}
    if cursor:
        query["since"] = cursor
    sync = api("GET", "/sync", query=query, timeout=wait + 30)
    rooms = sync.get("rooms") or {}
    for room in (rooms.get("invite") or {}):
        try:
            api("POST", "/join/%s" % q(room), {})
            log("joined", room)
        except BridgeError as e:
            log("could not join", room, e)
    out = []
    for room, data in (rooms.get("join") or {}).items():
        count = (data.get("summary") or {}).get("m.joined_member_count")
        if isinstance(count, int):
            members[room] = count
        state = (data.get("state") or {}).get("events") or []
        timeline = (data.get("timeline") or {}).get("events") or []
        for ev in state + timeline:
            if ev.get("type") == "m.room.member":
                c = ev.get("content") or {}
                if c.get("displayname"):
                    names[(room, ev.get("state_key"))] = c["displayname"]
        if any(ev.get("type") == "m.room.member" for ev in timeline) and not isinstance(count, int):
            # Someone joined or left: count the room again when it matters.
            members.pop(room, None)
        if not cursor:
            # The first sync only finds where "now" is: old messages are not answered.
            continue
        for ev in timeline:
            sender = ev.get("sender")
            if sender == m["user_id"]:
                continue
            if ev.get("type") == "m.room.encrypted":
                if room not in told_encrypted:
                    told_encrypted.add(room)
                    notice(room, "I cannot read end-to-end encrypted messages. Please talk to me in a room without encryption.")
                continue
            if ev.get("type") != "m.room.message":
                continue
            c = ev.get("content") or {}
            if c.get("msgtype") not in ("m.text", "m.emote"):
                continue
            rel = c.get("m.relates_to") or {}
            if rel.get("rel_type") == "m.replace":
                continue  # an edit
            body = c.get("body") or ""
            if (rel.get("m.in_reply_to") or {}).get("event_id"):
                body = strip_reply_fallback(body)
            group = member_count(room) > 2
            if group:
                if not groups:
                    continue
                ok, body = addressed(room, ev, c, body)
                if not ok:
                    continue
            body = body.strip()
            if not body:
                continue
            thread = rel.get("event_id") if rel.get("rel_type") == "m.thread" else None
            target = {"room_id": room}
            key = room
            if thread:
                target["thread"] = thread
                key = room + "|" + thread
            out.append(
                {
                    "key": key,
                    "target": target,
                    "user_id": sender,
                    "display": names.get((room, sender)) or sender,
                    "text": ("* " + body) if c.get("msgtype") == "m.emote" else body,
                    "group": group,
                }
            )
            try:
                api("PUT", "/rooms/%s/typing/%s" % (q(room), q(m["user_id"])), {"typing": True, "timeout": 30000})
            except BridgeError:
                pass
    return {"cursor": sync.get("next_batch") or cursor, "messages": out}


# --- sending -------------------------------------------------------------------------


def chunks(text, size=MAX_MESSAGE):
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        if len(cur) + len(line) > size and cur:
            out.append(cur)
            cur = ""
        while len(line) > size:
            out.append(line[:size])
            line = line[size:]
        cur += line
    if cur:
        out.append(cur)
    return out


def relation(target):
    thread = target.get("thread")
    if not thread:
        return {}
    return {"m.relates_to": {"rel_type": "m.thread", "event_id": thread, "is_falling_back": True, "m.in_reply_to": {"event_id": thread}}}


def room_of(target):
    room = (target or {}).get("room_id")
    if not room:
        raise BridgeError("the target has no room_id")
    return room


def send(args):
    target = args.get("target") or {}
    room = room_of(target)
    for piece in chunks(args.get("text") or ""):
        content = {"msgtype": "m.text", "body": piece}
        content.update(relation(target))
        api("PUT", "/rooms/%s/send/m.room.message/%s" % (q(room), uuid.uuid4().hex), content)
    try:
        api("PUT", "/rooms/%s/typing/%s" % (q(room), q(me()["user_id"])), {"typing": False})
    except BridgeError:
        pass
    return {"ok": True}


def send_file(args):
    target = args.get("target") or {}
    room = room_of(target)
    name = args.get("name") or "file"
    mime = args.get("media_type") or "application/octet-stream"
    data = base64.b64decode(args.get("data") or "")
    up = api("POST", "/upload", query={"filename": name}, raw=data, content_type=mime, media=True, timeout=300)
    uri = up.get("content_uri")
    if not uri:
        raise BridgeError("the homeserver did not store the file")
    kind = mime.split("/", 1)[0]
    msgtype = {"image": "m.image", "video": "m.video", "audio": "m.audio"}.get(kind, "m.file")
    content = {"msgtype": msgtype, "body": name, "filename": name, "url": uri, "info": {"mimetype": mime, "size": len(data)}}
    content.update(relation(target))
    api("PUT", "/rooms/%s/send/m.room.message/%s" % (q(room), uuid.uuid4().hex), content)
    return {"ok": True}


# --- MCP over stdio ------------------------------------------------------------------

OBJ = {"type": "object"}
TOOLS = [
    {"name": "identify", "description": "Who the bot is on Matrix.", "inputSchema": {"type": "object", "properties": {}}},
    {
        "name": "poll",
        "description": "Wait up to `timeout` seconds for new messages addressed to the bot.",
        "inputSchema": {
            "type": "object",
            "properties": {"cursor": {"type": ["string", "null"]}, "timeout": {"type": "integer"}, "groups": {"type": "boolean"}},
        },
    },
    {
        "name": "send",
        "description": "Post a text message.",
        "inputSchema": {"type": "object", "properties": {"target": OBJ, "text": {"type": "string"}}, "required": ["target", "text"]},
    },
    {
        "name": "send_file",
        "description": "Upload a file (base64 `data`) and post it.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": OBJ, "name": {"type": "string"}, "media_type": {"type": "string"}, "data": {"type": "string"}},
            "required": ["target", "name", "data"],
        },
    },
]
CALLS = {"identify": identify, "poll": poll, "send": send, "send_file": send_file}


def handle(msg):
    method = msg.get("method")
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        return {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": "genesis-x-matrix", "version": VERSION}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        p = msg.get("params") or {}
        fn = CALLS.get(p.get("name"))
        if not fn:
            return {"content": [{"type": "text", "text": "unknown tool %r" % p.get("name")}], "isError": True}
        try:
            out = fn(p.get("arguments") or {})
            return {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out}
        except BridgeError as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except Exception as e:  # keep the bridge alive whatever happens
            log("error in", p.get("name"), repr(e))
            return {"content": [{"type": "text", "text": "%s: %s" % (type(e).__name__, e)}], "isError": True}
    raise LookupError(method)


def main():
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
