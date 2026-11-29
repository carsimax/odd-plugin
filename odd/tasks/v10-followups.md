# v10 follow-ups: pending items after Phase 8.5
Objective: close the pending items left after Phase 8.5, before roadmap Phases 9 (memory) and the Ollama work. Branch: `feat/v10-followups` (base `53926e6`). Delivery: `single-pr`, then the v10.0.0 release from main. Runner: `uv run pytest`.

## Specs
- **S1** User request verbatim: "Antes de las fases de la memoria y ollama me gustaría trabajar en todos los pendientes". The user chose all four groups: "Release v10.0.0 (Recommended), Arreglos de código (Recommended), Texto desactualizado (Recommended), Docs de tareas viejos".
- **S2** Code fixes:
  - (a) Tests must not inherit `ODD_CLAUDE_DATA`, `CLAUDE_PLUGIN_DATA`, `ODD_CLAUDE_HOME`, `CLAUDE_PLUGIN_ROOT` or `CLAUDE_CONFIG_DIR` from the caller's environment. A run with `ODD_CLAUDE_DATA=/x` set broke 7 contract tests.
  - (b) `tests/installer/test_install_script.py::test_interrupt_during_build_restores_the_previous_dir[2]` failed once under load and passed 3/3 alone. Make it deterministic.
  - (c) `tests/installer/test_e2e.py`: its `all(...)` check over the hook commands passes when the list is empty. Assert the list is non-empty.
  - (d) `scripts/install.sh`: when the chosen release lacks the v10 wheel, the error should say that release is not a v10 release and how to install v9. The docs should give v9 users their route: the v9.2.0 tag's `scripts/install.sh`.
  - (e) `payload/statusline/statusline.sh`: drop the dead `package.json` version fallback after `VERSION`.
  - (f) `module_root()` in an installed v10 returns `versions/<v>`. When `<home>/current` points at that dir, return the `current` path, so registry rows and the review runner's agents dir survive an update that prunes the old version.
- **S3** Stale text:
  - `docs/README.md` "Current status" still says v9.2.0.
  - `docs/roadmap-v10-python.md`: mark Phase 8.5 done (PR 78). §9 cites the deleted `spikes/`: keep it as history, but make sure no line presents those paths as existing.
  - Stale comments citing `spikes/py-02-mcp` in `src/odd_claude/mcp/review_server.py:2` and `server_core.py:2`.
  - The stale `shortcut:` in the `src/odd_claude/lib/version.py` docstring, if it no longer holds.
  - Keep the node/V8 parity `shortcut:` comments (accepted differences).
- **S4** Old task documents with lint findings: `odd/tasks/upstream-v5.md` (done-without-log on T3-T5), `odd/tasks/v0-5-guards.md` (done-without-log on T0; open tasks without done-when; open tasks on the deleted branch `feat/v0.5-guards`) and `odd/tasks/simplify.md` (whatever the lint reports). Close each one with evidence from git history, or mark a task dropped with its reason. Never invent evidence.
- **S5** Release v10.0.0 after the PR is merged, following `docs/manual.md` "Releasing (manual)". `pyproject.toml` is already 10.0.0. Publishing needs the user's explicit confirmation.

## Tasks
- T1 | S2a-e | pending | odd-worker (includes the README.md and docs/manual.md v9-route text) | Risk: item 5 (published bootstrap install.sh), item 6 (test harness) -> odd-verify; done when: `uv run pytest tests/installer tests/contract` exits 0, also with `ODD_CLAUDE_DATA=/nonexistent` exported; a named test in tests/installer/test_install_script.py asserts the install.sh "not a v10 release" error and the v9 route text; `grep -n "v9.2.0/scripts/install.sh" README.md docs/manual.md` shows the v9 route; `grep -c package.json payload/statusline/statusline.sh` prints 0; test_e2e asserts a non-empty hook list; the interrupt test passes 10/10 in a loop while another pytest run loads the machine
- T2 | S2f | pending | odd-worker (parallel with T1, T3, T4; disjoint surfaces) | Risk: item 3 (shared root used by review runner, skill registry, consent) -> odd-verify; done when: a test with a `current` symlink returns the `current` path and `uv run pytest tests/lib tests/review` exits 0
- T3 | S3 | pending | odd-worker | Risk: none (text only); done when: `grep -n "v9.2.0" docs/README.md` shows no "Current status" claim; the roadmap Phase 8.5 heading or status says done (PR 78); `grep -n "spikes/" docs/roadmap-v10-python.md` hits only lines marked as history; `grep -n "spikes/" src/odd_claude/mcp/review_server.py src/odd_claude/mcp/server_core.py` prints nothing; the version.py `shortcut:` is removed or its reason is logged; `grep -rn "shortcut:" src/odd_claude/lib/setup_fs.py src/odd_claude/lib/setup.py` still hits
- T4 | S4 | pending | odd-worker | Risk: none (task docs only); done when: `node /Users/carsimax/.odd-claude/current/dist/cli/tasks.js` reports 0 findings for upstream-v5.md, v0-5-guards.md and simplify.md; each closed task cites a commit sha or Log entry, or reads `dropped` with a reason
- T5 | S1-S4 | pending | parent seam (full `uv run pytest`, and once with no node on PATH) plus the review lane per work-unit commit | Risk: item 6 (final proof); done when: both suites exit 0 and the reviews are recorded in the Log
- T6 | S5 | pending | parent, after merge, with user confirmation | Risk: item 5 (release); done when: `gh release view v10.0.0` lists the three assets (`odd_claude-10.0.0-py3-none-any.whl`, `odd-claude-payload-10.0.0.tar.gz`, `checksums.txt`) and `scripts/install.sh --no-run` installs 10.0.0 in a sandbox HOME

## Log
- L1 (2026-11-29): "Antes de las fases de la memoria y ollama me gustaría trabajar en todos los pendientes"
- L2 (2026-11-29): Scope answer: "Release v10.0.0 (Recommended), Arreglos de código (Recommended), Texto desactualizado (Recommended), Docs de tareas viejos". Order: fixes first, then release from main after merge (S5).
- L3 (2026-11-29): Standing review consent for `feat/v10-followups` work-unit commit candidates, up to 3 passes each (1 review + 2 corrections). Asked: "¿Me das consentimiento permanente para revisar los commits de feat/v10-followups? Cubre cada commit de trabajo de esa rama, con hasta 3 pasadas por commit (1 revisión + 2 correcciones), y solo esa rama." Answer: "Sí, consentimiento".
- L4 (2026-11-29): Source of S2-S4: the group descriptions the user saw before choosing. "Arreglos de código" was described as "El test que falla a veces, el aislamiento de los tests frente a ODD_CLAUDE_DATA, el chequeo de hooks de test_e2e, el error y la doc de install.sh, la versión en statusline.sh y las rutas a versions/<v> en vez de current." "Texto desactualizado" was described as "La versión en docs/README.md, el estado del roadmap y sus preguntas abiertas, los comentarios que citan spikes y el comentario de version.py." "Docs de tareas viejos" was described as "Cerrar o completar upstream-v5.md, v0-5-guards.md y simplify.md para que el chequeo no dé avisos." So S2f (module_root returning `current`) is the "rutas a versions/<v> en vez de current" item.
