# website/

Source of the product site: a landing page, pricing, a changelog, a problems page and the legal drafts, in plain HTML,
CSS and JavaScript with no framework and no runtime dependencies.

```
site.config.json   address, switches (cloud_live, downloads_live), contact mailbox, legal details
templates/   layout.html (navbar, footer) + page bodies, filled with {{placeholders}}; legal/ holds DE+EN drafts
assets/      site.css, site.js, pricing.js (calculator), store.js (plugin search), logo and icons, self-hosted Inter and Geist Mono (OFL-1.1)
```

`python scripts/build_site.py --out site` renders the pages into `site/`: the version is the newest `CHANGELOG.md`
release, the hero numbers and benchmark table come from the README table, and the two timelines are parsed from
`development/CHANGELOG.md` and `development/Probleme.md`. `mkdocs build --strict -d site/docs` then adds the
documentation, and `pages.yml` publishes it after a green `master` run and on every published release.

Motion is CSS transitions plus ~100 lines of JavaScript (scroll reveal, navbar pill, typewriter, count-up); everything
is visible without scripting and switched off under `prefers-reduced-motion`. Colours follow the system theme, dark first.
Prices, plan features, programs and services come from `python/av_server/plans.json`; `pricing.js` mirrors the
server's formula and both are tested against `tests/pricing_cases.json`.

- `cloud_live: false` shows waitlist buttons; `true` shows the upgrade commands and **fails the build** while a legal
  detail is missing. Have the drafts checked by a lawyer before switching it on.
- `downloads_live` only switches step 2 of `#download` (desktop installers); installing `av` and the Docker registry
  are always shown.
- The three install commands come from `webui/src/lib/installOptions.json` (`INSTALL` here), which the desktop app
  shows too.
- `templates/lite.html` is the AV Lite page; the edition table is `EDITION_TABLE` in `python/av_engine/editions.py`.
- `site_url` may include a sub-path (GitHub Pages). For an own domain set it there; the build then writes `CNAME`.

## Pricing and legal pages (v1.11.0)

`templates/pricing.html` is filled from `python/av_server/plans.json`; `site.config.json` holds `cloud_live`, the contact address and the
legal details. The build fails when `cloud_live` is true while a legal gap remains.

`assets/app/` holds screenshots of the web UI with a demo project (1600 px wide WebP). Retake them when those screens change.

`migrate.html` and the source table of `integrations.html` come from the adapters, so the pages cannot differ from the code.

`store.html` and `store/<id>.html` list the plugins: AV's own from the code, public ones from `store/plugins/`. A blocked
entry is left out.
