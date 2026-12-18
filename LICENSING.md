# Licensing

| What | License |
|---|---|
| Everything in this repository unless listed below | [PolyForm Noncommercial 1.0.0](LICENSE) (`LicenseRef-PolyForm-Noncommercial-1.0.0`) |
| Companies of up to three people | an added permission for commercial use, [draft](docs/legal/small-company-exception.md) |
| Larger companies | a paid plan or a [commercial license](docs/legal/commercial-license.md) (draft) |
| `src/json.hpp` (nlohmann/json 3.11.2, vendored, unmodified) | MIT, Niels Lohmann; the header carries its own SPDX tags |
| The logo (`development/logo.png`, `docs/assets/logo.png`) | the same PolyForm Noncommercial license as the rest |

Third-party Python and JavaScript dependencies are not vendored; they keep their own licenses and are installed from PyPI and npm. The
release SBOM lists them. `scripts/check_licenses.py` fails CI when a GPL or AGPL package enters what is shipped.

The repository follows the [REUSE specification](https://reuse.software/spec/): `REUSE.toml` assigns the default license and copyright,
`LICENSES/` holds the full text of each license in use, and `reuse lint` runs in the `python-static` job of `.github/workflows/security.yml`.
