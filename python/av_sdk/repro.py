"""`from av_sdk import repro` — call `repro.capture(path)` in training code to record RNG states
and numerics switches, `repro.restore(path)` (or `repro.restore_from_env()` under `av repro check`)
to put them back."""
from av_areas.runs.service.repro_state import capture, precision_facts, restore, restore_from_env

__all__ = ["capture", "precision_facts", "restore", "restore_from_env"]
