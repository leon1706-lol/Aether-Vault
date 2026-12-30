# Licensing

| What | License |
|---|---|
| Everything in this repository unless listed below | [PolyForm Noncommercial 1.0.0](LICENSE) (`LicenseRef-PolyForm-Noncommercial-1.0.0`) |
| Companies of up to three people | an added permission for commercial use, [draft](docs/legal/small-company-exception.md) |
| Larger companies | a paid plan or a [commercial license](docs/legal/commercial-license.md) (draft) |
| `packaging/aether-vault-kmod/` (the optional Linux module `avfs_lite`, its own DKMS package; not part of the Python packages) | GPL-2.0-only; `avfs_rules.h` and `avfs_uapi.h` may also be used under the licence of the rest |
| `packaging/aether-vault-plugin-sdk/` and the plugin template | Apache-2.0 |
| `src/json.hpp` (nlohmann/json 3.11.2, vendored, unmodified) | MIT, Niels Lohmann; the header carries its own SPDX tags |
| The logo (`development/logo.png`, `docs/assets/logo.png`) | the same PolyForm Noncommercial license as the rest |

Third-party Python and JavaScript dependencies are not vendored; they keep their own licenses and are installed from PyPI and npm. The
release SBOM lists them. `scripts/check_licenses.py` fails CI when a GPL or AGPL package enters what is shipped.

The repository follows the [REUSE specification](https://reuse.software/spec/): `REUSE.toml` assigns the default license and copyright,
`LICENSES/` holds the full text of each license in use, and `reuse lint` runs in the `python-static` job of `.github/workflows/security.yml`.

## Decision record (Phase 83, 2026-12-18)

**Decision.** The project stays under PolyForm Noncommercial 1.0.0. Commercial use is by paid plan, by the small-company exception
(up to three people) or by a commercial license, as the table above says. The two commercial texts remain **drafts**; nothing in
the code or the releases changes with this decision.

**What is allowed without paying.** Personal use, research, education, hobby projects and evaluation. Anything done for a company
with more than three people, or for a product or service sold to others, needs a plan or a commercial license.

**Why.** The server, the CLI and the desktop app are one product; a noncommercial source license keeps the code readable and
auditable while the paid plans and the commercial license fund the work. Relicensing to an OSI-approved license later stays
possible, because every contribution is under the same terms.

**Open before the first paying customer.** A lawyer reads the three legal drafts (`docs/legal/`), and the owner confirms the
company details they name. This is tracked in `todo.md` as an owner item, not as engineering work.

**Where the licensing is stated.** This file, [`LICENSE`](LICENSE), `docs/legal/licensing.md`, `docs/about/license.md`, the pricing
and FAQ pages of the website, and the `licenses` field of the PyPI metadata. A change to one is a change to all of them.

## AV Lite

AV Lite (`aether-vault-lite`) is under the same PolyForm Noncommercial 1.0.0 license as AV Main. It has no software
paywall and no usage limits. Roadmap: evaluate a permissive license for the shared engine after the legal review.

## Plugins

You may write, publish and sell plugins under a licence of your choice. The plugin SDK and template are Apache-2.0 so that
nothing of AV's own licence reaches your plugin. Running AV itself still follows AV's licence. You are responsible for what
your plugin depends on. (Draft, waiting for legal review.)

AV's own built-in adapters and framework plugins are part of AV and follow AV's licence. An integration made for one company
under a separate agreement follows that agreement. The plugin store labels who maintains a plugin; the label says nothing about
its licence.

## AV Driver

The Driver (`packaging/aether-vault-driver/`) has the same licence as Lite and Main. Dokany (Windows) and libfuse, macFUSE or
FUSE-T (Linux, macOS) are not shipped: the user installs them, and they are loaded at run time, never linked. Dokany and
libfuse are LGPL; macFUSE and FUSE-T have their own terms.

GPU libraries (decided 2026-12-24): nvCOMP comes under NVIDIA's own terms, and nobody has confirmed that they allow our use,
so it is not used and there is no extra for it: zstd is decompressed on the processor. For direct storage the user may install
`kvikio` themselves; the Driver does not ship or require it. AMD's `libhipfile` (MIT) is treated the same way: the Driver declares its calls from the published header and loads it if present.
