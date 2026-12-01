---
name: morv-bugfix
description: Use when a Morv Tires test, CI job or screen behaves wrongly and needs a root-cause fix with verified regression coverage. Not for new features (use morv-feature).
---

# Diagnose, fix, test, repeat

Follow [AGENTS.md](../../../AGENTS.md) and applicable [lessons](../morv-learning/LESSONS.md).

1. Reproduce the exact failure; read the relevant CI log or failing test. Identify whether the failure is in product, fixture, environment, or remains unknown.
2. Isolate the responsible code and prove the cause before changing it. If necessary, measure competing hypotheses with a diagnostic test.
3. Preserve or add a regression that fails for the intended reason before the fix and passes after it; use the approved alternative verification when reproduction is impossible.
4. If an expectation is wrong, show why (e.g. pounds versus piasters); do not change product behavior to fit an invalid fixture.
5. Run the same test, targeted lint and appropriate regression checks. Hand over to morv-review and morv-pr-merge when applicable.

## Diagnostic navigation
- Qt geometry, timing, ownership, layout and lifecycle: QT-01–QT-19; inspect actual widget states and source-matched captures.
- Historical migrations and SQLite fixtures: DB-01–DB-04.
- CI and test-environment diagnosis: CI-01–CI-05.
- Financial and stock invariants: ACC-01–ACC-05; permissions and recovery: SEC-01–SEC-04.
- Performance: PERF-01.
