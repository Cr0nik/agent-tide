---
name: context-mode-economy
description: >-
  Keep bulky command outputs, full test logs, API dumps, and large search results
  out of the LLM context window using the Context Mode MCP (`ctx_execute`,
  `ctx_batch`, `ctx_index`, `ctx_search`).
---

# Context Mode Offloading Economy

Never paste raw multi-hundred-line logs, JSON dumps, build outputs, or generated artifacts directly into the conversation context.

## Workflow
1. **Run heavy commands outside context:** use `ctx_execute` (or `ctx_batch` for multi-step probes) so stdout is indexed outside the context window instead of flooding tokens.
2. **Index large files/outputs:** use `ctx_index` when inspecting big logs, docs, or generated outputs, then retrieve only exact matching snippets with `ctx_search`.
3. **Filter at source when MCP is absent:** pipe or flag commands to emit minimal signal (`pytest -q --tb=short`, `git diff --stat`, `Select-Object -First 40` / `head -n 40`).
4. **Zero duplicate dumps:** never repeat tool output verbatim in your reply when the user or tool trace already shows it.
