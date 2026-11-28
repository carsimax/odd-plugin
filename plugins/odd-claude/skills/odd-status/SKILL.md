---
name: odd-status
description: Show read-only odd-claude status (version, data dir, session state, hooks, roadmap phase) and the feature-document lint.
disable-model-invocation: true
---

Show the user the status and the feature-document lint below exactly as printed. Do not run anything else.

!`odd-claude status --session "${CLAUDE_SESSION_ID}" --data-dir "${CLAUDE_PLUGIN_DATA}" 2>&1 || true`

!`odd-claude tasks 2>&1 || true`
