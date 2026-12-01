---
name: morv-learning
description: Use at the start and close of every Morv Tires task to reuse verified lessons and maintain existing repository skills without duplicating rules or changing product behavior.
---

# Continuous engineering learning

Repository knowledge is shared by all agents. [LESSONS.md](LESSONS.md) is the single cross-agent lessons register. It is not a substitute for current source, tests, owner approval or the rules in AGENTS.md and CLAUDE.md.

## Before each task
1. Check current branch and commit. Read the relevant existing skill: morv-bugfix, morv-feature, morv-review, morv-report or morv-pr-merge.
2. Use the topic index in [LESSONS.md](LESSONS.md) and read only relevant lesson IDs, their original evidence and the domain skill. Verify they still apply to the current source; historical findings are not proof of a current defect.
3. Follow the normal inspection, analysis, execution and verification gates.

## At task close
1. Review what was learned: root cause, our own mistakes, evidence, successful correction and a reusable prevention check. Distinguish confirmed findings, unresolved hypotheses and untested results.
2. If there is a new reusable lesson, add or update its stable ID in [LESSONS.md](LESSONS.md) with status, concise evidence, preventive rule, limitations and source links. Correct obsolete advice in place. Update the relevant existing skill only when its operational rule needs to change; a dated CHANGELOG.md entry may point to the ID instead of duplicating the evidence. Keep existing history intact.
3. If evidence is incomplete, record it in the owning PR or issue, not as a proven skill. If the shared register is owned by concurrent work, leave a MORV-LESSON marker with evidence/status in the owning PR for later consolidation; do not overwrite concurrent edits. Unresolved entries in the register must be explicitly labeled. Do not call an unverified fix a success.
4. If there is no new durable lesson, state that briefly; do not manufacture a rule or commit.
5. Recheck main, branch and open PR scopes before writing. Do not overwrite concurrent changes. Keep learning-only changes in an isolated documentation branch if the active task does not authorize documentation changes; for inspection-only work, propose the lesson without writing until authorized.
6. Review the diff, check links and Markdown/front matter, and follow applicable CI and explicit merge-approval rules. Do not create extra PRs or rerun expensive suites solely to duplicate information already recorded.
7. State the lesson ID or pending MORV-LESSON reference, evidence, skill updated if needed, and any remaining limitation in the task summary.

## Ownership and scope
- Existing engineering skills own their domain rules. This skill owns the learning process, not a parallel engineering policy.
- Do not change financial policy, product code, schema, dependencies, tests, CI or packaging merely to save a lesson.
- Do not store real customer data, secrets, credentials or private logs. Link to the minimum necessary repository evidence.
- No direct writes to main, force-push, automatic merge or cross-branch editing. Learning does not extend the current task's authority.
- Keep entries concise and reviewable. Prefer regression tests as executable evidence and a short skill rule as guidance.


## Shared record

The initial verified lessons and subsequent evidence are consolidated in [LESSONS.md](LESSONS.md); earlier domain changelogs and PR records remain unchanged as source history.
