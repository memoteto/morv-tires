---
name: morv-learning
description: Use at the start and close of every Morv Tires task to reuse verified lessons and maintain existing repository skills without duplicating rules or changing product behavior.
---

# Continuous engineering learning

Repository knowledge is shared by all agents. It is not a substitute for current source, tests, owner approval or the rules in AGENTS.md and CLAUDE.md.

## Before each task
1. Check current branch and commit. Read the relevant existing skill: morv-bugfix, morv-feature, morv-review, morv-report or morv-pr-merge.
2. Read only related lessons and changelog entries. Verify they still apply to the current source; historical findings are not proof of a current defect.
3. Follow the normal inspection, analysis, execution and verification gates.

## At task close
1. Review what was learned: root cause, our own mistakes, evidence, successful correction and a reusable prevention check. Distinguish confirmed findings, unresolved hypotheses and untested results.
2. If there is a new reusable lesson, update the most relevant existing skill with a concise actionable rule, and add a dated entry to its existing CHANGELOG.md with the PR/commit/test evidence. Correct obsolete advice rather than accumulating contradictory copies.
3. If the evidence is incomplete, record the investigation in the owning PR or issue, not as a proven skill. Do not call an unverified fix a success.
4. If there is no new durable lesson, state that briefly; do not manufacture a rule or commit.
5. Recheck main, branch and open PR scopes before writing. Do not overwrite concurrent changes. Keep learning-only changes in an isolated documentation branch if the active task does not authorize documentation changes; for inspection-only work, propose the lesson without writing until authorized.
6. Review the diff, check links and Markdown/front matter, and follow applicable CI and explicit merge-approval rules. Do not create extra PRs or rerun expensive suites solely to duplicate information already recorded.
7. State the skill updated, its evidence and any remaining limitation in the task summary.

## Ownership and scope
- Existing engineering skills own their domain rules. This skill owns the learning process, not a parallel engineering policy.
- Do not change financial policy, product code, schema, dependencies, tests, CI or packaging merely to save a lesson.
- Do not store real customer data, secrets, credentials or private logs. Link to the minimum necessary repository evidence.
- No direct writes to main, force-push, automatic merge or cross-branch editing. Learning does not extend the current task's authority.
- Keep entries concise and reviewable. Prefer regression tests as executable evidence and a short skill rule as guidance.

## Initial verified lessons (2026-11-30)
- **Lint before publishing:** PR #219, CI #846 failed Ruff B023 in a new geometry test because a nested helper captured a loop variable. Binding the dialog explicitly in 0d8eaf3 passed Ruff and CI #848. Run targeted lint before publishing where available; otherwise disclose the missing check. Never silence the rule.
- **Visual verification:** CI #848 passed, yet its actual folded supplier screenshot at 1366x768 showed an empty left card. Test the visible container and occupied width, not just hidden child fields; inspect folded and expanded screenshots. The later correction in #219 is not certified by this historical observation.
- **Transient test failure:** PR #217 recorded a Windows notification timing assertion failing once and passing on rerun without a code change. That proves a transient result, not its root cause or a permanent fix. Keep the failure evidence and do not label it resolved without diagnosis.
- **Financial boundaries:** PR #217 exposed return-rounding and invalid zero-quantity cases in pure NRV rules before operational integration. Exercise boundary values and fragmented returns; verify conserved totals and per-part bounds. A passing pure-core test does not prove posted ledger or stock behavior.

Evidence: [#219](https://github.com/memoteto/morv-tires/pull/219), [CI #846](https://github.com/memoteto/morv-tires/actions/runs/46360677800), [CI #848](https://github.com/memoteto/morv-tires/actions/runs/46361358968), [#217](https://github.com/memoteto/morv-tires/pull/217).
