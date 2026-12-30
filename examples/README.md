# examples/

Small inputs for the research heads, used by the tutorials in `docs/guide/` and by `tests/test_domain_examples.py`
(golden results). Nothing here is downloaded at test time, and nothing is bigger than a few kilobytes.

| Folder | Contents | Source |
|---|---|---|
| `aero/` | commands only: the ISA 1976 standard atmosphere is computed, and the tests check the published table values | ISA 1976 (ISO 2533) |
| `physics/` | `ref.npz` (exact 1-D heat-equation solution), `pred.npz` (noisy surrogate), `ensemble.npz`, `truth.npz`, `spec.yaml` | synthetic, `make_examples.py` (fixed seed) |
| `math/` | `Proofs/Basic.lean` (two theorems, one def), `identities.jsonl` (three expression pairs) | written for this repo |
| `quant/` | `returns.csv`, `features.csv`, `labels.csv`: 504 days of seeded returns with a weak signal | synthetic, `make_examples.py` (fixed seed), **not market data** |
| `migrate-sample/` | a tiny Git project with LFS and DVC data for `av migrate` | see `docs/guide/migrate-from-git-lfs-dvc.md` |
| `plugin-csv-registry/`, `plugin-native/` | example source plugins in Python and in C++ | see their README |
| `policies/`, `rsi_loop/` | policy and improver examples | see their own files |

`python examples/make_examples.py` regenerates the synthetic files byte for byte.

`lite/` holds runnable AV Lite examples ([list](lite/README.md)); the other examples here need AV Main.
