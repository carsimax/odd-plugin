# Python v10 Phase 7: TUI on Textual
Objective: rebuild the v9 Ink/React installer TUI (`plugins/odd-claude/tui/src/`, ~780 non-spec lines) on Textual, calling the Phase 6 Python installer, as Phase 7 of `docs/roadmap-v10-python.md` defines. Branch: `feat/py-tui` (base `ceb6494`). Delivery: `single-pr`. Runner: `uv run pytest`; `npm test` stays green.

## Specs
- **S1** Roadmap Phase 7 goal, verbatim: "The existing menu and flows on Textual." Scope, verbatim: "Menu (Install / Update / Configure models / Manage backups / Uninstall / Quit); flows install, models, update, uninstall, backups; services call the Python installer functions." Current system (roadmap section 4), verbatim: "Flows: install (welcome, detection, profile, models, extras, deps, review, installing, complete), models, update, uninstall, backups. Services call installer orchestrate functions." TUI decision (roadmap section 2), verbatim: "\"Portar a Textual (Recommended)\"". Assumptions (parent): (a) one Python module per v9 TUI file in `src/odd_claude/tui/` (logic, router, services, screens, app, main), same screens, labels, keys and texts as the Ink TUI; (b) `odd-claude` with no arguments launches the TUI, as the v9 launcher did (`scripts/install.sh` launcher runs the bundle; no args starts the TUI); every subcommand keeps working — this restores the v9 contract rather than changing it: the v9 launcher `odd-claude` (written by `scripts/install.sh`) starts the TUI with no arguments, and the Phase 6 launcher now points at the v10 `odd-claude`, so without this the no-argument behaviour would regress; (c) services call the Phase 6 functions in `src/odd_claude/installer/` (orchestrate, update, models, backup, plan), never re-implement them and never spawn a CLI; (d) Textual is added as a runtime dependency in `pyproject.toml` (the roadmap decision authorizes it; the Phase 0 spike `spikes/py-03-textual/` is the reference); no other new dependency; (e) `tui/src/services.spec.ts` (1 case) is ported per `docs/contracts/test-mapping.md`; `tui/src/app.spec.tsx` is dropped and replaced by Textual pilot tests, as that mapping row states. Check: modules exist; `uv run pytest tests/tui` exits 0; `uv run odd-claude` with no arguments in a sandbox HOME starts the TUI and `q`/Quit exits 0.
- **S2** Exit criterion, verbatim: "Each flow completes in a sandbox using Textual's test pilot; install flow produces the same manifest as the CLI install." Check: `tests/tui/test_flows.py` drives the menu and each of the 5 flows (install, models, update, uninstall, backups) to completion with `App.run_test()` pilot in a sandbox HOME (HOME, CLAUDE_CONFIG_DIR, ODD_CLAUDE_HOME under tmp_path; fake `claude`, `gh`; real or fake `uv` as the Phase 6 tests do); the install flow's `manifest.json` equals the one `odd-claude install` (CLI) writes for the same selections, ignoring only `installedAt`.
- **S3** Roadmap Phase 7 risk, verbatim: "Item 6 (UI flows are hard to regress-test; mitigate with pilot tests)." Parent assumptions (risk items as numbered in the ODD high-risk list: 1 persisted data, 3 consumed contracts, 5 delivery/dependencies, 6 no test would catch a regression): item 1 (the install, update, uninstall and backups flows write or delete manifest.json, backups and ~/.claude content; mitigated by sandbox-HOME pilot tests), item 3 (`odd-claude` with no arguments), item 5 (Textual runtime dependency). Check: an independent odd-verify runs on the TUI unit (incl. mutation probes on the flows to confirm the pilot tests catch them); blockers fixed and rechecked; findings in the Log.

## Tasks
- T1 | S1, S2 | done 2b04340, 324d4cb | odd-worker (port logic, router, services, screens, app, main to `src/odd_claude/tui/`; `odd-claude` no-arg launch in `src/odd_claude/cli/main.py`; Textual in `pyproject.toml`/`uv.lock`; `tests/tui/` with the ported services test and the pilot flow tests) | Risk: item 1 (flows write persisted data; sandbox pilot tests), item 3 (`odd-claude` no-arg launch), item 5 (Textual dependency), item 6 (UI flows) -> odd-verify; done when: `uv run pytest tests/tui tests/cli/test_main.py` exits 0, the S2 manifest equality test passes, and `npm test` exits 0, and `tests/cli/test_main.py` has a test that `odd-claude` with no arguments (sandbox HOME) starts the TUI and Quit exits 0
- T2 | S3 | done | odd-verify on T1, one correction batch per blocker set, then the review lane per work-unit commit under the standing consent | Risk: items 1, 3, 5, 6; done when: no open blocker; a Log entry lists each mutation probe run (which flow it mutated, which pilot test caught it) and each reviewed candidate's lineage id and verdict

Route: Coordinator ON, every write is an odd-worker. One unit of behaviour (the TUI with its tests), so one writer; no parallel batch. Out of scope: installer behaviour changes (Phase 6), repo restructure and payload text (Phase 8), deleting the Ink TUI (Phase 8.5).

## Log
- L1 (2026-11-28): "si" (answer to "¿Lo fusiono y arranco la Fase 7, la interfaz de terminal con Textual?"; PR #75 merged as `ceb6494`; Phase 7 started on `feat/py-tui`).
- L2 (2026-11-28): Size observed by the parent: `tui/src` non-spec files main 29, logic 47, services 55, router 59, app 255, screens 330 lines; specs app.spec.tsx 29 cases (drop), services.spec.ts 1 case (port).
- L3 (2026-11-28): Standing review consent: "Sí, consentimiento" (question: "¿Me das consentimiento permanente para revisar los commits de unidad de trabajo de la rama feat/py-tui (Fase 7), hasta 3 pasadas cada uno (1 revisión + 2 correcciones)?"); it covers the work-unit commit candidates of `feat/py-tui` only.
- L4 (2026-11-28): "Plan check: 6 findings. F1 no-arg launch test in T1 done-when. F2 mutation probes recorded in the Log. F3/F6 risk items defined and aligned (1, 3, 5, 6). F4 no-arg TUI is v9 parity (the v9 launcher starts the TUI), not a new contract; no human question. F5 item 1 added for flows that write persisted data."
- L5 (2026-11-28): T1 verify at 2b04340: 2 S3 blockers (test gaps, code correct): M06 `app.py:194` dropping `reversed()` restores the oldest backup and no test failed; M22 `app.py:187-188` removing the Review gate runs the install after a failed plan and no test failed. Advisories: `_install` passed `force` unlike v9 `services.ts`; step labels cut at 43 chars without ellipsis; Detection "Node" row became "uv" (accepted for v10).
- L6 (2026-11-28): Mutation probe table, first run at 2b04340 (35 mutations, `pytest tests/tui -k 'not manifest_equals'`).

| # | Mutation | Caught by |
|---|---|---|
| M01 | uninstall call skipped | test_uninstall_flow[False],[True] |
| M02 | purge inverted | test_uninstall_flow[False],[True] |
| M03 | purge always False | test_uninstall_flow[True] |
| M04 | confirm toggle does nothing | test_uninstall_flow[True] |
| M05 | backup restore skipped | test_backups_flow_restores_the_chosen_backup |
| M06 | backups list not reversed | survived |
| M07 | update call skipped | test_update_flow_plans, test_update_re_applies...exactly_once |
| M08 | update runs as a dry run | same two |
| M09 | install skipped | test_install_flow_writes, ...installs_the_missing_dependencies |
| M10 | Review plan writes | same two |
| M11 | models flow drops the selection | test_models_flow_applies |
| M12 | install drops the selection | test_install_flow_writes |
| M13 | profile choice ignored | test_models_flow_applies |
| M14 | role cycling ignored | test_install_flow_writes |
| M15 | left/right swapped | test_install_flow_writes |
| M16 | down key broken | 9 tests |
| M17 | up key broken | survived |
| M18 | space broken | test_install_flow_writes, test_uninstall[True] |
| M19 | esc broken | test_install_flow_writes |
| M20 | q broken | test_quit_item_and_q, terminal no-arg test |
| M21 | Installing keys unlocked | test_installing_locks_the_keys |
| M22 | Review gate removed | survived |
| M23 | dependencies always installed | test_install_flow_writes |
| M24 | status line toggle ignored | test_install_flow_writes |
| M25 | builtin selection forced to keep | test_install_flow_writes |
| M26 | claude.ai toggles do nothing | survived |
| M27 | backups Complete returns to menu | test_backups_flow, test_backward_and_forward_neighbours |
| M28 | menu Update mapped to uninstall | test_update_flow |
| M29 | purge not reset on Uninstall re-entry | survived |
| M30 | purge label changed | test_uninstall_flow x2 |
| M31 | no-arg routing removed | both test_main no-arg tests |
| M32 | update ignores --force | survived |
| M33 | detection never runs | >=5 tests time out |
| M34 | Review hint text changed | survived |
| M35 | failure headline lost | test_installing_locks_the_keys |

- L7 (2026-11-28): T2 correction at 324d4cb: `tests/tui/test_probes.py` (verifier probes) and two tests in `tests/tui/test_flows.py`; `services.py` `_install` no longer passes `force` (v9 parity). Recheck at 324d4cb, each mutant 1 failed / 26 passed: M06 -> test_backups_flow_restores_the_newest_backup_first; M22 -> test_review_blocks_the_run_when_the_plan_failed; M32 and M32b (update run / dry-run plan drop force) and M36 (force back in `_install`) -> test_force_reaches_the_update_plan_and_run_but_not_the_install; M34 -> test_the_review_screen_shows_the_v9_hint. M17, M26, M29 covered by test_up_key_moves_the_menu_cursor, the claude.ai toggle probe and the purge reset probe (checked against their mutants at 2b04340). Verdicts: S2 met, S3 met. Parent ran the S2 manifest equality test with network: 1 passed.
- L8 (2026-11-28): T2 review lane under the standing consent (L3): 2b04340 lineage `review-f735711847d45a67`, risk high, lenses risk/resilience/readability/reliability, approved; 324d4cb lineage `review-ad404f15bbd89a3f`, risk medium, lens risk, approved.
