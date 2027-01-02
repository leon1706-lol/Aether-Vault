"""Which agent may open which mount, and the workloads of this computer."""
import click

from av_cli import driver_frame as host
from av_cli.core import EditionGroup

from .group import driver


@driver.group("agent")
def driver_agent() -> None:
    """Agents that may use mounts, each with its own token."""


def _access():
    from av_driver.security import access

    return access


@driver_agent.command("create")
@click.argument("name")
@click.option("--expires-days", type=click.FloatRange(min=0, min_open=True), help="The token stops working after this many days.")
@click.option("--improver", help="An improver version (av improver): writable mounts only where its tool manifest allows.")
def agent_create(name: str, expires_days, improver) -> None:
    """Make an agent NAME. Its token is shown once; the agent sends it in AV_AGENT_TOKEN."""
    host.require_driver()
    data = host.guard(lambda: _access().create(name, expires_days, improver))
    host.show(data, "driver agent create",
          [f"Token for {name}, shown only now:", data["token"], "Give it to the agent as AV_AGENT_TOKEN. It may do nothing until a rule allows it:",
           f"  av driver access allow {name} --mount NAME --mode read-only"])


@driver_agent.command("list")
def agent_list() -> None:
    """List the agents."""
    host.require_driver()
    rows = host.guard(_access().listing)
    host.show({"agents": rows}, "driver agent list",
          [f"{r['name']:<24} {'expired' if r['expired'] else 'active'}" for r in rows] or ["There is no agent."])


@driver_agent.command("revoke")
@click.argument("name")
def agent_revoke(name: str) -> None:
    """End the agent's token and remove its rules."""
    host.require_driver()
    host.guard(lambda: _access().revoke(name))
    host.show({"name": name}, "driver agent revoke", [f"Revoked {name}."])


@driver.group("access")
def driver_access() -> None:
    """What each agent may do. Nothing is allowed until a rule says so; a deny wins."""


def _rule_line(rule: dict) -> str:
    return f"{'allow' if rule['allow'] else 'deny ':<5} {rule['agent']:<20} {rule['mount']:<30} {rule['mode'] or 'every mode'}"


def _rule_options(command):
    command = click.option("--mode", type=click.Choice(["read-only", "overlay", "commit"]),
                           help="Allow up to this; deny from this on. Default: everything.")(command)
    command = click.option("--mount", required=True, help="A mount's name, label (team=vision), path, av:// address or a pattern.")(command)
    return click.argument("agent")(command)


@driver_access.command("allow")
@_rule_options
def access_allow(agent: str, mount: str, mode) -> None:
    """Let AGENT use a mount."""
    host.require_driver()
    rule = host.guard(lambda: _access().set_rule(agent, mount, True, mode))
    host.show(rule, "driver access allow", [_rule_line(rule)])


@driver_access.command("deny")
@_rule_options
def access_deny(agent: str, mount: str, mode) -> None:
    """Keep AGENT away from a mount."""
    host.require_driver()
    rule = host.guard(lambda: _access().set_rule(agent, mount, False, mode))
    host.show(rule, "driver access deny", [_rule_line(rule)])


@driver_access.command("list")
def access_list() -> None:
    """List the rules."""
    host.require_driver()
    rows = host.guard(_access().rules)
    host.show({"rules": rows}, "driver access list", [_rule_line(r) for r in rows] or ["No rule is set: agents may do nothing."])


@driver.group("workload", cls=EditionGroup, edition_key="driver workload")
def driver_workload() -> None:
    """Named workloads and their limits; a mount with --workload NAME takes them."""


def _workloads():
    host.require_driver()
    from av_driver.core import workloads

    return workloads


def _workload_line(row: dict) -> str:
    limits = [f"{row['bandwidth_mbps']} Mbit/s" if "bandwidth_mbps" in row else "",
              f"cache {row['cache_gb']} GiB" if "cache_gb" in row else "", row.get("pattern", ""),
              f"shards {row['shards']}" if "shards" in row else "", f"seed {row['seed']}" if "seed" in row else ""]
    return f"{row['name']:<24} " + (", ".join(part for part in limits if part) or "no limits")


def _limit_options(command):
    command = click.option("--pattern", type=click.Choice(["sequential", "shard", "random"]), help="How it reads.")(command)
    command = click.option("--cache-gb", type=float, help="Most it may keep in the cache, in GiB.")(command)
    return click.option("--bandwidth-mbps", type=float, help="Most it may download, in Mbit/s.")(command)


@driver_workload.command("register")
@click.argument("name")
@_limit_options
def workload_register(name: str, bandwidth_mbps, cache_gb, pattern) -> None:
    """Add the workload NAME, or replace its limits."""
    row = host.guard(lambda: _workloads().register(name, bandwidth_mbps=bandwidth_mbps, cache_gb=cache_gb, pattern=pattern))
    host.show(row, "driver workload register", [_workload_line(row)])


@driver_workload.command("list")
def workload_list() -> None:
    """List the workloads."""
    rows = host.guard(_workloads().listing)
    host.show({"workloads": rows}, "driver workload list", [_workload_line(r) for r in rows] or ["No workload is registered."])


@driver_workload.command("limits")
@click.argument("name")
@_limit_options
def workload_limits(name: str, bandwidth_mbps, cache_gb, pattern) -> None:
    """Show the limits of NAME, or change the ones given (0 removes one)."""
    if bandwidth_mbps is None and cache_gb is None and pattern is None:
        row = host.guard(lambda: _workloads().get(name))
    else:
        row = host.guard(lambda: _workloads().set_limits(name, bandwidth_mbps=bandwidth_mbps, cache_gb=cache_gb, pattern=pattern))
    host.show(row, "driver workload limits", [_workload_line(row)])


@driver_workload.command("train")
@click.argument("name")
@click.option("--pattern", type=click.Choice(["sequential", "shard", "random"]), required=True, help="How training reads.")
@click.option("--mount", "target", help="Also tell this running mount.")
@click.option("--seed", type=click.IntRange(min=0), help="The shuffle seed, for the PyTorch prefetch sampler.")
@click.option("--shards", help="Which files are shards, like 'data/*.tar' (default: files beside each other with one suffix).")
def workload_train(name: str, pattern: str, target, seed, shards) -> None:
    """Say how the workload NAME reads while training, so the right parts are fetched ahead."""
    workloads = _workloads()
    limits = {"pattern": pattern, "seed": seed, "shards": shards}

    def save() -> dict:
        if name not in workloads.load():
            return workloads.register(name, **limits)
        current = workloads.get(name)
        current.pop("name")
        return workloads.register(name, **{**current, **{k: v for k, v in limits.items() if v is not None}})

    row = host.guard(save)
    lines = [_workload_line(row)]
    if target:
        api = host.require_driver()
        host.guard(lambda: api.hint(target, pattern, shards))
        lines.append(f"The mount {target} fetches ahead that way now.")
    host.show(row, "driver workload train", lines)


@driver_workload.command("remove")
@click.argument("name")
def workload_remove(name: str) -> None:
    """Remove the workload NAME."""
    host.guard(lambda: _workloads().remove(name))
    host.show({"name": name}, "driver workload remove", [f"Removed {name}."])
