"""The registry's side of workloads (AV Main): policy, issuers, bindings and profiles."""
import json
from pathlib import Path

import click

from av_cli import admin_http, driver_frame as host
from av_cli.core import ensure_repo, fail

from ... import area, contracts
from .access import driver_workload
from .group import _run, driver


def _registry(command: str, method: str, path: str, body: dict | None = None, missing: str = "Not found."):
    return admin_http.call(ensure_repo(), command, method, path, json_body=body, missing=missing)


def _ask(operation, request=None):
    return _run(operation, request, registry=_registry)


@driver.command("policy")
@click.argument("action", type=click.Choice(["show"]), default="show")
def driver_policy(action: str) -> None:
    """The company's rules for mounts of the registry (`av policy company set` changes them)."""
    data = _ask(area.DRIVER_POLICY)
    rules = data.get("policy")
    host.show(data, "driver policy show", [json.dumps(rules, indent=2) if rules else "No company rules for AV Driver."])


@driver_workload.group("issuer")
def workload_issuer() -> None:
    """Clusters whose service-account tokens the registry accepts."""


@workload_issuer.command("add")
@click.argument("name")
@click.option("--issuer", required=True, help="The cluster's issuer URL, as in its tokens.")
@click.option("--audience", default="aether-vault", show_default=True)
@click.option("--jwks-uri", help="Where its keys are. Default: found through the issuer.")
@click.option("--jwks-file", type=click.Path(exists=True, dir_okay=False), help="Its keys, for a cluster the registry cannot reach.")
def issuer_add(name, issuer, audience, jwks_uri, jwks_file) -> None:
    """Accept tokens of a cluster under NAME."""
    keys = None
    if jwks_file:
        try:
            keys = json.loads(Path(jwks_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            fail(None, "validation", f"cannot read {jwks_file}: {exc}")
    data = _ask(area.ADD_ISSUER, contracts.WorkloadIssuer(name, issuer, audience, jwks_uri, keys))
    host.show(data, "driver workload issuer add", [f"Added issuer {name}. Bind a service account: av driver workload bind --issuer {name} ..."])


@workload_issuer.command("list")
def issuer_list() -> None:
    """List the issuers."""
    data = _ask(area.LIST_ISSUERS)
    host.show(data, "driver workload issuer list",
          [f"{r['name']:<20} {r['issuer']}" for r in data["issuers"]] or ["There is no issuer."])


@workload_issuer.command("remove")
@click.argument("name")
def issuer_remove(name) -> None:
    """Remove an issuer and its bindings."""
    data = _ask(area.REMOVE_ISSUER, contracts.DriverNamed(name))
    host.show(data, "driver workload issuer remove", [f"Removed issuer {name}."])


@driver_workload.command("bind")
@click.option("--issuer", required=True)
@click.option("--namespace", required=True)
@click.option("--service-account", required=True)
@click.option("--project", "project_id", required=True, help="The project id it may read.")
@click.option("--cache-gb", type=click.FloatRange(min=0, min_open=True))
@click.option("--bandwidth-mbps", type=click.FloatRange(min=0, min_open=True))
def workload_bind(issuer, namespace, service_account, project_id, cache_gb, bandwidth_mbps) -> None:
    """Let a service account read one project."""
    limits = {k: v for k, v in (("cache_gb", cache_gb), ("bandwidth_mbps", bandwidth_mbps)) if v is not None}
    data = _ask(area.BIND_WORKLOAD, contracts.WorkloadBinding(issuer, namespace, service_account, project_id, limits or None))
    host.show(data, "driver workload bind", [f"{namespace}/{service_account} may read project {project_id} (binding {data['id']})."])


@driver_workload.command("bindings")
def workload_bindings() -> None:
    """List which service accounts may read what."""
    data = _ask(area.LIST_BINDINGS)
    host.show(data, "driver workload bindings",
          [f"{r['id']}  {r['issuer']}: {r['namespace']}/{r['service_account']} -> {r['project_id']}" for r in data["bindings"]]
          or ["There is no binding."])


@driver_workload.command("unbind")
@click.argument("binding_id")
def workload_unbind(binding_id) -> None:
    """End a binding and the credentials made from it."""
    data = _ask(area.UNBIND_WORKLOAD, contracts.DriverNamed(binding_id))
    host.show(data, "driver workload unbind", [f"Removed binding {binding_id}."])


@driver_workload.group("profile")
def workload_profile() -> None:
    """Named mount settings kept on the registry."""


@workload_profile.command("set")
@click.argument("name")
@click.option("--project", "project_id", required=True)
@click.option("--ref", "refs", multiple=True, required=True, help="A branch or tag it may mount; repeat for more.")
@click.option("--mode", type=click.Choice(["read-only", "overlay"]), default="read-only", show_default=True)
@click.option("--cache-gb", type=click.FloatRange(min=0, min_open=True))
@click.option("--bandwidth-mbps", type=click.FloatRange(min=0, min_open=True))
def profile_set(name, project_id, refs, mode, cache_gb, bandwidth_mbps) -> None:
    """Create or replace the profile NAME."""
    limits = {k: v for k, v in (("cache_gb", cache_gb), ("bandwidth_mbps", bandwidth_mbps)) if v is not None}
    data = _ask(area.SET_MOUNT_PROFILE, contracts.MountProfile(name, project_id, refs, mode, limits or None))
    host.show(data, "driver workload profile set", [f"Saved profile {name}."])


@workload_profile.command("list")
def profile_list() -> None:
    """List the profiles."""
    data = _ask(area.LIST_MOUNT_PROFILES)
    host.show(data, "driver workload profile list",
          [f"{r['name']:<20} {r['project_id']} {','.join(r['refs'])} {r['mode']}" for r in data["profiles"]] or ["There is no profile."])


@workload_profile.command("remove")
@click.argument("name")
def profile_remove(name) -> None:
    """Remove a profile."""
    data = _ask(area.REMOVE_MOUNT_PROFILE, contracts.DriverNamed(name))
    host.show(data, "driver workload profile remove", [f"Removed profile {name}."])
