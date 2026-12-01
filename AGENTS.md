# Morv Tires — Engineering navigation

Use the repository's actual source at the current commit as the authority. Also follow the existing engineering and business rules in `CLAUDE.md`. Graphify is a read-only navigation aid, not a substitute for source inspection or tests.

## Continuous learning

Before each task and at task close, follow [morv-learning](.claude/skills/morv-learning/SKILL.md). Read the relevant topic in the shared [engineering lessons register](.claude/skills/morv-learning/LESSONS.md); record new reusable lessons there once, with source evidence. Reuse and maintain existing skills using verified evidence; preserve the scope and approval rules in CLAUDE.md.

## Graphify

- **Graphify**: branch `graphify-maps`, root `metadata.json`, `GRAPH_REPORT.md`, `graph.json` and `graph.html`. Use the metadata first. The code-only map covers `morv/` and updates after relevant changes reach main. It contains static relationships; unresolved or missing edges are not proof that a dependency does not exist.

## For each development task

1. Check the current source branch and commit. Read the relevant source and tests with targeted searches. Consult Graphify metadata before architectural, shared-component, accounting, inventory, dependency, and code-removal tasks. For small isolated text or styling changes, use it when relevant.
2. When using Graphify, check changes since its recorded source commit in the relevant files. Use a small, targeted query by path/symbol; do not put an entire graph into the model context. If unavailable, stale, or irrelevant, proceed with targeted source inspection.
3. Verify every material dependency, function, business rule and proposed change against current source and tests. Treat static guesses and dynamic dispatch as unverified. Inspect shared UI components and accounting/inventory constraints where relevant.
4. Do not run semantic labeling/LLM graph extraction without explicit owner approval. Do not add API keys. Graphify generation is code-only, with no AI labeling, on GitHub Actions.
5. Never merge the generated Graphify branch into main or edit its generated files as a substitute for fixing source. Keep existing engineering approval and verification rules.

If Graphify's metadata commit differs from the current commit, inspect relevant source changes before using the map. Graphify does not cover tests or repository-wide documentation. A successful map build is not evidence that the application or its accounting is correct.

## Keep development tooling outside the product

- Never merge `graphify-maps` into `main`; publish generated Graphify files only to `graphify-maps`.
- Do not add Graphify or its dependencies to `requirements.txt` or the application/build dependency list in `requirements-dev.txt`. Install Graphify only in its independent workflow or an isolated development environment.
- Never ship generated graphs, reports, caches, tools or their dependencies inside the application, EXE, or installer.
- Keep the existing application, CI and packaging paths independent of knowledge-map generation. Do not make product startup, builds or business operations depend on Graphify.
- A map must cover all tracked SQL migrations before publication; coverage means source-file representation, not proof that every SQL statement or relationship was extracted correctly.

## Central business dialogs (W1)

New business dialogs inherit `Modal(title, parent, size="small"|"medium"|"large")`; medium is the default. Use `DocumentTableDialog` for document tables (`size="table"` internally). Screen bounds, automatic form refitting, scrolling and the fixed action footer are inherited; add content to `body` and actions via `add_footer` without local geometry or QSS. Use `DocumentDraftDialog` for metadata, line entry, a bounded draft table and accounting preview; its footer contains approval and cancel only. Use `HistoryDialog` from `document_table.py` for searchable document records: explicit row selection and business IDs, never a combo index. Both templates release transient exec windows centrally. Ordinary forms use the presets; the portrait print preview remains the documented geometry exception. Login and first-run setup retain their existing specialized root windows. W2–W8 behavior is not implied by W1.
