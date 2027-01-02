"""Which agent may open which mount, and the workloads of this computer."""
import click

from av_cli import driver_frame as host
from av_cli.core import EditionGroup

from ... import area, contracts
from .group import _run, driver


@driver.group("agent")
def driver_agent() -> None:
    """Agents that may use mounts, each with its own token."""


@driver_agent.command("create")
@click.argument("name")
@click.option("--expires-days", type=click.FloatRange(min=0, min_open=True), help="The token stops working after this many days.")
@click.option("--improver", help="An improver version (av improver): writable mounts only where its tool manifest allows.")
def agent_create(name: str, expires_days, improver) -> None:
    """Make an agent NAME. Its token is shown once; the agent sends it in AV_AGENT_TOKEN."""
    data = _run(area.CREATE_DRIVER_AGENT, contracts.NewAgent(name, expires_days, improver))
    host.show(data, "driver agent create",
          [f"Token for {name}, shown only now:", data["token"], "Give it to the agent as AV_AGENT_TOKEN. It may do nothing until a rule allows it:",
           f"  av driver access allow {name} --mount NAME --mode read-only"])


@driver_agent.command("list")
def agent_list() -> None:
    """List the agents."""
    data = _run(area.DRIVER_AGENTS)
    host.show(data, "driver agent list",
          [f"{r['name']:<24} {'expired' if r['expired'] else 'active'}" for r in data["agents"]] or ["There is no agent."])


@driver_agent.command("revoke")
@click.argument("name")
def agent_revoke(name: str) -> None:
    """End the agent's token and remove its rules."""
    data = _run(area.REVOKE_DRIVER_AGENT, contracts.DriverNamed(name))
    host.show(data, "driver agent revoke", [f"Revoked {name}."])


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
    rule = _run(area.SET_DRIVER_RULE, contracts.AccessRule(agent, mount, True, mode))
    host.show(rule, "driver access allow", [_rule_line(rule)])


@driver_access.command("deny")
@_rule_options
def access_deny(agent: str, mount: str, mode) -> None:
    """Keep AGENT away from a mount."""
    rule = _run(area.SET_DRIVER_RULE, contracts.AccessRule(agent, mount, False, mode))
    host.show(rule, "driver access deny", [_rule_line(rule)])


@driver_access.command("list")
def access_list() -> None:
    """List the rules."""
    data = _run(area.DRIVER_RULES)
    host.show(data, "driver access list", [_rule_line(r) for r in data["rules"]] or ["No rule is set: agents may do nothing."])


@driver.group("workload", cls=EditionGroup, edition_key="driver workload")
def driver_workload() -> None:
    """Named workloads and their limits; a mount with --workload NAME takes them."""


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
    row = _run(area.REGISTER_WORKLOAD, contracts.WorkloadLimits(name, bandwidth_mbps, cache_gb, pattern))
    host.show(row, "driver workload register", [_workload_line(row)])


@driver_workload.command("list")
def workload_list() -> None:
    """List the workloads."""
    data = _run(area.LIST_WORKLOADS)
    host.show(data, "driver workload list", [_workload_line(r) for r in data["workloads"]] or ["No workload is registered."])


@driver_workload.command("limits")
@click.argument("name")
@_limit_options
def workload_limits(name: str, bandwidth_mbps, cache_gb, pattern) -> None:
    """Show the limits of NAME, or change the ones given (0 removes one)."""
    if bandwidth_mbps is None and cache_gb is None and pattern is None:
        row = _run(area.SHOW_WORKLOAD, contracts.DriverNamed(name))
    else:
        row = _run(area.SET_WORKLOAD_LIMITS, contracts.WorkloadLimits(name, bandwidth_mbps, cache_gb, pattern))
    host.show(row, "driver workload limits", [_workload_line(row)])


@driver_workload.command("train")
@click.argument("name")
@click.option("--pattern", type=click.Choice(["sequential", "shard", "random"]), required=True, help="How training reads.")
@click.option("--mount", "target", help="Also tell this running mount.")
@click.option("--seed", type=click.IntRange(min=0), help="The shuffle seed, for the PyTorch prefetch sampler.")
@click.option("--shards", help="Which files are shards, like 'data/*.tar' (default: files beside each other with one suffix).")
def workload_train(name: str, pattern: str, target, seed, shards) -> None:
    """Say how the workload NAME reads while training, so the right parts are fetched ahead."""
    row = _run(area.TRAIN_WORKLOAD, contracts.WorkloadTraining(name, pattern, target, seed, shards))
    lines = [_workload_line(row)]
    if target:
        lines.append(f"The mount {target} fetches ahead that way now.")
    host.show(row, "driver workload train", lines)


@driver_workload.command("remove")
@click.argument("name")
def workload_remove(name: str) -> None:
    """Remove the workload NAME."""
    data = _run(area.REMOVE_WORKLOAD, contracts.DriverNamed(name))
    host.show(data, "driver workload remove", [f"Removed {name}."])
