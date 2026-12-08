---
name: library-docs
description: Look up current documentation and examples for a library, framework or API before writing code with it. Use when writing or fixing code that uses a third-party package, when an API may have changed since your training, or when the user names a version.
---

# Library documentation with Context7

The `context7:context7` MCP server serves up-to-date documentation for public libraries. Use it through the `mcp` tool:

1. Resolve the library: `mcp call context7:context7 resolve-library-id {"libraryName": "next.js"}`. Pick the result whose name and description match; prefer the one with the most snippets and a matching version.
2. Fetch the documentation for what you need: `mcp call context7:context7 get-library-docs {"context7CompatibleLibraryID": "/vercel/next.js", "topic": "middleware", "tokens": 5000}`.
3. Write code against what the documentation says, not what you remember. Mention the version you followed.

Tool names can change: run `mcp list context7:context7` if a call fails. Without an API key the server allows a limited number of requests; an organization can set `CONTEXT7_API_KEY` on the plugin for more.
