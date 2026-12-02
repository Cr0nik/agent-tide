---
name: browser-e2e-qa
description: >-
  Real headed browser E2E testing and UI validation via the Playwright MCP
  (`playwright` server) across Gemini, Claude, and Codex. Use whenever building,
  verifying, debugging, or visually auditing a website or web app.
---

# Browser E2E QA (Headed Playwright MCP)

Validate websites and web apps by actually opening them in a visible browser tab and interacting like a real user — never rely solely on reading source code or `curl`.

## Workflow
1. **Ensure the target app is reachable:** if testing a local project and no dev server is listening yet, start it in the background, wait until its HTTP port responds, and record the exact URL (e.g. `http://127.0.0.1:5173`).
2. **Open in a visible browser tab:** call `browser_navigate(url=...)` on the `playwright` MCP server (headed Chrome/Edge window opens automatically so the user can watch every action).
3. **Inspect via accessibility tree first:** call `browser_snapshot()` to get structured element refs (`ref=...`) — faster and far cheaper in tokens than blind pixel clicking.
4. **Click & test every flow:** systematically exercise interactive controls with `browser_click`, `browser_fill_form`, `browser_type`, `browser_select_option`, `browser_press_key`, `browser_hover`, `browser_drag`, `browser_tabs`, and `browser_wait_for` (navigation, buttons, forms, validation states, modals, drawers, tabs, empty/error states).
5. **Check runtime health:** call `browser_console_messages()` (verify zero uncaught JS/React errors) and `browser_network_requests()` (verify zero unexpected 4xx/5xx API or asset failures).
6. **Check layout & responsiveness:** use `browser_resize(width, height)` (e.g. `1280x800` desktop and `390x844` mobile) and `browser_evaluate` when verifying overflow, clipping, alignment, or contrast.
7. **Capture visual evidence:** use `browser_take_screenshot(filename=...)` when reporting visual bugs or proving a UI fix; if Agent Tide provided an output folder for the turn, save the PNG directly there and reference it with a relative Markdown link so it renders inline in chat.
8. **Clean up & report truthfully:** close temporary test tabs (`browser_close`) and stop temporary dev servers you spawned (unless asked to leave them running). Report every flow tested, real pass/fail observations, console/network errors found, and any untested edge cases marked `[NÃO VERIFICADO]`.
