# website/

Source of the product site at https://aether-vault.app: a landing page, a changelog and a problems page, in plain HTML,
CSS and JavaScript with no framework and no runtime dependencies.

```
templates/   layout.html (navbar, footer) + index / changelog / problems bodies, filled with {{placeholders}}
assets/      site.css (design tokens, motion), site.js, logo, self-hosted Inter and Geist Mono (OFL-1.1)
```

`python scripts/build_site.py --out site` renders the pages into `site/`: the version is the newest `CHANGELOG.md`
release, the hero numbers and benchmark table come from the README table, and the two timelines are parsed from
`development/CHANGELOG.md` and `development/Probleme.md`. `mkdocs build --strict -d site/docs` then adds the
documentation, and `pages.yml` publishes it after a green `master` run and on every published release.

Motion is CSS transitions plus ~100 lines of JavaScript (scroll reveal, navbar pill, typewriter, count-up); everything
is visible without scripting and switched off under `prefers-reduced-motion`. Colours follow the system theme, dark first.
The custom domain is the `CNAME` file the build writes; DNS is set at the registrar.
