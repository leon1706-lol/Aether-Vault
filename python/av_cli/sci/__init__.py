"""Scientific-data readers and numeric comparison behind `av inspect`, `av diff --content`,
`av units` and the research heads (V1.8.0). Everything here imports numpy and the format
libraries lazily; a missing optional package raises `MissingExtra` with the pip extra to
install (see AGENTS.md: one extra per head, `sci` for the shared reader stack)."""
