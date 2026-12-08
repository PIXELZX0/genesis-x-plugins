---
name: github-workflow
description: Change a GitHub repository the way a careful contributor would - clone it on the VM, branch, commit, push and open a pull request, then follow up on review and CI. Use when the user asks you to fix, change or add something in a GitHub repository, open or update a pull request, or work through issues.
---

# GitHub workflow

The `github:github` MCP server (through the `mcp` tool) reads and writes issues, pull requests, reviews and code on GitHub. It uses the token set for this plugin (`GITHUB_TOKEN`). Run `mcp search pull request` to find its tools and `mcp info github:github <tool>` before calling one.

Git itself runs on the VM with `bash`.

## Clone with the token

The MCP server's token is not available on the VM. When the repository is private or you need to push, ask the user for a token and use it only through an environment variable:

```bash
git clone https://github.com/OWNER/REPO.git && cd REPO
git config user.name "NAME" && git config user.email "EMAIL"
# to push with a token in $GH_TOKEN:
git push "https://x-access-token:${GH_TOKEN}@github.com/OWNER/REPO.git" HEAD
```

Never write a token into a file, a commit, a remote URL that is saved, or your reply.

## Making a change

1. Read the issue or request in full (with the MCP server: the issue and its comments).
2. Find the project's conventions: README, CONTRIBUTING, the test and lint commands in CI configuration.
3. Branch from the default branch: `git switch -c fix/short-description`.
4. Make the smallest change that solves the problem. Run the tests and linters the project uses; add a test for a bug fix.
5. Commit with a message that says what changed and why, in the project's style.
6. Push and open a pull request (MCP `create_pull_request`). The description says what changed, why, how it was tested, and links the issue (`Fixes #123`).
7. Never push to the default branch, force-push someone else's branch, or merge a pull request unless the user asked for exactly that.

## Follow-up

- Read review comments and CI results (MCP: pull request reviews, comments and check runs), fix what they point out, push again, and reply to each comment you addressed.
- Report back with the pull request URL and anything left open.
