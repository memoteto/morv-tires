# Morv Tires — Arabic offline manual (work in progress)

Open `user-manual/morv-manual.html` directly in a browser. Alternatively, from the repository root run:

```sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory user-manual
```

Open http://127.0.0.1:8765/morv-manual.html. No application install, account, database or internet connection is required to read the manual. Stop the server with Ctrl+C.

The single-file HTML embeds CSS and JavaScript, including the offline navigation, search, theme and print controls. Edit the source fragments in `src/` and regenerate with `python3 user-manual/build.py`. Run `python3 user-manual/check.py --check-repo` to check fragment links and report catalog coverage. The optional example scripts in `tools/` require the application's Python environment and use temporary databases; their results must be verified independently.

This consolidated guide includes 79 pages (41 guide pages + 38 report
pages). The application source baselines are documented below. Examples and
journal entries were run on fictional data (`tools/scenario.py` and
`tools/report_examples.py`); the report data and the screenshots may come from
different fictional scenarios. Pages without a screenshot say so. The
`coverage.csv` matrix lists which screens and outcomes have evidence.
`TECHNICAL.md` is a historical note, not the current release checklist.

Twenty-one reused images shown in the guide (dashboard, login, inventory, sales,
treasury and reports) were refreshed from the 1366×768 light-theme artifact
of visual audit 48133012695, same source and fictional data as below.
Historical files under `assets/shots/` which are no longer referenced are
not embedded in the HTML.

The first-run chapter uses five additional light-theme screenshots from main
commit `724a4ae4ffc51597f7dd85ce438059db98b16297`
([visual audit](https://github.com/memoteto/morv-tires/actions/runs/48133012695)),
with fictional data and numbered callouts. These five are named `assets/shots/start-*.png`.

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

Main compatibility was checked through `b35dbd2d` (#420). Its only application
change releases a supplier quotation editor on close; it does not change the
visible controls, text, or layout shown in the captures.

The partners, opening balances, treasury, profit distribution and partner
statement chapters were rechecked against main `90d8893e859e06488b1306811ff47f79738372ff` (#457).
New connected numerical examples are illustrative, arithmetic-checked and
source-based; they have not been executed on a new application fixture.
The existing screenshots and earlier runtime examples retain their historical
provenance. The builder accepts an optional per-page source commit; unchanged
chapters retain their original reference. Unmerged #458 is not a source for
this documentation update.
