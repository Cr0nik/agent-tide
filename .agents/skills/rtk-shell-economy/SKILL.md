---
name: rtk-shell-economy
description: >-
  Terminal output token compression via RTK (Rust Token Killer) hooks across
  Antigravity, Gemini CLI, Claude Code, and Codex, plus low-token shell flag
  fallbacks when native hooks are unavailable.
---

# RTK Shell Compression Economy

Reduce shell stdout token overhead by 60-90% in every session.

## Rules
1. **Automatic hook rewrite:** when RTK hooks (`PreToolUse` / `BeforeTool`) are active, run standard commands (`git`, `pytest`, `npm`, `cargo`, `ls`, `grep`) normally and let `rtk` compress output transparently.
2. **Verify health when noisy:** if shell outputs suddenly grow unfiltered, verify `rtk --version` and `rtk gain`, or re-run `python backend/scripts/bootstrap_economy.py`.
3. **No-hook fallback:** in environments without native hook support, enforce compact flags at the command itself:
   - Git: `git status -sb`, `git diff --stat`, `git log -n 10 --oneline`
   - Tests: `pytest -q --tb=short <target_file>` (targeted before full suite)
   - Logs/listings: cap line count (`Select-Object -First 50` / `head -n 50`) and filter for errors only.
