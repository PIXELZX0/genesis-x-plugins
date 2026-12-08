---
name: plugin-authoring
description: Create or change a Genesis X plugin or plugin repository - write skills (SKILL.md and their scripts), declare MCP servers, and list plugins in a marketplace file. Use when the user wants to package instructions, scripts or MCP servers as a plugin, publish a plugin repository, or fix one that does not load.
---

# Writing Genesis X plugins

A plugin gives agents **skills** (instructions, optionally with scripts and other files) and **MCP servers**. Plugins live in GitHub repositories; an organization adds a repository under **Plugins** and installs its plugins on agents. The format is the same as Claude Code's plugin marketplaces, so a repository can serve both.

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

Optional fields: `homepage`, `skills` / `commands` (extra folders), `mcpServers` (an object, or the path of a JSON file).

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

## Checking a plugin

1. Push the repository to GitHub (public).
2. In Genesis X, **Plugins › Add repository**, enter `owner/repo`. Errors in the marketplace file or a plugin show up there.
3. Install the plugin on a test agent and ask it to use the skill.
4. After pushing changes, press **Sync** on the repository, then **Update** on the agents.
