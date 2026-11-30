---
name: codegraph-economy
description: >-
  Graph-first codebase exploration using the CodeGraph MCP (`codegraph_explore`)
  before opening full files or running grep/read loops. Use on every repository
  task with more than 5 files.
---

# CodeGraph Exploration Economy

Use the `codegraph` MCP server as the primary code-reading interface before touching `read_file` or broad grep loops.

## Workflow
1. **Query first:** call `codegraph_explore(projectPath=<repo>, query="<symbols / files / question>")` first. It returns verbatim source + call paths + blast radius in one capped call.
2. **Do not re-read:** treat source snippets returned by `codegraph_explore` as already read; only open a file directly for unindexed regions or targeted line ranges (`StartLine`/`EndLine`).
3. **Keep index fresh:** if `.codegraph/` is missing or stale in a repo (>5 files), run `codegraph init -y <repo>` (first time) or `codegraph sync <repo>`.
4. **Fallback when unindexed:** if CodeGraph is unavailable, narrow with targeted `grep`/`rg` first and read only the matching line window — never dump large files (>300 lines) whole.
