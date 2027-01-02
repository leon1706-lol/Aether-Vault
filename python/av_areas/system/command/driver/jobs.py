"""Sealed jobs: `av driver job`."""
import click

from av_cli import driver_frame as host, output
from av_cli.core import fail

from .group import _with_repository, driver


@driver.group("job")
def job() -> None:
    """Sealed job inputs: pin the exact files, run against them, and check afterwards what was read."""


@job.command("seal")
@click.option("--repo", required=True, help="A local folder or remote://NAME.")
@click.option("--ref", required=True)
@click.option("-o", "--out", required=True, type=click.Path(dir_okay=False), help="The job file to write.")
@click.option("--days", type=float, default=30, show_default=True, help="The job expires after this long.")
def job_seal(repo, ref, out, days) -> None:
    """Pin a version, download and verify its files, protect them, and write the job file."""
    api = host.require_driver()
    data = _with_repository(repo, lambda repository, scope: api.job_seal(repository, scope, ref, repo, out, days))
    host.show(data, "driver job seal", [f"Sealed {data['commit'][:12]}: {data['files']} files, {data['bytes']} bytes, job {data['job']}.",
                                    f"Wrote {data['path']}" + ("" if data["signed"] else
                                    " (unsigned: create a key with av registry keygen to make changes detectable elsewhere)")])


@job.command("run")
@click.argument("bundle", type=click.Path(dir_okay=False))
@click.argument("command", nargs=-1, required=True, type=click.UNPROCESSED)
@click.option("--repo", help="Where to read from, when it is not where the job was sealed.")
@click.option("--at", type=click.Path(file_okay=False), help="Mount folder. Default: a folder of the Driver's own.")
@click.option("--require-signed", is_flag=True)
@click.option("--signer", metavar="PUBLIC_KEY", help="Run only a job signed with this key.")
def job_run(bundle, command, repo, at, require_signed, signer) -> None:
    """Run COMMAND against exactly the sealed files: av driver job run job.json -- python train.py {mount}"""
    from ...sdk.driver import driver_repo

    api = host.require_driver()
    source = host.guard(lambda: api.job_source(bundle, repo))
    resolved = (lambda: driver_repo.remote_spec(source, None)) if "://" in source else None
    data = _with_repository(source, lambda repository, _: api.job_run(bundle, list(command), repository, at, require_signed, signer,
                                                                     repo, resolved))
    if not output.finish("driver job run", data):
        click.echo(f"Job {data['job']} ended with exit code {data['exit_code']}. Receipt: {data['receipt']}", err=True)
    if data["exit_code"]:
        raise SystemExit(data["exit_code"])


@job.command("verify")
@click.argument("bundle", type=click.Path(dir_okay=False))
@click.option("--repo", help="Also check the version against this repository.")
@click.option("--require-signed", is_flag=True)
@click.option("--signer", metavar="PUBLIC_KEY")
def job_verify(bundle, repo, require_signed, signer) -> None:
    """Check the job file and the receipt beside it."""
    api = host.require_driver()
    if repo:
        data = _with_repository(repo, lambda repository, _: api.job_verify(bundle, repository, require_signed, signer))
    else:
        data = host.guard(lambda: api.job_verify(bundle, None, require_signed, signer))
    if not data["ok"]:
        fail(None, "integrity_failed", "; ".join(data["problems"]))
    read = "not run here yet" if data["files_read"] is None else f"{data['files_read']} of {data['files']} files read"
    host.show(data, "driver job verify", [f"Job {data['job']}: in order, {read}, " + ("signed." if data["signed"] else "unsigned.")])


@job.command("release")
@click.argument("bundle", type=click.Path(dir_okay=False))
def job_release(bundle) -> None:
    """Free the protected space. A released job cannot run again."""
    api = host.require_driver()
    data = host.guard(lambda: api.job_release(bundle))
    host.show(data, "driver job release", [f"Released job {data['job']}."])
