# Plugin Store

The data behind the Plugin Store. `plugins/<id>.json` is one listed plugin; `scripts/build_store.py` checks every entry and
writes the signed index that `av plugin` reads. AV's own sources are added from the code and have no file here.

| Field | Meaning |
|---|---|
| `id`, `name`, `description` | the id equals the file name |
| `label` | `public`, or `admin` for the ids in `admin.json` only |
| `kind`, `publisher`, `license`, `repository`, `homepage`, `added` | as in the plugin's `plugin.json` |
| `status`, `reason` | `active`, `deprecated` or `blocked`; a block needs a reason |
| `versions` | `version`, `sdk`, `av`, `python`, `platforms`, `permissions`, and `files` with `name`, `url`, `sha256` |

Only the owner merges changes here (`.github/CODEOWNERS`). The rules are in [POLICY.md](POLICY.md).
