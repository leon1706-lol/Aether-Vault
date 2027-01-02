"""av policy company: the rules in force in every project of a company."""
import json

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, repo=ensure_repo, command=command)


@click.group(name="company")
def company() -> None:
    """Rules every project must meet (Enterprise)."""


@company.command(name="show")
def company_show() -> None:
    """The rules in force."""
    data = _run(area.SHOW_COMPANY_RULES, contracts.Nothing(), "policy company show")
    output.finish("policy company show", data,
                  json.dumps(data["rules"], indent=2) if data["rules"] else "No company rules.")


@company.command(name="set")
@click.option("--require-review", is_flag=True)
@click.option("--require-canaries", is_flag=True)
@click.option("--require-signature", is_flag=True)
@click.option("--rule", "checks", multiple=True, metavar="METRIC OP VALUE",
              help='For example "val_loss < previous" or "accuracy >= 0.9".')
@click.option("--branch", "branches", multiple=True, help="Protected branches (default: main).")
@click.option("--driver-mode", "driver_modes", multiple=True,
              type=click.Choice(["read-only", "overlay", "commit", "writeback"]),
              help="AV Driver mounts may use these modes only.")
@click.option("--driver-signed-only", is_flag=True, help="AV Driver mounts signed commits only.")
@click.option("--driver-audit", is_flag=True, help="AV Driver reports mounts to the registry.")
@click.option("--driver-cache-gb", type=click.FloatRange(min=0, min_open=True))
@click.option("--driver-bandwidth-mbps", type=click.FloatRange(min=0, min_open=True))
@click.option("--migration", "migration_file", type=click.Path(exists=True, dir_okay=False),
              help="Rules for migrations (JSON): sources, targets, regions, max_bytes, verify and more.")
def company_set(require_review, require_canaries, require_signature, checks, branches, driver_modes, driver_signed_only,
                driver_audit, driver_cache_gb, driver_bandwidth_mbps, migration_file) -> None:
    """Replace the company rules."""
    request = contracts.SetCompanyRules(require_review, require_canaries, require_signature, checks, branches,
                                        driver_modes, driver_signed_only, driver_audit, driver_cache_gb,
                                        driver_bandwidth_mbps, migration_file)
    data = _run(area.SET_COMPANY_RULES, request, "policy company set")
    output.finish("policy company set", data, "Company rules saved. Projects can add to them, not loosen them.")


@company.command(name="test")
@click.argument("rules_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--plan", "plan_file", required=True, type=click.Path(exists=True, dir_okay=False),
              help="A migration plan (JSON).")
@click.option("--source", default="", help="Where the plan reads from.")
@click.option("--target", default="", help="The project it writes to.")
def company_test(rules_file: str, plan_file: str, source: str, target: str) -> None:
    """What new rules would say to a migration plan. Nothing is saved."""
    request = contracts.TestCompanyRules(rules_file, plan_file, source, target)
    data = _run(area.TEST_COMPANY_RULES, request, "policy company test")
    output.finish("policy company test", data, "\n".join(data["refusals"]) or "These rules allow the plan.")


@company.command(name="clear")
def company_clear() -> None:
    """Remove the company rules."""
    data = _run(area.CLEAR_COMPANY_RULES, contracts.Nothing(), "policy company clear")
    output.finish("policy company clear", data, "Company rules removed.")
