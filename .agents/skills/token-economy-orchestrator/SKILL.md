---
name: token-economy-orchestrator
description: >-
  Unified always-on token and context economy protocol combining Ponytail implementation discipline, Headroom output selection,
  CodeGraph exploration, Context Mode offloading, RTK compression, and Handoff MCP
  state continuity across all sessions and providers.
---

# Unified Token & Context Economy Protocol

Applies to **every session** across Antigravity, Gemini CLI, Claude Code, Codex CLI, direct chats, project/branch threads, and orchestrated Agent Tide runs.

## Always-On Stack
1. **Implementation (ponytail):** reuse existing code and deliver the smallest complete, tested change.
   **Context (headroom):** apply the matching transform to bulky results, preserve exact errors and retain access to originals.
2. **Code Reading (CodeGraph):** call `codegraph_explore` first before opening files; read narrow line ranges only when needed.
3. **Large Outputs (Context Mode):** offload verbose logs/dumps via `ctx_execute` / `ctx_index` / `ctx_search` (or filter at source).
4. **Shell (RTK):** keep RTK hooks active (`rtk hook <agent>`); use compact CLI flags (`-sb`, `--stat`, `-q --tb=short`) as fallback.
5. **Cross-Provider Continuity (Handoff MCP — when `run_id` is active):**
   - Start every orchestrated step with `read_state(run_id)`.
   - Respect existing `active_decisions`; record new ones with `log_decision`.
   - Never improvise workarounds on broken premises — call `flag_premise_flaw(...)` and stop.
   - Close one checkpoint at a time with `save_checkpoint(...)` or report honestly via `record_failure(...)`.
