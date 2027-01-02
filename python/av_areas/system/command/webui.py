"""av webui: the dashboard in the browser."""
import click

from av_cli import docker_runtime  # noqa: F401 - connects the terminal to the service's messages
from av_cli import frame
from av_cli import main as _root

from .. import area, contracts


@click.command("webui")
@click.option(
    "--rebuild", is_flag=True, default=False,
    help="Force a fresh Docker image build even if the container is already running.",
)
def webui_cmd(rebuild: bool) -> None:
    """Start the Aether-Vault Web UI dashboard and open it in the browser.

    \b
    1. Checks that Docker is running
    2. Starts the aether-vault-engine container (+ deps) via docker-compose
    3. Waits for the UI to become ready
    4. Opens http://localhost:3000 in the default browser

    If the container is already running and healthy, this skips straight to opening the
    browser instead of re-running compose (use --rebuild to force a fresh image build after
    changing webui source code).
    """
    result = frame.run(area.OPEN_WEBUI, contracts.OpenWebui(rebuild),
                       source_root=lambda: _root._find_source_root())
    if result["success"]:
        suffix = (
            "" if result["already_running"]
            else "\n   (Use `av webui --rebuild` if you changed webui source and need a fresh image.)"
        )
        click.secho(
            f"\n[OK] Aether-Vault Web UI is running at {result['backend_url']}\n"
            "   Press Ctrl+C or run 'docker compose down' to stop." + suffix,
            fg="green",
            bold=True,
        )
