# Simulated usability study

First-run study of AV Lite with **simulated participants** (fresh AI agents with personas), not real people. It is run by
hand, locally; there is no CI job, test or release check for it.

To repeat: build both wheels, the website (`python scripts/build_site.py --out <sandbox>/website`, then `mkdocs build -d
<sandbox>/website/docs`) and copy `README.md` into a fresh folder per participant outside the checkout, with `pip`
pointed at the wheels and an `av` wrapper that logs each call. Give each participant `participant-prompt.md` with one
entry of `personas.md`. Results: `results.md`; problems and fixes: `findings.md`.
