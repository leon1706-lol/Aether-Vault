# AI apps unchanged

`av fs mount ./models --repo . --ref main --layout huggingface` (or `comfyui`, `ollama`) shows a version the way the app
expects it, without a second copy. llama.cpp opens GGUF files from any mount. The layouts follow fixtures of each app's
folder structure; they have **not** been checked against every app release.
