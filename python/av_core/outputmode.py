"""Whether this process prints for people or for programs: set once by the root command, read for progress lines."""
_OUTPUT_MODE = "text"


def set_output_mode(mode: str) -> None:
    """Called once by the root group; process-lifetime output selection."""
    global _OUTPUT_MODE
    _OUTPUT_MODE = mode if mode in ("text", "json") else "text"


def current_output_mode() -> str:
    return _OUTPUT_MODE
