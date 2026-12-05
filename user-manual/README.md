# Morv Tires — Arabic offline manual (work in progress)

Open `user-manual/index.html` directly in a browser, or from repository root run:

```sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory user-manual
```

Open http://127.0.0.1:8765/. No application install, account, database or internet connection required for the manual itself. Stop server with Ctrl+C. Browser printing covers individual pages only; indexed complete PDF not yet produced.

Design choice: dependency-free static HTML pages with shared CSS and JS, rather than adding MkDocs dependencies before offline packaging and Arabic search could be verified. This is a provisional choice, not a completed comparison. Each page can be edited independently. Search index is generated from page bodies. Run `python3 user-manual/check.py --reindex --check-repo` from the repository after edits. No changes to the app or its requirements.

Status: partial, not ready for deployment as the comprehensive manual. 28 central report pages with initial source-based descriptions, navigation, glossary, conceptual accounting and a paper training exercise. No real screenshots, tested SQLite scenarios, full operational guide, complete PDF, or full review. See TECHNICAL.md and coverage.csv.
