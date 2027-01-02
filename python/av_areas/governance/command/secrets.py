"""av secrets: keep the deployment's `.env` (API tokens, database password, signing secrets) encrypted at rest.
`seal` writes `.env.sealed` under a key from $AV_SECRETS_KEY; `unseal` decrypts it for a start-up script; `status`
says which files hold secrets in plaintext."""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, emit_json, fail

from .. import area, contracts
from ..service.secrets import ENV_KEY, HEADER, SENSITIVE, sensitive_keys  # noqa: F401 - the 1.16 names


@click.group()
def secrets() -> None:
    """Encrypt the deployment .env at rest (seal / unseal / status)."""


@secrets.command("seal")
@click.option("--env-file", default=".env", show_default=True, type=click.Path(dir_okay=False))
@click.option("--out", "out_path", default=".env.sealed", show_default=True, type=click.Path(dir_okay=False))
@click.option("--remove-plain", is_flag=True, help="Delete the plaintext --env-file after sealing it.")
def seal(env_file: str, out_path: str, remove_plain: bool) -> None:
    """Encrypt ENV_FILE into OUT under $AV_SECRETS_KEY."""
    sealed = frame.run(area.SEAL_ENV, contracts.SealEnv(env_file, out_path, remove_plain))
    if not output.finish("secrets seal", sealed):
        click.secho(f"[OK] Sealed {env_file} -> {out_path}" + (" (plaintext removed)" if remove_plain else ""), fg="green")


@secrets.command("unseal")
@click.option("--in", "in_path", default=".env.sealed", show_default=True, type=click.Path(dir_okay=False))
@click.option("--out", "out_path", default=None, type=click.Path(dir_okay=False),
              help="Write the plaintext here (0600). Without it, nothing is written.")
@click.option("--stdout", "to_stdout", is_flag=True,
              help="Print the plaintext to stdout for a start-up pipe (human output mode only).")
def unseal(in_path: str, out_path: str | None, to_stdout: bool) -> None:
    """Decrypt a sealed env file; fails closed on a wrong key or an altered file."""
    done = frame.run(area.UNSEAL_ENV, contracts.UnsealEnv(in_path, out_path, to_stdout))
    if to_stdout:
        if current_output_mode() == "json":
            fail(None, "validation", "--stdout prints secrets and is refused in --output json mode.", command="secrets unseal")
        click.echo(done["plain"].decode("utf-8"), nl=False)
        return
    if not output.finish("secrets unseal", done):
        click.secho(f"[OK] Wrote {out_path} (owner-only)", fg="green")


@secrets.command("status")
@click.option("--env-file", default=".env", show_default=True, type=click.Path(dir_okay=False))
@click.option("--sealed", "sealed_path", default=".env.sealed", show_default=True, type=click.Path(dir_okay=False))
def status(env_file: str, sealed_path: str) -> None:
    """Report whether secrets sit in plaintext (exit 15 when they do)."""
    result = frame.run(area.SECRETS_STATE, contracts.SecretsState(env_file, sealed_path))
    exposed = result["exposed_variables"]
    if current_output_mode() == "json":
        emit_json(None, "secrets status", data=result)
    elif exposed:
        click.secho(f"[WARN] {env_file} holds {len(exposed)} secret(s) in plaintext: {', '.join(exposed)}. "
                    "Run `av secrets seal --remove-plain`.", fg="yellow")
    else:
        click.secho("[OK] no plaintext secrets found.", fg="green")
    if exposed:
        raise SystemExit(15)
