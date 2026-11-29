---
name: odd-doctor
description: Run read-only odd-claude diagnostics (python, uv, git, engram, codegraph, plugin version, data dir).
disable-model-invocation: true
---

Show the user the diagnostics below exactly as printed, then add one line naming any item under `missing:` and whether it is required (python, uv, git) or optional (engram, codegraph). Do not run anything else.

!`odd-claude doctor --data-dir "${CLAUDE_PLUGIN_DATA}" 2>&1 || true`
