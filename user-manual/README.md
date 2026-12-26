# Morv Tires — Arabic offline manual (work in progress)

Open `user-manual/morv-manual.html` directly in a browser. Alternatively, from the repository root run:

```sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory user-manual
```

Open http://127.0.0.1:8765/morv-manual.html. No application install, account, database or internet connection is required to read the manual. Stop the server with Ctrl+C.

The single-file HTML embeds CSS and JavaScript, including the offline navigation, search, theme and print controls. Edit the source fragments in `src/` and regenerate with `python3 user-manual/build.py`. Run `python3 user-manual/check.py --check-repo` to check fragment links and report catalog coverage. The optional example scripts in `tools/` require the application's Python environment and use temporary databases; their results must be verified independently.

See [REVIEW.md](REVIEW.md) for current measurements. Earlier counts below describe historical checkpoints.

## Historical notes

This consolidated guide includes 83 pages (45 guide pages + 38 report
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

## Unified beginner edition (2026-12-16)

This documentation-only revision retains the original 79 pages, including 38 reports, and adds installation, notifications, beginner accounting and report-reading chapters. The first-run library extract duplicates the first-run chapter already consolidated by #409; #439 is preserved. The settings map is rebuilt from #457; its obsolete annotated image is no longer embedded. Other screenshots and executed examples retain their historical provenance. Selected workflow descriptions were checked against main 90d8893; new numerical examples are explicitly educational, not fresh runtime evidence. The expanded error guide is not an exhaustive inventory of all application exceptions or OS errors. Rebuild and run the repository checks before final approval.

## Interactive learning layer (partial implementation)

The shared offline script adds section/step navigation, explicit local reading progress, screenshot enlargement with existing annotations, and two educational self-checks. Optional Arabic speech uses only an installed local Arabic voice and is not a guarantee of audio support on every system. Original chapter text and images are retained. Reading progress is not evidence of execution or competency. No new screen captures or accounting scenario executions are claimed by this revision. The existing 83 pages include 28 with images, 8 with annotated-image wrappers and 2 of 38 reports with images; the remaining visual and instructional reconstruction, permission reconciliation, exhaustive user-facing error inventory and runtime browser/Qt verification remain open. Do not merge on the basis of this change alone.

## Guided commercial training (partial)

The full-cycle lesson links seven training stages to detailed chapters and adds native offline answer-reveal exercises. Three previously embedded annotated captures are reused with explicit historical provenance; they are not new captures and may show different fictional amounts. The start page links to the guided cycle. Coverage is now 29 of 83 pages with images, 9 with annotations, and 43 placements; report image coverage remains 2 of 38. The scenario was read, not rerun. Full browser/Qt verification, fresh captures and other acceptance gaps remain open.

## Practice paths and numerical exercises (partial)

Seven linked learning paths, 17 additional operation questions, 38 report-purpose questions, and five offline numerical exercises supplement the existing chapters. Examples are educational and do not execute application transactions or prove competency. All existing images and chapters are preserved; no fresh capture or current application scenario run is claimed. A closed-period troubleshooting instruction now explicitly rejects changing the real document date to bypass a lock. Browser runtime, accessibility, complete field-by-field instruction, permissions/error inventory, current screenshots and accounting scenario re-execution remain open. This is not final acceptance.

## Illustrated coach and report decisions (partial, pending review)

Adds shared numbered interactive callouts to 20 existing screenshot placements verified against the corresponding preview image fingerprints, preserves existing SVG annotations, explains practical follow-up for all 38 reports and fixes routing to non-page DOM ids. All 43 embedded screenshot placements and 83 pages in this branch remain intact. Historical screenshot positions and educational exercises do not establish current Qt runtime or accounting behavior. The richer 92-placement Library preview is not identical to this branch; the additional image assets have not been imported. Browser verification of this exact branch build, current-code field and error inventory, accounting scenario re-execution and visual review of all positions remain open. No production application files changed. Do not merge before owner approval.

## Training edition — draft for owner review

Use build.py and check.py --check-repo as above. The builder augments the existing fragments with 49 embedded WebP illustrations from the prior illustrated edition (assets/illustrations.json). The shared coach in assets/app.js keys operating screens by image fingerprint. Report callouts use the common report layout. Review their coordinates when changing screenshots. The older progress notes above describe earlier builds.

assets/report-results.json contains display rows from the fictional scenario at 5ef88298, with document types translated and a teaching note per report. To refresh, run a temporary copy of tools/report_examples.py in the same directory against an empty temporary database. Include the distribution posting date in END (2026-12-17 in this run) and use all t.rows instead of the example slice. Regenerate the display rows and review each lesson against the new values. The illustrated shop and the worked accounting case have different data.

Verified 83 lessons, 92 placements, 297 interactive labels, 38 report tables (294 data rows, two empty states), 57 quizzes and 12 exercises with inputs. Tested local HTML in Qt WebEngine, navigation, malformed links, zoom, theme, Arabic search, progress on reload, input validation and layout geometry at 390 and 1280 pixels. Local Arabic audio, persistence across browser restarts, fresh installation, current desktop UI parity and unassisted learner completion remain unconfirmed. No new screenshots or production changes.

## Training checkpoints: November close and December distribution

The worked cycle separates the 30 November pre-distribution snapshot from the 17 December post-distribution, pre-withdrawal snapshot. Both were replayed on one temporary fictional database against main `b54e9e9`, with the distribution posting date fixed to 17 December only in the test harness. The linked report examples with a December end date belong to the second checkpoint.


## Independent review inventory (2026-12-17)

The coverage matrix now inventories every one of the 83 generated lessons and all 92 original screenshot placements. `page_id` is the published lesson ID; `image_placements` counts embedded screenshot placements rather than unique captures. `historical_image_reviewed` records inspection of the historical screenshot content for all 38 report pages, not verification of the current Qt layout or of the existing positional arrows. The other screenshots remain marked not independently reviewed. Permissions are 49 in `morv/core/security.py` at the reference commit, with six cashier defaults. Existing worked-example provenance is retained.

A separate local review preview based on the exact published HTML blob `8e0e0c73c0b87e9eb2c7ed0fedc4ed71897cf79c` includes new fingerprint-bound report callouts, 15 guided exercises, and beginner navigation improvements. The local preview is not the HTML published by this branch: the large-file upload was not successful. This inventory-only follow-up deliberately does not change the builder, application code, or published HTML. Do not merge on the basis of this review; integration, build/runtime verification of the branch and remaining acceptance criteria are still open.

## Independent review: beginner training source update (draft, not ready to merge)

The shared app and stylesheet were updated using the exact source of the separately delivered HTML review preview. No production application files, original lesson bodies or screenshot bytes were changed. The 83 original lessons and 92 image placements remain. The entry page offers four starting situations, secondary controls are collapsible, and the mobile index is on demand. Report annotations are bound to the 38 existing historical image fingerprints; an unknown report image receives no positional coach. The shared training layer adds 16 multi-step operational exercises and 38 exercises using the embedded training report tables (36 numeric, including legitimate zero values and a numeric detail cell; 2 empty-state decisions). These are educational and do not post transactions or prove competence in the Qt application.

Local Chromium preview evidence: 83 unique lesson routes, all internal anchors, 92 image placements, 92 coaches and 297 pins, 57 retained quizzes; all 36 new numeric report exercises accepted the table value and rejected invalid input; all 18 guided exercises (including two report empty-state exercises, 37 steps) rejected an incorrect choice, accepted the correct choice and supported reset. Tested zoom, search, theme, session progress, mobile index, and no page-level horizontal overflow for all 83 lessons at 390 and 1280 px. No JavaScript errors or external network requests in the loaded preview. The environment blocked file:// and local HTTP navigation; the exact HTML was instead loaded into a Chromium test page with external requests blocked. Direct file opening, cross-session persistence, local Arabic speech, current Qt visual parity, full current-source field/permission/error audit, independent replay of the commercial scenario and unassisted novice use were not certified by this pass. Historical report image placement review does not establish current Qt layout.

**Publication blocker:** the 7.2 MB standalone HTML could not be uploaded through the GitHub connection (HTTP/2 body transport failure). The generated `morv-manual.html` in the branch is still the previous blob `8e0e0c73c0b87e9eb2c7ed0fedc4ed71897cf79c`. The separately delivered and tested preview has Git blob SHA `ab9d332d3b4f23a0d789efb0341859d7e58b1507`. The committed app.js and style.css blob SHAs match the tested preview exactly. Before approval, run `python3 user-manual/build.py`, compare `git hash-object user-manual/morv-manual.html` with the preview hash, run `python3 user-manual/check.py --check-repo --check-published` in the project's Python environment, then commit the regenerated HTML. If the hash differs, inspect why and rerun the browser review on the new artifact. The new optional --check-published guard reports stale generated HTML; it is deliberately not presented as a passing check on this source-only draft. The coverage matrix describes the tested local preview, not the stale checked-in HTML. Do not merge until the artifact is synchronized and the remaining acceptance gaps are addressed and approved.

## Follow-up terminology and publication audit

CI for `b5a35d2` completed successfully, including Linux and Windows test jobs and the existing visual audit. It did not run the manual's optional publication comparison. A direct comparison of all 49 permission rows and six cashier defaults with `morv/core/security.py` found one stale display label. Corrected that label and five instances of the legacy inventory impairment account names in four manual fragments, matching the current display mapping in `morv/core/text.py` from #458. Added a source and generated-table permission comparison under `check.py --check-repo`. The revised standalone local preview preserves all 83 pages, all 92 screenshot placements byte-for-byte, and the previously tested JavaScript and CSS. Its Git blob SHA is `6ba9993878df171befba067901944117feddb817`, superseding the earlier preview hash. The entire repository check and independent accounting replay have not been rerun in this environment.

A second attempt to upload the large HTML via the GitHub contents endpoint failed with the same HTTP/2 body transport error; the branch head and published blob were unchanged after that attempt. Regenerate the standalone file locally using the builder, verify this new preview hash, run the repository and published checks, and commit only the generated HTML to this draft branch. Do not merge until the remaining acceptance gaps are independently verified.
