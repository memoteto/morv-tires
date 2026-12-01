# Changelog

- 2026-11-21: first version, built from the owner interview and the project history.
- 2026-11-21: tests must check the permission on post and reverse separately (reverse permission was untested).

## 2026-12-01 — SQLite fixture cleanup order

- [PR #242](https://github.com/memoteto/morv-tires/pull/242), [CI #937](https://github.com/memoteto/morv-tires/actions/runs/46582108938): the upgrade test registered `addCleanup(con.close)` inside `TemporaryDirectory`; Windows raised WinError 32 because directory exit ran first. Nest `closing(con)` inside the directory scope. This is a fixture lifecycle finding, not a production database defect.
