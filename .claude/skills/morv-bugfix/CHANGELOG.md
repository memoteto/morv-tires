# Changelog

- 2026-11-21: first version, built from the owner interview and the project history.
- 2026-11-30: PR #219, CI #850 failed the wide two-column assertion on both OSes at effective width 760; the pair needs 812 before outer chrome. Commit 7ef53b3 specifies wide screen geometry, adds a narrow-screen regression and places the toggle inside the basic card to remove surplus scrolling. [CI #853](https://github.com/memoteto/morv-tires/actions/runs/46367082182) passed all 12 jobs. Source-matched folded/expanded audit images verified; physical screen behavior remains subject to owner verification.
