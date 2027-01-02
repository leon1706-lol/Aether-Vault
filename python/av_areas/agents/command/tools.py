"""av tools manifest: what an improver version's sandbox jobs may touch. Kept on this computer
(`.av/tool_manifests/<improver_id>.json`), enforced by `av sandbox run --improver`, optionally published."""
import json

import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail
from av_core.errors import EXIT_VALIDATION, AVError
from av_core.jobs import JobSpec, parse_mount

from .. import area, contracts


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def tools() -> None:
    """Per-improver-version tool permission manifests."""


@tools.group("manifest")
def tools_manifest() -> None:
    """writable paths, network policy, GPU access — enforced by `av sandbox run --improver`."""


@tools_manifest.command("show")
@click.argument("improver_id")
def manifest_show(improver_id: str) -> None:
    manifest = _run(area.SHOW_MANIFEST, contracts.OneImprover(improver_id))
    if output.finish("tools manifest show", manifest):
        return
    click.echo(json.dumps(manifest, indent=2))


@tools_manifest.command("set")
@click.argument("improver_id")
@click.option("--writable-path", "writable_paths", multiple=True,
              help="Glob a sandboxed job may write to (repeatable).")
@click.option("--network", type=click.Choice(["none", "bridge"]), default=None)
@click.option("--network-destination", "network_destinations", multiple=True,
              help="Declared (audit-only — see module docstring) network destination.")
@click.option("--gpu/--no-gpu", default=None)
@click.option("--publish", is_flag=True, default=False,
              help="Also publish this manifest to the registry as a durable version.")
def manifest_set(improver_id: str, writable_paths: tuple, network: str | None,
                 network_destinations: tuple, gpu: bool | None, publish: bool) -> None:
    done = _run(area.SET_MANIFEST, contracts.SetManifest(improver_id, writable_paths, network, network_destinations,
                                                         gpu, publish))
    if output.finish("tools manifest set", done):
        return
    published = done["published_id"]
    click.secho(f"Manifest for {improver_id} saved." + (f" Published ({published[:8]})." if published else ""),
                fg="green")


@tools_manifest.command("verify")
@click.argument("improver_id")
@click.argument("command", nargs=-1, required=True)
@click.option("--mount", "mounts_raw", multiple=True, help='"host:container[:ro|rw]" (repeatable).')
@click.option("--network", type=click.Choice(["none", "bridge"]), default="none")
@click.option("--gpu", is_flag=True, default=False)
def manifest_verify(improver_id: str, command: tuple, mounts_raw: tuple, network: str, gpu: bool) -> None:
    """Dry-run check: would `av sandbox run --improver IMPROVER_ID` be allowed to run
    COMMAND with these mounts/network/gpu? Touches nothing either way."""
    ensure_repo()
    try:
        mounts = [parse_mount(m) for m in mounts_raw]
    except AVError as refusal:
        fail(None, refusal.code, refusal.message)
    spec = JobSpec(job_id="verify-only", command=list(command), mounts=mounts, network=network, gpu=gpu)
    done = _run(area.VERIFY_MANIFEST, contracts.VerifyManifest(improver_id, spec))
    if output.finish("tools manifest verify", done):
        return
    click.secho(f"{'ALLOWED' if done['allowed'] else 'DENIED'}: {done['reason']}",
                fg="green" if done["allowed"] else "red")
    if not done["allowed"]:
        raise SystemExit(EXIT_VALIDATION)
