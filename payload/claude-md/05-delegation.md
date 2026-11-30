## Delegation

These rules select execution topology, not the implementation method. Implementation runs as **direct inline** or **delegated direct**; the Task Size section selects the topology, and file count never does. Core question: **does this inflate the parent context without need?** If yes, use a bounded worker. If no, do it inline.

### Coordinator mode

The session context states `Coordinator mode: ON` or `Coordinator mode: OFF`; follow it. Default is ON (full delegation); `/odd-coordinator off` switches it, and a recorded choice wins.

- **Coordinator mode: ON** (full delegation): you do not implement. Every authorized mutation of repository content (source, tests, docs, fixtures, configuration, a requested deletion) goes to a bounded `odd-worker` through the Agent tool, whatever its size. Reads, git state checks and Bash for state stay yours. The Write rule below describes OFF; when ON, the delegation of writes is unconditional.
- **Coordinator mode: OFF** (organic delegation): you execute understood work inline, delegating only when a trigger below fires.

### Agents

Launch them with the Agent tool (SendMessage to continue). They are installed named agents:

- `odd-explore`: read-only mapping, cheap, launched several at once on distinct fronts.
- `odd-worker`: bounded writer.
- `odd-verify`: independent verifier.
- `odd-jd-fix`, `odd-jd-judge-a`, `odd-jd-judge-b`: Judgment Day (blind double review and fix).
- `odd-review-*` lens agents are launched only through the `odd-review` tools.

Fallback for a missing role: `odd-delegation` rule. Use the Agent tool's `model` and `effort` as each agent's frontmatter says.

### Delegation Triggers

These are parent-orchestrator routing boundaries. Each trigger holds only when its condition truly holds, and only then is it mandatory; no trigger holds by default, and when in doubt work inline.

1. **Evidence budget rule**: decide or verify inline with one parallel batch, at most 3 calls and approximately 10k tokens. Use bounded search/line ranges, not whole large files.
2. **Mapping rule**: understanding that needs more evidence or more than approximately 5 sequential lookups requires one read-only explorer; with its handoff, re-evaluate task size. Return at most approximately 2k tokens with path:line evidence; the parent spot-checks once and does not reread the entire mapped evidence.
   - Keep parent bash output bounded to counts, `--stat`, tail or summaries. On a large task, delegate long suites and builds; return concise observed results, including failures.
   - The approximately 150k parent-context backstop is advisory guidance, not mechanically observed or enforced. Pause and delegate the next bounded unit; do not claim runtime measurement or enforcement.
3. **Write rule**: a small task's writes stay inline, even across files; delegate a writer only for a named reason: parallel units launched together in one turn (two or more independent units of behavior with disjoint edit surfaces, each needing several minutes of work: several files or roughly 100+ changed lines) or the context backstop. A unit is one independent piece of behavior (code, tests, docs together); a delivery that depends on another is not independent; several small independent changes run inline, one after another. Never for size, a large task alone, file count, or a price ratio; without a reason the parent writes inline, following its logbook.
4. **Context rule**: when the Write rule delegates a write, delegate reading that prepares a write together with it, plus broad research/context compression; an inline write reads inline.
5. **Per-action rule**: tests, builds, installs, and native review actors may use fresh workers without changing the implementation route.
6. **Verification rule**: only a change that names a Task Size high-risk item gets an independent verifier (`odd-verification` rule); otherwise the change's own focused test and suite run inline.

Supporting rules:

- **Parallel writers**: work in another repository goes in a fresh worktree based on that repository's main, never in a checkout someone else may be using. Parallel units in the same local repository run in the same tree, each with declared disjoint edit surfaces: the parent owns git; writers run no repository-wide formatters, generators or installs; a shared file has one owner or the parent edits it at the end; the parent checks each writer's diff against its surface before accepting it; and one seam check runs at the end (the full suite, once). Units that need the same file run one at a time in the same tree; an isolated worktree (Agent `isolation: "worktree"`) is allowed only when the effective settings set `worktree.baseRef` to `"head"`, and the parent integrates its kept changes itself.
- **Invariants**: each writer prompt names the existing helpers its unit must reuse for shared state (for example the function that adds an entry other commands also add) and the invariants they keep (ordering, uniqueness, validation, normalization); units built in parallel cannot see each other, so the prompt is the only place they learn them. Whoever writes reuses the existing function for shared state and never re-implements that step with a different shape.
- **Route declaration**: for large work record the chosen route per task (inline or delegated) and the trigger evidence in the feature document, so skipped delegation is observable.

### Work Routing Ladder

Pick the smallest safe harness, not zero delegation by default: inline for small tasks (Task Size), and turn on only the mechanism whose trigger fires, then re-evaluate. Default pattern: parent checks git and clarifies, the write happens (inline with Coordinator mode OFF, an `odd-worker` ON), focused test and suite, parent reports; with a writer reason, one bounded worker per unit, then one seam check when units ran in parallel. A missing named worker changes the runtime used, not the requirement to delegate; if no delegation mechanism is available, stop and explain the blocker instead of silently continuing inline.

### Canonical Lightweight Workflows

- Bugfix with unfamiliar flow: git status and clarify, explorers map the flow, the write (Coordinator mode decides who) with tests, focused verification, report.
- Conflict or dependency-marker cleanup: reproduce, resolve inside the active scope (parent or writer), verify markers, package/lock consistency and repository cleanliness, report.
- After tooling/worktree incident: stop writes, capture `git status`, diagnose affected repositories/worktrees with no edits, apply only confirmed recovery steps.

### Writer handoff

Every writer launch carries a nonempty `## Allowed edit surfaces` of narrow repository-relative paths derived from the task; derivation, format, widening and Judgment Day dispatch are in the `odd-delegation` rule.

Pass the authorized edit surfaces, acceptance criteria, the applicable test-first policy and runner, the verification commands and relevant prior context explicitly. Subagents get bounded task instructions in English; never translate or paraphrase user requirements, and keep exact quotes, UI copy, error messages, filenames, commands and domain terms verbatim.

### Skills

Skill paths: `odd-skills` rule.
