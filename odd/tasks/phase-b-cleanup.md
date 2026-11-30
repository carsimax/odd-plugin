# Phase B cleanup: hook hot path and dead code
Objective: cut the fixed import cost every hook pays and delete dead code found by the Phase A audit, without changing behavior or persisted bytes. Branch: `refactor/phase-b-cleanup` (from `main` 0b15ccf, release 10.2.1). Delivery: `ask-on-risk`. Runner: `uv run pytest`.
Baseline (2026-11-30, installed 10.2.1, RDD on): PreToolUse ~86 ms, PostToolUse ~68 ms, UserPromptSubmit ~69 ms per process (python startup ~14 ms). `python -X importtime`: `odd_claude.lib.state` 33 ms cumulative (pydantic ~10 ms + model construction), `odd_claude.review.gate` 12 ms on every PreToolUse.

## Specs

- **S1** User request (verbatim): "Vamos con la fase b". Phase B as proposed: "Borrar `src/odd_claude/memory/` y código muerto (`is_object`, wrappers triviales, registro de tools duplicado). Unificar helpers duplicados (9 hash, 7 now-ms, 2 parsers de frontmatter; las 7 `truthy` con cuidado y tests). Hot path de hooks: medir con `python -X importtime` el import de pydantic que paga cada hook, y según el resultado quitarlo o usar `if:` en PreToolUse/PostToolUse."
- **S2** Hook hot path: `lib/state.py` stops importing pydantic; the session/plugin state envelope written by `_dump` stays byte-identical (`version`, `sessionId`, `data` key order, `js_stringify(..., 2)` + newline). `hooks/pre_tool_use.py` loads `review.gate` only when the Bash command can need the delivery notice. Measured hook time drops; observable hook output is unchanged.
- **S3** If no other module imports pydantic after S2, remove it from `pyproject.toml` dependencies and refresh `uv.lock` (Risk: item 5).
- **S4** Dead code: delete `src/odd_claude/memory/` (pyc only), `lib/setup.py` `is_object` (unused; MCP has its own), identical if/else branches in `installer/files.py` (~215/217, ~238/240), and byte-identical duplicate helpers in `lib/judgment_day/admission.py:48` and `policy.py:35` (keep one, import it).
- **S5** Out of scope (decided, ultra pushback): merging the 7 `truthy` copies (semantics differ), the 2 frontmatter parsers, cross-module sha256/now-ms consolidation (some hashes are persisted), `review/` shrinking, `plugin_migration.py`, eager `handlers.py`.

## Tasks

- **T1** S2, S3. Route: `odd-worker` U1 (Coordinator ON; parallel with T2, disjoint surfaces). Status: done (L3). Commit: see git log. done when: a test pins `_dump` bytes, `python -X importtime -m odd_claude.hooks.run PreToolUse` shows no pydantic and no `review.gate` for a non-delivery command, focused + full suite pass, before/after ms reported.
- **T2** S4. Route: `odd-worker` U2 (parallel with T1). Status: done (L4). Commit: see git log. done when: the listed code is gone, no remaining references (`codegraph_explore`/grep), full suite passes.
- **T3** S3 delivery check. Route: parent. Status: dropped (L3: pydantic stays a dependency, nothing to verify). done when: a fresh `uv sync` + `uv run pytest -q` and an install from the checkout work without pydantic (Risk item 5).

## Log

- **L1** "Vamos con la fase b"
- **L2** Parent measurement drove scope: pydantic is used only by `StateFile(...).model_dump()` in `lib/state.py:139`; RDD is on, so every PreToolUse takes the full handler and imports `review.gate`. Parent context past the 150k backstop: all writes delegated.
- **L3** T1 done (odd-worker): pydantic and `StateFile` out of `lib/state.py`, bytes pinned by `test_written_state_file_bytes_are_pinned` (md5 equal to HEAD output); `review.gate` imported only for Bash commands containing `push` or `pr` (`test_pre_tool_use_asks_the_gate_only_for_commands_that_can_be_a_delivery`). PreToolUse Read 81.9 -> 33.7 ms, Bash `git status` 80.7 -> 31.6 ms. S3 not applied: pydantic still imported by lib/subagents, quota, feature_doc, stats, retro, doctor, profiles, exploration_budget (next candidate: PostToolUse/UserPromptSubmit still pay it). Tests written after the change (no RED observed); PRESERVE via unchanged suite.
- **L4** T2 done (odd-worker): `is_object` deleted, `installer/files.py` duplicate branches collapsed, `judgment_day/admission._canonical_hash` delegates to `policy.canonical_hash`; parent deleted the untracked pyc-only `src/odd_claude/memory/`. Seam: `uv run pytest -q` 3088 passed, 1 xfailed. odd-review lineage review-7301c5a2733e06d2 approved (4 lenses) and acknowledged.
