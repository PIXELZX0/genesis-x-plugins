# Genesis X plugins

The official plugin repository for [Genesis X](https://github.com/PIXELZX0/genesis-x). Every Genesis X organization has it under **Plugins**; install a plugin on an agent from there.

| Plugin | What it adds |
|---|---|
| [`web-research`](plugins/web-research) | Skill: research a question with the VM's browser and answer with cited sources |
| [`data-analysis`](plugins/data-analysis) | Skill and script: profile and analyse CSV, JSON and Excel data with Python |
| [`github`](plugins/github) | GitHub's MCP server (needs `GITHUB_TOKEN`) and a branch, commit and pull request workflow |
| [`context7`](plugins/context7) | Context7 MCP server and a skill for current library documentation (`CONTEXT7_API_KEY` optional) |
| [`matrix`](plugins/matrix) | Channel: people talk to the agent from Matrix rooms and direct chats (add it under the agent's **Channels** after installing) |
| [`context-sandbox`](plugins/context-sandbox) | MCP server and skill: run commands and index files or pages on the VM, keeping their large output out of the agent's context |
| [`model-gateway`](plugins/model-gateway) | API: use the organization's models and model rules from other apps, through an OpenAI-compatible API (chat, responses, embeddings) |
| [`plugin-authoring`](plugins/plugin-authoring) | Skill: write your own plugins and plugin repositories |

## Plugin format

A plugin is a folder with skills (`skills/<name>/SKILL.md` plus any files they use), MCP servers (`.mcp.json`), channels, model providers, an HTTP API, and themes and pages for the web panel (`channels`, `providers`, `api` and `panel` in the manifest) and an optional manifest (`.genesis-x/plugin.json`). A repository lists its plugins in `.genesis-x/marketplace.json`. The format matches Claude Code plugin marketplaces (`.claude-plugin/…` works too), so community marketplaces can be added to Genesis X as they are.

See [plugin-authoring/SKILL.md](plugins/plugin-authoring/skills/plugin-authoring/SKILL.md) for the full format.

## Community repositories

Any public GitHub repository in this format can be added in Genesis X under **Plugins › Add repository** (organization owners and admins). Plugins run with the agent's tools and VMs, so add only repositories you trust.

## Contributing

Open a pull request that adds a folder under `plugins/` and an entry in `.genesis-x/marketplace.json`. Keep skills focused, scripts dependency-free where possible, and secrets in `${VAR}` placeholders.

What you contribute is under this repository's MIT license, and you confirm that you may submit it under that license.

## License

[MIT](LICENSE), Copyright (c) 2026 PIXELZX Inc. Genesis X itself is under the AGPL, with a [permission for plugins](https://github.com/PIXELZX0/genesis-x/blob/main/NOTICE.md): a plugin in a repository of your own may have any license.
