# AI apps unchanged

`av fs mount ./models --repo . --ref main --layout huggingface` (or `comfyui`, `ollama`) shows a version the way the app
expects it, without a second copy. llama.cpp opens GGUF files from any mount. The layouts follow fixtures of each app's
folder structure; they have **not** been checked against every app release.

## Single tensors of a GGUF file

`Driver` readers and `av://...#tensor=NAME` fetch one tensor without the rest of the file. A commit made with checksum lists on
(`AV_BLOCKLISTS=on`, off by default) also stores a tensor index for `.gguf` files over 16 MiB, so the header with its
vocabulary is not parsed first. A stored index passes the same checks as the header.
