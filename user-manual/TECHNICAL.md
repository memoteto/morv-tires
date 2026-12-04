# سجل مرجعي — عمل غير مكتمل

Commit: `3475d5003e20ac13a0a0570f37425eeb472a5c19` (main). Graphify metadata matches this commit; static map only. Open PRs #331, #332 and #333 were not included in reference.

- Reports: [catalog and builders](https://github.com/memoteto/morv-tires/blob/3475d5003e20ac13a0a0570f37425eeb472a5c19/morv/infra/reports.py), [permissions](https://github.com/memoteto/morv-tires/blob/3475d5003e20ac13a0a0570f37425eeb472a5c19/morv/core/report_access.py), [screen, filters, search and exports](https://github.com/memoteto/morv-tires/blob/3475d5003e20ac13a0a0570f37425eeb472a5c19/morv/ui/reports_page.py).
- Navigation: [shell](https://github.com/memoteto/morv-tires/blob/3475d5003e20ac13a0a0570f37425eeb472a5c19/morv/ui/shell.py), [inventory tabs](https://github.com/memoteto/morv-tires/blob/3475d5003e20ac13a0a0570f37425eeb472a5c19/morv/ui/inventory_page.py).
- Policy: AGENTS.md; CLAUDE.md; docs/inventory-costing-policy.md (historical design, not implementation proof); .claude/skills/morv-report/SKILL.md; .claude/skills/morv-learning/SKILL.md.
- Tests to inspect/run: tests/test_reports.py and applicable batch tests; tools/ui_audit.py supports seeded captures for several reports. No SQLite or Qt tests run in this session. No images verified or included. No accounting engines altered.
- Coverage CSV lists 28 central report keys and 11 root navigation entries only; embedded reports, permissions per screen, workflow and every field still need inventory. Pages are preliminary, not a signed-off accounting manual.
- Update policy: when the catalog or behavior changes, update the affected HTML page and technical reference, regenerate the search index, run check.py --check-repo and link checks, test seeded cases and capture real images; keep source commit per reviewed group. Do not mark verified on CI success alone.
