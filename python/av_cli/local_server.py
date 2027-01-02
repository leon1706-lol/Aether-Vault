"""The registry server on this computer, as far as its access token goes: `.env` beside the compose file, and the
container that has to restart. Shared by `av auth` and `av init`."""
from pathlib import Path

import click

from av_areas.accounts import area as accounts
from av_areas.accounts import contracts
from av_core.outputmode import current_output_mode

from . import frame
from . import main as _root



def _restart_server_for_token_change(repo_root: Path | None) -> bool:
    """Best-effort restart of the running server after `.env`'s AV_API_TOKEN changes, so
    the new value takes effect immediately. Returns False if Docker isn't reachable or the
    restart fails -- `write_env_token` has already succeeded, so this is never data loss."""
    from av_cli import docker_runtime

    # A JSON-mode caller must never get plain text leaked ahead of its emit_json envelope.
    json_mode = current_output_mode() == "json"
    if docker_runtime.check_docker_running() != docker_runtime.DockerCheckResult.RUNNING:
        if not json_mode:
            click.secho(
                "Docker isn't running — saved, but it'll take effect next time the server starts.",
                fg="yellow",
            )
        return False
    compose_file, _ = docker_runtime.resolve_compose_file(_root._find_source_root())
    # v1.2.2 engine topology: one container (aether-vault-engine) runs the registry
    # AND the webui; restarting it restarts both subservices together.
    if not docker_runtime.restart_service(compose_file, "aether-vault-engine"):
        if not json_mode:
            click.secho(
                "Saved, but restarting the server automatically failed — restart it manually "
                "(`docker compose up -d aether-vault-engine`) for the change to take effect.",
                fg="yellow",
            )
        return False
    return True


class LocalServer:
    """The server on this computer: its `.env` file beside the compose file, and its container."""

    def _compose(self) -> Path:
        from av_cli import docker_runtime

        return docker_runtime.resolve_compose_file(_root._find_source_root())[0]

    def read(self, key: str) -> str | None:
        from av_cli import docker_runtime

        return docker_runtime.read_env_token(self._compose(), key=key)

    def write(self, value: str | None, key: str) -> None:
        from av_cli import docker_runtime

        docker_runtime.write_env_token(self._compose(), value, key=key)

    def restart(self) -> None:
        _restart_server_for_token_change(None)


def generate_and_apply_token(repo_root: Path, token: str | None = None) -> str:
    """Generates (if not given) and applies a token: writes it to .env, saves it to this
    repo's config, and restarts the running server. Shared by `av auth set-token` and
    `av init`'s "Generate a new token" choice."""
    return frame.run(accounts.SET_TOKEN, contracts.SetToken(token), root=repo_root, command="auth set-token",
                     server=LocalServer())["token"]
