# .devcontainer

A VS Code / Codespaces development container: Python 3.12, Node LTS, Docker-in-Docker, the editable install (`[dev,sci]`), the docs
requirements, elan for the Lean specs, and `core.hooksPath` set to `.githooks`. Open the folder in a container and run `av test --meta`
to check it. The Lean toolchain installs on first `av prove` from `formal/lean-toolchain`.
