# Commercial readiness audit — checkpoint 01

Baseline: 2e6550e6040f1a8074d3b4f3a2b946893429ae35 (main), CI #922 passed; Graphify run 56 matches baseline. Independent branch; no product changes or merge. Open unrelated PRs #238, #218, #134 excluded. Read AGENTS, CLAUDE, review/learning skills and targeted engine sources. Existing seed_fake/test_perf only create master data (3k customers, 1.5k items, 200 suppliers); five samples/median, not the requested transaction-volume benchmark.

## Phase 1 — first linked scenario, executed on Linux
A completed historical 2025 fiscal year is used to avoid posting into future dates. One active trading day each month, four equal fictional partners, VAT disabled (default). Actual application APIs generate all records. No manual ledger postings. Test compares the entire posted account balance vector against independent signed integer amounts at each checkpoint, plus per-entry balance/count, central inventory reconciliation, customer statement, supplier debt, cost and physical DOT selection. The first purchase includes freight 6,000 and discount 2,000 piasters. Two tires/battery sales per month (24 sales, 24 purchases), credit collection, supplier payment, rent, daily closing, period lock/refusal and distribution. This is intentionally a first slice, not the full commercial-year scenario.

Independent expectations (piasters):
- Opening cash 4,000,000, each capital 1,000,000.
- Monthly purchases 564,000; revenue 780,000; COGS 564,000; expense 20,000; net 196,000. First sale uses 264,000 FIFO cost despite picking the older DOT from the second receipt; remaining cost 300,000.
- Annual revenue 9,360,000; cost 6,768,000; rent 240,000; net 2,352,000; cash 6,352,000; debt and inventory zero; partner current accounts credited 588,000 each after distribution.
- Local environment cannot resolve github.com or import PySide6; the isolated GitHub runner executed the new test. Existing CI #922 is baseline evidence only.

Reproduce in an isolated checkout with installed requirements:
`python -m unittest -v tests.test_commercial_year_audit`

Remaining: returns, deposits, installments/EIR, VAT and feature flags, mixed payments, bank/wallet reconciliation, stock counts, impairment/defective operations and reversals, permissions, backups; expanded cross-cycle and rounding checks; three real volume tiers and timings; fault injection; actual UI on Linux/Windows and three sizes. No findings labelled defects without reproducible evidence; no readiness approval. No new skill lesson yet.

## Execution evidence — 2026-12-01

Test commit: d42dc151f70de748e751310784e0897cac093cce, only test, checkpoint and isolated workflow added. [Run 46563707658](https://github.com/memoteto/morv-tires/actions/runs/46563707658). [Linux logs](https://github.com/memoteto/morv-tires/actions/runs/46563707658/job/142357298712) reviewed: all 12 MONTH checkpoints and YEAR matched; annual cash 6,352,000, profit 2,352,000, partner current credit 588,000 each (piasters). unittest reported 1 test in 0.513s, OK. This includes per-operation assertions, not a UI/performance benchmark. Windows passed; logs independently reviewed: YEAR matched; profit=2352000; cash=6352000; partner shares=588000 each; Ran 1 test in 1.704s. Evidence: https://github.com/memoteto/morv-tires/actions/runs/46563707658/job/142357298772

Commercial readiness remains unestablished. No P0/P1/P2/P3 product defect confirmed in this slice; no duplicate or speculative issue created. No merge or production change. The remaining scope above is untested; this checkpoint is not a completed phase.
