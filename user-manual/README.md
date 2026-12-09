# Morv Tires — Arabic offline manual (work in progress)

Open `user-manual/morv-manual.html` directly in a browser. Alternatively, from the repository root run:

```sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory user-manual
```

Open http://127.0.0.1:8765/morv-manual.html. No application install, account, database or internet connection is required to read the manual. Stop the server with Ctrl+C.

The single-file HTML embeds CSS and JavaScript, including the offline navigation, search, theme and print controls. Edit the source fragments in `src/` and regenerate with `python3 user-manual/build.py`. Run `python3 user-manual/check.py --check-repo` to check fragment links and report catalog coverage. The optional example scripts in `tools/` require the application's Python environment and use temporary databases; their results must be verified independently.

Status: consolidated review draft for owner approval (79 pages: 41 guide pages + 38 report pages). The HTML references source commit `320f82a9`; this is a source reference, not proof that every statement was reviewed. 25 screenshots are real captures from the program's CI visual audit (run 48026722323, same commit, fake data, 1366x768, light theme); see `assets/shots/`. Screens without a screenshot say so in the page footer. Examples and journal entries come from real runs on fake data (`tools/scenario.py`, `tools/report_examples.py`); claims about screens not run (e.g. dashboard card details, permissions) were read from code. Not established: review by a non-accounting reader, approval of the owner, a printed-PDF acceptance. `coverage.csv` lists each program function and its page. TECHNICAL.md is a historical note.

The first-run chapter uses five additional light-theme screenshots from main
commit `724a4ae4ffc51597f7dd85ce438059db98b16297`
([visual audit](https://github.com/memoteto/morv-tires/actions/runs/48133012695)),
with fictional data and numbered callouts. This provenance covers only
`assets/shots/start-*.png`; earlier captures still need a current-source review.

The supplier-offer chapter's `rfq-2-*.png` and `rfq-3*.png` are three
more fictional-data captures from the same main commit and visual audit,
from the 1366×768 light-theme sample set.

The illustrated purchase invoice and treasury chapters use `purchase-*.png`
and `treasury-*.png` from the 1366×768 light-theme part of the same visual audit.

The point-of-sale chapter uses two additional `pos-*.png` captures from the same 1366×768 main audit; both use fictional data.

The installment list capture is from the same main visual audit. The two
contract and collection form captures were taken directly from Qt at 1366×768
on the same underlying application sources, using the temporary fixture in
`tests/test_ui_installments.py`; the national-ID field is blank in the image.

The settings map, backup page and in-app restore confirmation use three
numbered `settings-*.png` captures from the same main visual audit. The
restore capture depicts an existing installation, not the setup wizard.
