# Contract test mapping: TS contract suite to pytest

Phase 8.5 deliverable (`docs/roadmap-v10-python.md`). The contract suite that lived in `plugins/odd-claude/src/contract/` (TS `node:test`, 88 cases at base commit `570a47a`) is ported to pytest under `tests/contract/`, driving the Python implementation black-box as `ODD_IMPL=py` did. One row per TS case: the TS test name, then the pytest test that ports it (`file::function`, the function docstring repeats the TS name) or `dropped: <reason>` for the TS-only cases. The list of the 88 names is frozen in `tests/contract/ts_case_names.txt`; `tests/contract/test_mapping.py` asserts every name appears below with an existing pytest test or a `dropped:` reason.

Test kits: `impl.testkit` -> `tests/contract/impl.py`, `harness.testkit` -> `harness.py`, `envelopes.testkit` -> `envelopes.py`, `schema.testkit` -> `schema.py`, `canonical.testkit` -> `canonical.py`, `store.testkit` -> `store.py`, `scenarios.testkit` -> `scenarios.py`. `kill-preload.testkit` (the Node `--import` crash injector) is dropped: the Python server is crashed through `tests/mcp/kill_preload.py` (same `ODD_KILL_*` contract).

| TS test name | pytest test or dropped |
|---|---|
| clean tree passes | tests/contract/test_check_naming.py::test_clean_tree_passes |
| prefix identifier fails | tests/contract/test_check_naming.py::test_prefix_identifier_fails |
| upper-case prefix identifier fails | tests/contract/test_check_naming.py::test_upper_case_prefix_identifier_fails |
| tracking-word marker fails | tests/contract/test_check_naming.py::test_tracking_word_marker_fails |
| attributed notice is allowed | tests/contract/test_check_naming.py::test_attributed_notice_is_allowed |
| plugin-namespaced agent or skill reference fails in shipped content | tests/contract/test_check_naming.py::test_plugin_namespaced_agent_or_skill_reference_fails |
| plugin-namespaced MCP tool name fails in shipped content | tests/contract/test_check_naming.py::test_plugin_namespaced_mcp_tool_name_fails |
| global names pass, an attributed reference is allowed, and runtime dirs are not scoped | tests/contract/test_check_naming.py::test_global_names_pass_attributed_reference_allowed_runtime_dirs_not_scoped |
| a forbidden pattern in a workflows/ file is reported | tests/contract/test_check_naming.py::test_forbidden_pattern_in_workflows_file_is_reported |
| 6 clients START the same low-risk candidate at once: one lineage, one acknowledgement works, the rest are replays | tests/contract/test_concurrency.py::test_six_clients_start_same_low_risk_candidate_at_once |
| 6 clients answer the same consent at once: exactly one lineage for the candidate | tests/contract/test_concurrency.py::test_six_clients_answer_same_consent_at_once |
| 6 clients acknowledge the same approval with the same token at once: exactly one burn, one receipt, typed refusals for the rest | tests/contract/test_concurrency.py::test_six_clients_acknowledge_same_approval_at_once |
| START and acknowledge race on one low-risk candidate: a loser of the START never invalidates the winner's burn | tests/contract/test_concurrency.py::test_start_and_acknowledge_race_on_one_low_risk_candidate |
| the real lifecycle yields every family of envelope | tests/contract/test_contract.py::test_real_lifecycle_yields_every_family_of_envelope |
| consent: every envelope the server emitted validates against the vendored schema with the documented patches | tests/contract/test_contract.py::test_every_envelope_validates_against_vendored_schema_with_documented_patches |
| start: every envelope the server emitted validates against the vendored schema with the documented patches | tests/contract/test_contract.py::test_every_envelope_validates_against_vendored_schema_with_documented_patches |
| status: every envelope the server emitted validates against the vendored schema with the documented patches | tests/contract/test_contract.py::test_every_envelope_validates_against_vendored_schema_with_documented_patches |
| consent: each documented patch is still needed (without it a real envelope fails), so the patches stay minimal | tests/contract/test_contract.py::test_each_documented_patch_is_still_needed |
| start: each documented patch is still needed (without it a real envelope fails), so the patches stay minimal | tests/contract/test_contract.py::test_each_documented_patch_is_still_needed |
| status: each documented patch is still needed (without it a real envelope fails), so the patches stay minimal | tests/contract/test_contract.py::test_each_documented_patch_is_still_needed |
| negative controls: corrupting a real envelope is caught by the schema (the validators bite) | tests/contract/test_contract.py::test_negative_controls_corrupting_a_real_envelope_is_caught |
| negative controls: the own-shape checks (acknowledged envelope, receipt hash) bite | tests/contract/test_contract.py::test_negative_controls_own_shape_checks_bite |
| the vendored schemas used here are the byte-exact upstream files (patches live in the test, never in the fixtures) | tests/contract/test_contract.py::test_vendored_schemas_are_the_byte_exact_upstream_files |
| kill -9 mid-START at every fs call: the authority stays readable, the restart converges on exactly one lineage | tests/contract/test_crash.py::test_kill_mid_start_at_every_fs_call |
| kill -9 mid-sweep at every fs call of START: no live lineage is lost, abandoned dirs are only ever removed whole or left as they were, the restart completes | tests/contract/test_crash.py::test_kill_mid_sweep_at_every_fs_call_of_start |
| kill -9 mid-capture at every fs call: no burn, no receipt, the restart reaches approval (or an explicit lost-token stop) and never consumes twice | tests/contract/test_crash.py::test_kill_mid_capture_at_every_fs_call |
| kill -9 mid-acknowledge at every fs call: receipt first, burn second; a retry with the same token completes; never two burns | tests/contract/test_crash.py::test_kill_mid_acknowledge_at_every_fs_call |
| kill -9 BETWEEN the receipt write and the burn: the receipt is inert (not consumed, the delivery hook never denies), the same-token retry completes | tests/contract/test_crash.py::test_kill_between_receipt_write_and_burn |
| the receipt check is what makes `consumed`: a burned lineage whose receipt was removed or altered is never consumed (the delivery hook never denies) | tests/contract/test_crash.py::test_receipt_check_is_what_makes_consumed |
| ODD_IMPL=py | tests/contract/test_impl.py::test_odd_impl_py |
| the resolver resolves the ported entries and names the missing one otherwise (py), and resolves every entry for ts | tests/contract/test_impl.py::test_resolver_resolves_ported_entries_and_names_missing |
| py: a ported entry is the repo venv interpreter running its module, and the kill preload stays a review-server option | tests/contract/test_impl.py::test_ported_entry_is_interpreter_running_its_module |
| no file under src/contract imports a path outside src/contract other than node:* | tests/contract/test_impl.py::test_no_contract_file_imports_outside_contract |
| low risk (0 lenses): approved at once, acknowledged once, consumed; no reviewer ever runs | tests/contract/test_lifecycle.py::test_low_risk_zero_lenses |
| medium risk (1 lens): consent, capture of the single slot, acknowledge; the notice does not need it | tests/contract/test_lifecycle.py::test_medium_risk_one_lens |
| high risk (4 lenses): group capture; the notice shows until the review is acknowledged, then not; a new commit is a new candidate | tests/contract/test_lifecycle.py::test_high_risk_four_lenses |
| correction: a severe finding asks for a fix; the validator approves the CORRECTED identity; the original is never consumed | tests/contract/test_lifecycle.py::test_correction_severe_finding |
| decline: the explicit decline of that exact candidate silences the notice; the next candidate asks again | tests/contract/test_lifecycle.py::test_decline_silences_notice_next_candidate_asks_again |
| consent is the human's: relaying twice, a wrong binding or a moved candidate never grants anything | tests/contract/test_lifecycle.py::test_consent_is_the_humans |
| coverage: every tool of the server and every envelope family was exercised and conformed | tests/contract/test_lifecycle.py::test_coverage_every_tool_and_envelope_family_exercised |
| S21: a failing action prints to stderr and exits non-zero (relative --data-dir) | tests/contract/test_main.py::test_s21_failing_action_prints_to_stderr_and_exits_nonzero |
| S21 preserve: a successful coordinator status still exits 0 with the same output | tests/contract/test_main.py::test_s21_preserve_successful_coordinator_status |
| S22: setup without --settings reads <CLAUDE_CONFIG_DIR>/settings.json | tests/contract/test_main.py::test_s22_setup_reads_claude_config_dir_settings |
| S23: status lists hook events from <CLAUDE_CONFIG_DIR>/settings.json running dist/hooks/run.js | tests/contract/test_main.py::test_s23_status_lists_hook_events_running_the_hook_runner |
| the 9 persisted formats each have a fixture directory with a captured file | tests/contract/test_persisted_formats.py::test_nine_persisted_formats_each_have_a_fixture_directory |
| Session state: the captured envelope is read back by the status CLI | tests/contract/test_persisted_formats.py::test_session_state_read_back_by_status_cli |
| Plugin-wide state: delegation.json and review-mode.json are read back by their CLIs | tests/contract/test_persisted_formats.py::test_plugin_wide_state_read_back_by_their_clis |
| Agent status, Scratch and Logs: a fresh sandbox run reproduces the fixtures | tests/contract/test_persisted_formats.py::test_agent_status_scratch_and_logs_fresh_run_reproduces_fixtures |
| Output schemas: stats, retro and tasks-lint outputs reproduce the fixtures | tests/contract/test_persisted_formats.py::test_output_schemas_reproduce_fixtures |
| Review store: the captured lineage is read by the review server without a store error and stays byte-identical | tests/contract/test_persisted_formats.py::test_review_store_captured_lineage_read_by_server_and_byte_identical |
| Installer: the captured manifest.json and settings-state.json are read by uninstall --dry-run; a wrong version is rejected | tests/contract/test_persisted_formats.py::test_installer_captured_manifest_and_settings_state_read_by_uninstall_dry_run |
| Data dir env: every row of the table resolves to its data dir | tests/contract/test_persisted_formats.py::test_data_dir_env_every_row_resolves_to_its_data_dir |
| CLI: PostToolUse fixture exits 0 with advisory-only JSON; hooks.json registers it with a short timeout | tests/contract/test_post_tool_use.py::test_cli_post_tool_use_exits_0_with_advisory_only_json_and_hooks_json_registers_it |
| F2: a FIFO transcript_path is ignored without hanging | tests/contract/test_post_tool_use.py::test_f2_fifo_transcript_path_is_ignored_without_hanging |
| F1: 10 parallel PostToolUse processes count exactly and notify exactly once | tests/contract/test_post_tool_use.py::test_f1_ten_parallel_post_tool_use_count_exactly_and_notify_once |
| F1 stress: 10 parallel spawns x 20 rounds always give 1 notice, lookups + logged lock timeouts == 10 and no leftover lock/marker files | tests/contract/test_post_tool_use.py::test_f1_stress_ten_parallel_spawns_times_twenty_rounds |
| release-payload: tarball has the versioned top dir with only PAYLOAD_ITEMS and checksums verify | dropped: TS-only: tarball of the TS payload (dist/, package.json); the Python tarball is covered by `py release-payload: writes the wheel...` |
| release-payload: deterministic output | dropped: TS-only: the TS bundle script; covered by `py release-payload: deterministic output` |
| release-payload: --bundle is required, writing nothing | dropped: TS-only: the TS script's `--bundle <path>` file option; the Python script's `--bundle` is an output directory, covered by `py release-payload: a missing --bundle...` |
| release-payload: fails when dist/ has an untracked new file | dropped: TS-only: `dist/` drift check; the Python product has no committed `dist/` |
| release-payload: --bundle without a value is rejected, writing nothing | dropped: TS-only: covered by `py release-payload: a missing --bundle, a --bundle without a value...` |
| release-payload: a failing build stops the release, writing nothing | dropped: TS-only: `npm run build` failure; the Python failing build (`uv build`) is covered by `py release-payload: a missing --bundle...` |
| release-payload: fails when the build leaves dist/ different from what is committed | dropped: TS-only: `dist/` drift check; the Python product has no committed `dist/` |
| release-payload: rejects a missing or unsafe version, writing nothing | dropped: TS-only: covered by `py release-payload: a missing --bundle...` (missing and unsafe version cases) |
| bump-version: updates package.json, plugin.json and marketplace.json preserving format | dropped: TS-only: edits `package.json`, `plugin.json` and `marketplace.json`, which no longer exist; covered by `py bump-version: updates pyproject.toml...` |
| bump-version: tolerates missing plugin.json and marketplace.json | dropped: TS-only: `plugin.json` and `marketplace.json` are not part of the Python release |
| bump-version: rejects bad semver and downgrades, leaving files untouched; --allow-downgrade permits | dropped: TS-only: edits `package.json`; covered by `py bump-version: updates pyproject.toml...` |
| py release-payload: writes the wheel, the versioned payload tarball (only PAYLOAD_ITEMS plus VERSION) and verifying checksums | tests/contract/test_release_scripts.py::test_py_release_payload_writes_wheel_tarball_and_verifying_checksums |
| py release-payload: deterministic output | tests/contract/test_release_scripts.py::test_py_release_payload_deterministic_output |
| py release-payload: a missing --bundle, a --bundle without a value, a missing or unsafe version and a failing build write nothing | tests/contract/test_release_scripts.py::test_py_release_payload_bad_inputs_write_nothing |
| py bump-version: updates pyproject.toml preserving format; rejects bad semver and downgrades untouched; --allow-downgrade permits | tests/contract/test_release_scripts.py::test_py_bump_version_updates_pyproject_and_rejects_bad_input |
| retro CLI as a script: prints the digest and exits 0 on bad input | tests/contract/test_retro.py::test_retro_cli_as_a_script_prints_digest_and_exits_0_on_bad_input |
| the compiled server speaks MCP over stdio: only protocol on stdout, nothing on stderr, exits when stdin closes | tests/contract/test_review_server.py::test_server_speaks_mcp_over_stdio |
| m2: a large reply is complete when stdin closes right after the request | tests/contract/test_review_server.py::test_m2_large_reply_is_complete_when_stdin_closes_right_after_the_request |
| the server entry exits cleanly on SIGTERM | tests/contract/test_review_server.py::test_server_entry_exits_cleanly_on_sigterm |
| CLI: SessionStart fixture records session start in state and emits context | tests/contract/test_run.py::test_cli_session_start_records_state_and_emits_context |
| CLI: unknown event and missing data dir env exit 0 (the home default is used) | tests/contract/test_run.py::test_cli_unknown_event_and_missing_data_dir_env_exit_0 |
| setup rejects --statusline on as an unknown argument: exit 2, error on stderr, nothing on stdout | tests/contract/test_simplify.py::test_setup_rejects_statusline_on_as_unknown_argument |
| setup rejects the removed statusline flags without touching settings (S3) | tests/contract/test_simplify.py::test_setup_rejects_removed_statusline_flags_without_touching_settings |
| SubagentStart/Stop still feed stats through the hook runner (S2, S4) | tests/contract/test_simplify.py::test_subagent_start_stop_still_feed_stats_through_hook_runner |
| status line shows model, effort, ctx and the odd version segment | tests/contract/test_statusline.py::test_status_line_shows_model_effort_ctx_and_odd_version |
| status line omits the odd segment silently when package.json is missing | tests/contract/test_statusline.py::test_status_line_omits_odd_segment_when_version_is_missing |
| status line reads the autocompact marker from CLAUDE_CONFIG_DIR/settings.json and prints English day names | tests/contract/test_statusline.py::test_status_line_reads_autocompact_marker_and_prints_english_day_names |
| status line keeps the missing-jq fallback | tests/contract/test_statusline.py::test_status_line_keeps_missing_jq_fallback |
| 10 concurrent Stop processes for one session and candidate: exactly one block, every exit 0 | tests/contract/test_stop.py::test_ten_concurrent_stop_processes_exactly_one_block |
| T6 fast path: with the global switch unset or off a due high-risk candidate stays silent and the Stop hook starts zero git processes | tests/contract/test_stop.py::test_t6_fast_path_zero_git_processes_when_switch_unset_or_off |
| the plugin tree passes the naming check (the vendored corpus is outside it) | tests/contract/test_vendor_naming.py::test_payload_tree_passes_naming_check |
| SOURCES.md records upstream commits, paths, and MIT attribution | tests/contract/test_vendor_naming.py::test_sources_md_records_upstream_commits_paths_and_mit_attribution |
