---
name: odd-scratch
description: Show this session's scratch directory (created at session start, removed at session end) and what is in it.
disable-model-invocation: true
---

Show the user the scratch status below exactly as printed. Do not run anything else.

!`odd-claude scratch --session "${CLAUDE_SESSION_ID}" --data-dir "${CLAUDE_PLUGIN_DATA}"`
