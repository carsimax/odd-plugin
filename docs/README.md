# odd-claude docs

**odd-claude** ports gentle-shell (a Pi-harness distribution, cloned read-only and gitignored under `upstream/gentle-shell`) to Claude Code as a plugin. The upstream repo is the single source of truth for behaviour; these docs capture what Claude Code can host and what is still unknown, as the base for a roadmap.

**Current status:** main is v10 (Python, merged in PR #78; v10.0.0 release pending). v9.2.0 was the last TypeScript release (autonomous review: up to 3 passes, standing review consent per tracked feature, `single-pr` default delivery, new `odd-plan-check` agent); v9.1.1 (audit fixes: installer state kept through migration, live update check, hook and CLI hardening, review fails closed); v9.1.0 (Engram and CodeGraph guidance reinforced in CLAUDE.md, rules and agents); v9.0.1 (`update` re-applies hooks, MCP and extras with the new version's installer, so a migration runs in the same update); v9.0.0 was BREAKING (odd-peers retired in favor of Claude Code native cross-session messaging, GitHub workflows removed so releases are manual); v8.3.0 changed rules (same-file writers run one at a time, isolated writers use Agent worktrees only with `worktree.baseRef` set to `"head"`, `/rewind` caveat for Coordinator mode); v8.2.1 added the payload manifest conformance spec (test-only, payload unchanged); v8.2.0 added enforcement opt-in (advisory notices and a user-run `/odd-setup` deny profile, no blocking by default); v8.1.1 fixed odd-4r-review after its first live run (empty lens replies count as failed, intent fenced and capped); v8.1.0 added on-demand capabilities (4r-review runs as the odd-4r-review workflow, the installer writes per-role effort into agents (never for haiku) and ships workflows/, slimmer odd skill and skill descriptions, odd-review MCP text de-duplicated); v8.0.0 fused the orchestrator cards into always-on `rules/` and removed the `cards/` payload; v7.0.0 moved the always-on context into managed `CLAUDE.md` blocks and `rules/` (the persona command and duplicated cards removed); v6.0.0 made odd-claude no longer a Claude Code plugin, it installs globally with a TUI (`odd/tasks/global-installer.md`). v5.3.0 was the last plugin release (harness refinements from research on AI-leader guidance: done-when per task and a read-only feature-document lint CLI, odd-verify skeptical calibration, concise review_status, research doc; 5.2.0 was the session retro skill with a local transcript digest CLI and pressure-tested discipline skills in skill-creator and skill-improver; 5.1.0 was rule hardening: completion gate, test-first excuse table, claim-free verifier handoff, never-weaken rule; new skills systematic-debugging and receiving-review; 5.0.0 was the refinement round: agent escalation removed so assess alone decides the risk tier, one source per prompt rule, lighter hooks, engine lens reviewers apply the lens charter; 4.0.0 aligned with upstream v5, the RDD delivery check only warns; 3.0.0 was the simplification release that removed the hooks module, the banner, the themes, the statusline and the agents/changes/quiet commands): native receipt-driven review (RDD, off by default) on top of v1.1. v1.2 web tools was dropped by user decision 2026-11-19. Peer orchestrators (R07) were retired in 9.0.0 in favor of Claude Code's native cross-session messaging (`ListAgents`, `SendMessage`, `crossSessionInbound`); releases are manual (no GitHub Actions). See [roadmap.md](roadmap.md) and the [RDD section of the plugin README](manual.md#receipt-driven-review-rdd).

## Decisions

1. Source is 100% `upstream/gentle-shell`; no other projects are used as input.
2. Naming: prefix `odd`, global names (no plugin namespace); never `gentle-` (see below).
3. No telemetry of any kind. Telemetry-related Claude Code APIs are documented only as capability facts.
4. Coordinator mode (full delegation) is ON by default (user decision 2026-11-18, kept in the upstream parity phase as a deliberate deviation from upstream organic); `/odd-coordinator off` switches to organic.
5. Superseded by the upstream parity phase: a PreToolUse guard blocks hard-destructive commands and sensitive paths and asks before `git push`, publish and data-loss commands (earlier decision 2026-11-18: no deny/ask/block hooks). Scoped exception for v2 (user decision 2026-11-19): only the RDD Stop settle reminder can block, and only when RDD is turned on (it is on by default since the upstream parity phase). The delivery check (`git push`, `gh pr`) only warns (upstream v5, S2). Superseded in 10.2.0: the guard no longer asks.

## Naming convention

Everything odd-claude ships uses the `odd` prefix: plugin `odd-claude`, harness skills `/odd-<skill>`, agents `odd-<name>`, tools/env vars `odd_*` / `ODD_*`. No `gentle-` prefix is used for anything we name.

## Research

| Doc | Content |
|---|---|
| [research/gentle-shell-inventory.md](research/gentle-shell-inventory.md) | What upstream gentle-shell ships (written separately). |
| [research/portability-matrix.md](research/portability-matrix.md) | Upstream feature → Claude Code mechanism, with gaps (written separately). |
| [research/claude-code-extensibility.md](research/claude-code-extensibility.md) | What Claude Code v2.1.326 plugins can and cannot ship; hooks, subagents, skills, mods. |
| [research/open-questions.md](research/open-questions.md) | Spikes to run before the roadmap. |

## Roadmap

See [roadmap.md](roadmap.md): phase 0 gates (open questions), then eight phases (skeleton, core layer, guards, RDD, mods UX, web tools, cosmetic, deferred) mapped to releases v0.1 to v1.0+, with the out-of-scope list and per-phase status.
