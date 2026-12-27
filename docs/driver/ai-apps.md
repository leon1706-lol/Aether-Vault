# AI apps unchanged

`av fs mount ./models --repo . --ref main --layout huggingface` (or `comfyui`, `ollama`) shows a version the way the app
expects it, without a second copy. llama.cpp opens GGUF files from any mount. Checked on 2026-12-25 against
`huggingface_hub` 2.7.0, a running Ollama 0.40.25 and ComfyUI's folder names; CI asks their newest releases every week
(`scripts/driver_apps_check.py`). The check reads the layout from plain files, not through a mount.

## Single tensors of a GGUF file

`Driver` readers and `av://...#tensor=NAME` fetch one tensor without the rest of the file. A commit made with checksum lists on
(`AV_BLOCKLISTS=on`, off by default) also stores a tensor index for `.gguf` files over 16 MiB, so the header with its
vocabulary is not parsed first. A stored index passes the same checks as the header.
