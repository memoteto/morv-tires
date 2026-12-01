---
name: morv-bugfix
description: Use when a Morv Tires test, CI job or screen behaves wrongly and needs a root-cause fix with a permanent regression test. Not for new features (use morv-feature).
---

# Diagnose, fix, test, repeat

## Steps
1. Reproduce first: run the failing test or read the CI job log. Quote the exact failure.
2. Find the root cause in the code, not by guessing. Separate what you verified from what you assume.
3. Fix inside the approved scope. Keep existing behaviour, approved design, accounting and stock rules.
4. Write or keep a permanent test that fails before the fix and passes after. Every discovered bug becomes a test.
5. Run focused lint and the failing/regression tests, then the relevant regression suite. Use full CI per `CLAUDE.md`; do not duplicate the full suite locally without a reason.
6. Stop and ask the owner if the fix needs a scope change, a rule change, or migrating operational data.

## Rules
- Never disable a test, loosen an expectation, or add a workaround that hides the error.
- For Arabic text geometry tests, explicitly apply the production theme and bundled font, polish the control, and verify the text exceeds the measured width before asserting wrapping. Log effective font, text advance, line height, and height-for-width on unexplained failures; do not rely on shared QApplication state or test order.
- Match Qt test widget ownership to production: unsetCursor() on a standalone window can retain WA_SetCursor while restoring ArrowCursor. Check parented controls with real mouse moves, inherited/custom cursors and the unchanged cursor-ownership assertion before changing production cleanup.
- For shared asynchronous UI feeds, distinguish load completion from changed content. Rebuilding unchanged widgets can churn deferred-delete children during theme changes; retain strict lifecycle/widget-count regressions and verify idle work as well as visible results.
- If the test expectation was wrong, say so and show why (for example a pound value where piasters were expected).
- A merged migration is never edited; fix forward with a new one.
- Before adding a migration, inspect historical upgrade tests for fixed version expectations with unbounded migration lists. Pin each historical fixture to its exact target version, assert migration identity, checksums, backup timing, data preservation and idempotence, then separately verify all remaining migrations and foreign keys through the latest schema. Never widen a historical assertion or change the production migrator to make a fixture pass.
- Central primitives are not a shared layout contract: extract repeatable section/fold/resize behavior into one template and test an independent consumer as well as the actual dialogs.
- Before publishing a shared UI change, inspect every consumer and its existing tests, including empty, populated, disabled and transition states. Check actual visibility (not just object existence), footer ownership and geometry. For visual acceptance, capture and inspect the affected real dialogs from the exact tested commit in both themes; verify runtime source paths when a demo differs from CI. Do not attribute a screenshot mismatch to an old build without evidence.
- For timer regressions, inspect the timer state, elapsed time and delivered timeout events before diagnosing. A fixed short qWait is not evidence that a timeout ran. Use a bounded condition-based check or controlled clock/event test only after proving the fixture issue; retain real progress, expiry, deduplication and cleanup assertions. Proven case (toast, Windows CI): after qWait(80) the 50 ms timer was overdue (elapsed=80ms, remaining=0ms, timeouts=0) yet a real QEventLoop delivered five timeouts in 250 ms; use tests.qt_app.wait_until(condition, timeout) instead of a fixed qWait before asserting progress or expiry. Do not increase waits or rerun until green as a substitute for diagnosis.
- In a threaded PySide6 audit, QtTest.qWait can retain the GIL while dispatching deferred QThread deletion and deadlock a reader finishing Python work. Use a bounded real Qt event loop for polling; regress with real file-backed readers in a subprocess so a deadlock fails with a timeout. Do not blame the last logged screenshot or change worker shutdown without a stack/reproducer.
- A fixed count of processEvents() calls does not prove that zero-delay Qt timers ran. Verify timer delivery and drain pending layout requests with a bounded completion check before asserting geometry or photographing it. Handling a parent LayoutRequest must not invalidate the child geometry and post the same parent request again; observe idle refit counts as well as screenshots.
- Responsive geometry tests: set deterministic available screen geometry for both wide and narrow cases. Derive expected columns from effective content width, card minima, gaps and screen margins, not requested modal width; assert actual RTL positions, global frame containment, clipping/scrolling, visible footer and retained values after folding. Include visible empty/loading-to-populated transitions: resizing after an async result must preserve the center and clamp to the screen. Confirm real screenshots in both themes; do not add waits to mask layout errors.
- Conditional inputs must be conditional in parsing as well as visibility; preserve hidden values but never parse gain-only cost/DOT for a stock loss. Test the actual selected line and unchanged preview/posting gates.
- For financial histories, map explicit row selection through the proxy to a stable business ID (including the document source when IDs overlap). Test sorting, filtering, refresh, non-reversible records and no double-click posting. Measure preparation separately from UI rendering; use the existing reader workers and coalesce refreshes when preparation blocks the UI.
- Measure layout allocation before adding scrollbars: hidden columns must not consume visible width, and natural form height should leave the measured minimum for the table. Regression guards need a new independent consumer and synthetic forbidden layouts, not only a list of current dialog names.
- Common causes seen here: docstring first line over 100 characters; ledger posting outside a transaction; future test dates (`ledger.valid_date` refuses them); non-postable account in a test entry; a Qt page object garbage collected in a UI test.

## Good example 1
Test failed with "ترحيل القيد يجب أن يكون داخل معاملة": the test helper posted without `transaction`; wrapped the helper, no production change.

## Good example 2
UI test failed only in CI with `'أقل' not found in '—'`: the date was in the future, so the program balance was undefined; changed the test to use today and kept the assertion.

## Bad example
Wrapping the failing assertion in `skipTest` or widening the expected value. Why it is bad: the bug stays and the suite stops protecting that rule.
