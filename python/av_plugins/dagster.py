"""Dagster: an IO manager for assets that write files. An asset returns the path or paths it wrote; they are committed
under the run's id, and the next asset gets the same paths.

    defs = Definitions(assets=[...], resources={"io_manager": AetherVaultIOManager(repo="/work/project")})
"""
import json
from pathlib import Path

from ._shared import commit_outputs, missing, require_main, resolve_repo_root

try:
    from dagster import ConfigurableIOManager
except ImportError as exc:
    raise missing("AetherVaultIOManager", "Dagster", "dagster") from exc


class AetherVaultIOManager(ConfigurableIOManager):
    repo: str

    def _record(self, context) -> Path:
        key = "__".join(context.asset_key.path if context.has_asset_key else (context.step_key, context.name))
        return resolve_repo_root(Path(self.repo)) / ".av" / "dagster" / f"{key}.json"

    def handle_output(self, context, obj) -> None:
        require_main("AetherVaultIOManager")
        paths = [] if obj is None else [str(obj)] if isinstance(obj, (str, Path)) else [str(p) for p in obj]
        record = self._record(context)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_bytes(json.dumps(obj if obj is None or isinstance(obj, list) else str(obj),
                                      default=str).encode("utf-8"))
        if paths:
            done = commit_outputs(paths, f"asset {record.stem}", repo=self.repo, tags=("dagster",), run_id=context.run_id)
            if done:
                context.add_output_metadata({"aether_vault_commit": done})

    def load_input(self, context):
        return json.loads(self._record(context.upstream_output).read_text(encoding="utf-8"))
