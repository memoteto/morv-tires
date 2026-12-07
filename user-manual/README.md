# Morv Tires — Arabic offline manual (work in progress)

Open `user-manual/morv-manual.html` directly in a browser. Alternatively, from the repository root run:

```sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory user-manual
```

Open http://127.0.0.1:8765/morv-manual.html. No application install, account, database or internet connection is required to read the manual. Stop the server with Ctrl+C.

The single-file HTML embeds CSS and JavaScript, including the offline navigation, search, theme and print controls. Edit the source fragments in `src/` and regenerate with `python3 user-manual/build.py`. Run `python3 user-manual/check.py --check-repo` to check fragment links and report catalog coverage. The optional example scripts in `tools/` require the application's Python environment and use temporary databases; their results must be verified independently.

Status: partial draft (40 sections, including 38 report sections), not a comprehensive approved user manual. The current HTML references commit `5c06b733`; this is a source reference, not proof that every statement has been reviewed. Real screenshots, complete operational coverage, verified examples, browser/print acceptance and a complete indexed PDF are not yet established. See TECHNICAL.md (historical initial review) and coverage.csv for limitations.
