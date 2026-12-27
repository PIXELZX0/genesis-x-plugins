---
name: plugin-authoring
description: Create or change a Genesis X plugin or plugin repository - write skills (SKILL.md and their scripts), declare MCP servers, and list plugins in a marketplace file. Use when the user wants to package instructions, scripts or MCP servers as a plugin, publish a plugin repository, or fix one that does not load.
---

# Writing Genesis X plugins

A plugin gives agents **skills** (instructions, optionally with scripts and other files), **MCP servers** and **channels** (chat services people talk to the agent from). It can also offer **model providers** and add an **HTTP API**, **themes**, **pages** and **changes of pages** to Genesis X. Plugins live in GitHub repositories; an organization adds a repository under **Plugins** and installs its plugins on agents. The format is the same as Claude Code's plugin marketplaces, so a repository can serve both.

## Repository layout

```
my-plugins/
├── .genesis-x/marketplace.json      # or .claude-plugin/marketplace.json
└── plugins/
    └── my-plugin/
        ├── .genesis-x/plugin.json   # optional manifest (or .claude-plugin/plugin.json)
        ├── skills/
        │   └── my-skill/
        │       ├── SKILL.md
        │       └── scripts/run.py
        ├── commands/review.md       # optional: read as a skill named "review"
        ├── hooks/hooks.json         # optional command hooks on tool calls
        └── .mcp.json                # optional MCP servers
```

A repository with no marketplace file but a `plugin.json`, `skills/` folder or `.mcp.json` at its root is installed as a single plugin.

### marketplace.json

```json
{
  "name": "my-plugins",
  "description": "What this collection is for.",
  "owner": { "name": "you" },
  "plugins": [
    { "name": "my-plugin", "source": "./plugins/my-plugin", "description": "One line.", "category": "data" },
    { "name": "elsewhere", "source": { "source": "github", "repo": "owner/repo", "ref": "v1.0.0" } }
  ]
}
```

Plugin names use letters, digits, `-`, `_` and `.`. A `source` is a folder of this repository, or another GitHub repository (`github` with `repo`, or `url`/`git-subdir` with a github.com `url`, an optional `path` and `ref`/`sha`), which is fetched when the plugin is installed.

### plugin.json

```json
{ "name": "my-plugin", "version": "1.2.0", "description": "One line.", "author": { "name": "you" } }
```

Optional fields: `homepage`, `skills` / `commands` (extra folders), `mcpServers` (an object, or the path of a JSON file), `channels` (an object, or the path of a JSON file; see below), `hooks` (an object, or paths of JSON files; see below), `providers` and `api` (an object each, or the path of a JSON file; see below).

## Skills

`skills/<name>/SKILL.md` starts with front matter:

```markdown
---
name: my-skill
description: What it does and when to use it - the agent sees only this line until it loads the skill, so name the situations and the words a user would say.
---

# Instructions the agent follows after loading the skill
```

- The agent sees every skill's `plugin:name` and description in its system prompt, and loads a skill with the `skill` tool.
- When a skill is loaded, the plugin's files are unpacked on the agent's VM. In SKILL.md, `${CLAUDE_SKILL_DIR}` is the skill's folder there and `${CLAUDE_PLUGIN_ROOT}` (or `${GX_PLUGIN_ROOT}`) the plugin's folder; run bundled scripts through them, e.g. `python3 ${CLAUDE_SKILL_DIR}/scripts/run.py`.
- `$ARGUMENTS` is replaced with the text the agent passes as `arguments`.
- Keep SKILL.md focused: the steps, the commands, and how to check the result. Put long references in separate files the skill tells the agent to read.
- Executable bits are kept, so scripts can be run directly.
- VMs run Debian with bash, Python 3, Node.js and npm, git and curl. Install anything else in the script (for example in a venv) rather than assuming it.

## MCP servers

`.mcp.json`:

```json
{
  "mcpServers": {
    "api": { "type": "http", "url": "https://mcp.example.com/mcp", "headers": { "Authorization": "Bearer ${EXAMPLE_TOKEN}" } },
    "local": { "command": "node", "args": ["${CLAUDE_PLUGIN_ROOT}/server/index.js"], "env": { "LEVEL": "${LEVEL:-info}" } }
  }
}
```

- HTTP servers (Streamable HTTP) are called from the control plane; stdio servers run on the agent's default VM, with the plugin unpacked there first.
- `${NAME}` placeholders become settings people fill in when they install the plugin (stored encrypted). `${NAME:-default}` makes a setting optional. Empty headers are not sent.
- Agents reach the servers as `<plugin>:<server>` through the `mcp` tool.

## Hooks

Command hooks run before and after the agent's tool calls (Genesis X 0.9.4 or later), in Claude Code's format. `hooks/hooks.json`:

```json
{
  "hooks": {
    "PreToolUse": [{ "matcher": "read_file", "hooks": [{ "type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/hook.py\"", "timeout": 10 }] }],
    "PostToolUse": [{ "matcher": "bash|grep", "hooks": [{ "type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/hook.py\"" }] }]
  }
}
```

- Events: `PreToolUse` and `PostToolUse`; others, and hook types other than `command`, are ignored.
- `matcher`: a regular expression the whole tool name must match; none or `*` matches all. Genesis X names (`bash`, `read_file`, `write_file`, `edit_file`, `grep`, `glob`, `mcp`, …) and Claude Code's (`Bash`, `Read`, `Write`, `Edit`, `Grep`, `Glob`) both work; `mcp` calls also match `mcp__<server>__<tool>`. Inputs are Genesis X's (`bash`: `command`; `read_file`: `path`, `offset`, `limit`).
- The command runs with bash on the call's computer (else the default one) in the home folder, plugin unpacked; `CLAUDE_PLUGIN_ROOT`/`GX_PLUGIN_ROOT` point at it and the plugin's settings are environment variables. `timeout`: seconds, default 30, at most 120.
- stdin is the event as JSON: `hook_event_name`, `session_id`, `tool_name`, `tool_input`, `tool_use_id`, and for `PostToolUse` `tool_response` (`output`, `is_error`).
- Answer on stdout with a JSON object, or exit 0 with nothing to carry on:
  - `PreToolUse`: `{"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "why"}}` refuses the call; `"updatedInput": {...}` replaces the input (the tool policy checks it again).
  - `PostToolUse`: `{"hookSpecificOutput": {"updatedToolOutput": "what the agent sees instead"}}`.
  - Both: `"additionalContext": "a note added to the result"`.
  - Exit 2 refuses the call (`PreToolUse`) or adds stderr to the result (`PostToolUse`). Other failures are skipped, so a broken hook never stops the agent; keep hooks quick, they run on every matching call.
- See the official `context-sandbox` plugin for a complete example.

## Channels

A channel lets people talk to the agent from a chat service, next to the built-in Telegram and Slack. After the plugin is installed, the channel appears under the agent's **Channels › Add channel**; each conversation there becomes a session, and the agent's reply is posted back. Declare it in `plugin.json`:

```json
{
  "name": "my-chat",
  "channels": {
    "mychat": {
      "title": "MyChat",
      "description": "Shown when someone adds the channel.",
      "command": "python3",
      "args": ["${GX_PLUGIN_ROOT}/bridge.py"],
      "env": { "MYCHAT_URL": "${MYCHAT_URL}", "MYCHAT_TOKEN": "${MYCHAT_TOKEN}" },
      "fields": {
        "MYCHAT_URL": { "label": "Server", "placeholder": "https://chat.example.com", "secret": false },
        "MYCHAT_TOKEN": { "label": "Bot token", "secret": true, "help": "Where to find it." }
      },
      "allowed_hint": "MyChat user ids, comma-separated.",
      "allowed_placeholder": "@ann, @bob",
      "open": false
    }
  }
}
```

- The channel names a **bridge**: an MCP server configuration, stdio (`command`/`args`/`env`, run on the agent's default VM with the plugin unpacked there) or http (`url`/`headers`, called from the control plane).
- Its `${NAME}` placeholders are the channel's settings, asked for when the channel is added (not at install) and stored encrypted. `fields` gives them labels, help, placeholders and whether they are `secret` (masked; names with TOKEN, SECRET, PASSWORD or KEY are secret unless set otherwise). Settings that are not secret are asked for first; to set the order yourself, make `fields` an array of objects with `name`.
- `open: true` lets anyone talk when the allowed list is empty (for closed workspaces); otherwise nobody may until listed.
- The bridge offers these tools, each returning a JSON object (as `structuredContent` or as JSON text; errors with `isError`):
  - `identify {}` → `{"name": "how people see the bot", "info": {...}}`. Called when the channel is added or its settings change: fail here when the settings do not work.
  - `poll {"cursor", "timeout", "groups"}` → `{"cursor", "messages": [...]}`. Wait up to `timeout` seconds for messages. With a null cursor, start from now (do not return old history). Each message has `key` (the conversation: one session per key), `target` (any JSON: where replies go), `user_id`, optional `username` and `display`, `text`, and `group` (true in rooms where several people talk). In groups, return only messages addressed to the bot (mentions, replies to it), and none when `groups` is false.
  - `send {"target", "text"}` posts a reply; split long text as the service needs.
  - `send_file {"target", "name", "media_type", "data"}` (optional) posts a file given as base64.
- Polling and sending use two separate bridge processes, so keep state that both need (such as the cursor) out of the process: Genesis X stores the cursor.
- `/new`, `/stop` and `/help` are handled by Genesis X; the bridge just passes them on as text.
- See the official `matrix` plugin for a complete bridge in plain Python.

## Model providers

After Genesis X 1.1.1, a plugin installed for the whole organization can offer model APIs under **Providers › Add provider › From plugins**. They are data alone; no code runs.

```json
{
  "name": "acme-models",
  "providers": {
    "cloud": {
      "title": "Acme Cloud",
      "api": "chat",
      "base_url": "https://api.acme.ai/v1",
      "headers": { "api-key": "${API_KEY}" },
      "models": ["acme-small", { "id": "acme-large", "context_window": 262144, "max_output": 32768 }]
    }
  }
}
```

- `api`: `chat` (OpenAI Chat Completions, the default), `responses`, `anthropic` or `gemini`.
- `headers` may use only `${API_KEY}`, the key people enter when they add the provider. Without it the key goes where the format has it.
- Also: `description`, `key` (`label`, `placeholder`, `help`, `required`), `models_path` (`false` when there is no model list), and for `chat` `reasoning`, `effort` and `body`. `docs/plugins.md` of Genesis X describes them.

## HTTP API

After Genesis X 1.1.1, a plugin installed for the whole organization can add routes to Genesis X, at `/api/orgs/<organization>/plugin-api/<plugin>/…`:

```json
{
  "name": "acme-crm",
  "api": {
    "title": "Acme CRM",
    "description": "Contacts, for your own apps.",
    "command": "python3",
    "args": ["${GX_PLUGIN_ROOT}/api.py"],
    "env": { "CRM_TOKEN": "${CRM_TOKEN}" },
    "routes": [
      { "method": "GET", "path": "/contacts/{id}", "description": "One contact" },
      { "method": "POST", "path": "/contacts", "access": "admin" },
      { "method": "POST", "path": "/webhook", "access": "public" }
    ]
  }
}
```

- The server is an MCP server, stdio (runs on the computer an admin picks for the plugin) or http (`url`, `headers`), with one tool, `request`. Its `${NAME}` placeholders are settings asked for at install.
- `request` gets `method`, `path`, `route` (`"GET /contacts/{id}"`), `params`, `query`, `query_string`, `headers`, `body` (text, or null with `body_base64` for bytes), `caller` (`user_id`, `name`, `role`, `via`; null on an open public route) and `base_url`.
- It returns `{"status": 200, "headers": {...}, "body": ...}`: an object or list is sent as JSON, a string as text; `body_base64` for bytes. An error with `isError` becomes a 502.
- Routes are tried in order. `{name}` takes a segment, a last `{*rest}` the rest of the path. `method` may be `ANY`.
- `access`: `member` (the default), `admin`, or `public`. A public route needs a sign-in until an admin opens it, so check the sender yourself, for example with a signature over `body`.
- A process answers one request at a time; `workers` (1–8) runs several, which share no memory. Keep state in files or a service.
- Requests are at most 5 MB and 120 seconds. Cookies, `gx_live_` keys and unusual response headers are not passed on, and pages run in a sandbox.
- A route with `"use": "openai.models"` (GET) or `"use": "openai.chat_completions"` (POST) is answered by Genesis X with the organization's models. After 1.2.1 there are also `openai.model` (GET, with the model in the path: `/v1/models/{*model}`), `openai.responses` and `openai.embeddings` (POST). An API of only such routes needs no server; see the official `model-gateway` plugin.

## The panel: themes, pages and changes

After Genesis X 1.2.0, a plugin installed for the whole organization can add to the web panel:

```json
{
  "name": "acme-crm",
  "panel": {
    "themes": {
      "brand": { "title": "Acme", "css": "themes/brand.css", "html": "themes/layout.html", "pages": { "/agents": { "css": "themes/agents.css" } } }
    },
    "pages": {
      "deals": { "title": "Deals", "icon": "briefcase", "html": "pages/deals.html" },
      "open": { "title": "Open deals", "html": "pages/open.html", "menu": false, "block": true }
    },
    "changes": { "pages": { "/skills": { "html": "changes/skills.html" } } }
  }
}
```

- `css` and `html` are files of the plugin, for all pages or for the ones in `pages`, named by path: `/agents`, `/agents/:id`, `/chat/*`, `/` (the dashboard).
- A theme is on for whoever picks it; `changes` are on for everyone while the plugin is.
- **CSS**: set the variables on `:root` (`color-scheme`, `--color-bg`, `-surface`, `-raised`, `-sunken`, `-canvas`, `-line`, `-line-strong`, `-field`, `-ink`, `-on-ink`, `-fg`, `-fg-2`, `-fg-3`, `-ok`, `-idle`, `-err`, `-warn`, `-run`, and `--radius-ui`, `--radius-card`). Select elements by `[data-gx='sidebar' | 'tabbar' | 'page' | 'page-header' | 'panel' | 'dashboard' | 'button' | 'input' | 'dialog']` and `main[data-page='/agents']`, not by class. Keep text at 4.5:1 on every surface. `url(…)` loads files of the plugin (relative to the CSS file) and `data:` URLs; `@import` and other addresses make the plugin fail to load.
- **HTML** is a template, not a document: `<gx-page></gx-page>` is where the page goes, and HTML without it takes the page's place. The HTML for all pages needs it, and takes `<gx-sidebar></gx-sidebar>` and `<gx-tabbar></gx-tabbar>`. Also `<gx-block name="nodes">` (a dashboard block), `<gx-text of="user.name">` (`org.name`, `date`) and `<gx-frame page="open" height="200">` (one of the plugin's `pages`). Scripts, event handlers, forms and frames are left out: put what needs scripts in a page and show it with `<gx-frame>`.
- **Pages** are at `/p/<plugin>/<name>`: ordinary HTML with scripts, in a sandboxed frame without cookies. Fields: `title`, `description`, `icon` (a widget icon name), `html`, `access` (`member` or `admin`), `menu` (default true), `block` (people can add it to their dashboard), `height` (on the dashboard; else as high as the content).
- Load `<script src="/plugin-page.js"></script>` in a page. It sets the theme's variables and gives `gx`: `await gx.ready` (`{user, org, lang, path, scheme, vars}`), `await gx.api('/contacts', { method, body })` (the plugin's own `api` routes, as the person who is signed in; answers `{ok, status, data, text}`), `gx.navigate('/agents')`, `gx.onContext(f)`. Anyone can read the page's files, so keep data behind `api`.

## Checking a plugin

1. Push the repository to GitHub (public).
2. In Genesis X, **Plugins › Add repository**, enter `owner/repo`. Errors in the marketplace file or a plugin show up there.
3. Install the plugin on a test agent and ask it to use the skill.
4. After pushing changes, press **Sync** on the repository, then **Update** on the agents.
