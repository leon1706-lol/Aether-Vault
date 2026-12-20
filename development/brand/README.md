# Brand assets

`logo.svg` is the only logo source. Edit it, then run `python scripts/build_brand.py` and every copy follows:

| Derived file | Used by |
|---|---|
| `development/logo.png` | README |
| `website/assets/logo.png` | Website (GitHub Pages) |
| `docs/assets/logo.png` | the mkdocs site (logo and favicon) |
| `webui/public/logo.png` | the web UI sidebar and the desktop app |
| `webui/src/app/icon.png` | the web UI favicon |
| `desktop/src-tauri/icons/*` | installer, window and tray icons (`tauri icon`) |

`logo.svg.sha256` records which SVG the copies were rendered from; `tests/test_build_brand.py` fails when the SVG changed
and the copies did not. Rendering needs Node with the web UI's dependencies (`cd webui && npm ci`).

`banner.png` (1280×640) is the repository's social preview: upload it under Settings → General →
Social preview, which GitHub offers no way to set from a push. It is cut from the brand sheet, not generated from `logo.svg`.

`legacy/logo-legacy.png` is the previous 3D mark, kept for reference. The terminal banner in `python/av_cli/ui.py` still uses
that design on purpose.
