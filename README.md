# odd-claude

odd-claude ports the ODD harness to Claude Code. It installs globally (`~/.claude` + `~/.odd-claude`) with a Python (uv) installer and a Textual TUI; it is no longer a Claude Code plugin.

## Quick path

Requirements: `uv`, Python >= 3.14, `gh` authenticated (the repository is private), `jq` (status line). No Node.

```
gh api repos/carsimax/odd-plugin/contents/scripts/install.sh -H "Accept: application/vnd.github.raw" | sh
```

Pin a release: `... | sh -s -- --version <v>`. From a checkout:

```
uv sync && uv run odd-claude install --source .
```

For v9 (the Node release), install from the v9.2.0 tag instead:

```
gh api 'repos/carsimax/odd-plugin/contents/scripts/install.sh?ref=v9.2.0' -H "Accept: application/vnd.github.raw" | sh -s -- --version 9.2.0
```

Run `odd-claude` with no arguments for the interactive installer (TUI).

| Goal | Command |
|---|---|
| Update | `odd-claude update` |
| Roll back | `odd-claude rollback [--to <version>]` |
| Uninstall | `odd-claude uninstall [--purge]` |

## Migrating from the plugin

The installer detects `odd-claude@*`, uninstalls it and copies its state from `~/.claude/plugins/data/odd-claude-*`. Names changed: `/odd-claude:profiles` -> `/odd-profiles` (same for every command), agent `odd-claude:odd-worker` -> `odd-worker`, MCP `mcp__plugin_odd-claude_review__*` -> `mcp__odd-review__*`. Details in the [README](docs/manual.md#migrating-from-the-plugin).

## More

- [odd-claude README](docs/manual.md): install, commands, development
- [Docs](docs/README.md): decisions and research
- [Roadmap](docs/roadmap.md): phases and status
