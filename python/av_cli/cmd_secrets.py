"""av secrets — keep the deployment's `.env` (API tokens, DB password, signing secrets) encrypted at rest. `seal`
writes `.env.sealed` under a key from $AV_SECRETS_KEY; `unseal` decrypts it for a start-up script; `status` says
which files hold secrets in plaintext. The key is never taken from the command line."""
import base64
import hashlib
import os
import re
import stat
from pathlib import Path

import click

from .core import current_output_mode, emit_json, fail

HEADER = "AV-SEALED-1"
ENV_KEY = "AV_SECRETS_KEY"
SENSITIVE = re.compile(r"^[ \t]*(?:export[ \t]+)?([A-Za-z0-9_]*(?:TOKEN|SECRET|PASSWORD|KEY|USERS)[A-Za-z0-9_]*)[ \t]*=[ \t]*\S", re.M)


def sensitive_keys(env_text: str) -> list[str]:
    """Names of the variables in a dotenv text that carry a non-empty secret-looking value."""
    return sorted(set(SENSITIVE.findall(env_text)))


def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError:  # pragma: no cover - cryptography ships in every supported install
        fail(None, "validation", "cryptography is not installed -- pip install 'aether-vault[sign]'.", command="secrets")
    raw = os.environ.get(ENV_KEY, "")
    if not raw:
        fail(None, "validation", f"set ${ENV_KEY} (a long random string) first; it is never read from the command line.",
             command="secrets")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest()))


def _emit(command: str, data: dict, message: str) -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        click.secho(message, fg="green")


@click.group()
def secrets() -> None:
    """Encrypt the deployment .env at rest (seal / unseal / status)."""


@secrets.command("seal")
@click.option("--env-file", default=".env", show_default=True, type=click.Path(dir_okay=False))
@click.option("--out", "out_path", default=".env.sealed", show_default=True, type=click.Path(dir_okay=False))
@click.option("--remove-plain", is_flag=True, help="Delete the plaintext --env-file after sealing it.")
def seal(env_file: str, out_path: str, remove_plain: bool) -> None:
    """Encrypt ENV_FILE into OUT under $AV_SECRETS_KEY."""
    source = Path(env_file)
    if not source.is_file():
        fail(None, "validation", f"{env_file} does not exist.", command="secrets seal")
    cipher = _fernet()
    raw = source.read_bytes()
    token = cipher.encrypt(raw).decode()
    target = Path(out_path)
    target.write_bytes(f"{HEADER}\n{token}\n".encode())
    os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
    if remove_plain:
        source.unlink()
    _emit("secrets seal", {"sealed": str(target), "plain_removed": remove_plain, "secrets": len(sensitive_keys(raw.decode("utf-8", "replace")))},
          f"[OK] Sealed {env_file} -> {out_path}" + (" (plaintext removed)" if remove_plain else ""))


@secrets.command("unseal")
@click.option("--in", "in_path", default=".env.sealed", show_default=True, type=click.Path(dir_okay=False))
@click.option("--out", "out_path", default=None, type=click.Path(dir_okay=False),
              help="Write the plaintext here (0600). Without it, nothing is written.")
@click.option("--stdout", "to_stdout", is_flag=True,
              help="Print the plaintext to stdout for a start-up pipe (human output mode only).")
def unseal(in_path: str, out_path: str | None, to_stdout: bool) -> None:
    """Decrypt a sealed env file; fails closed on a wrong key or an altered file."""
    source = Path(in_path)
    if not source.is_file():
        fail(None, "validation", f"{in_path} does not exist.", command="secrets unseal")
    lines = source.read_text(encoding="utf-8").splitlines()
    if len(lines) != 2 or lines[0] != HEADER:
        fail(None, "validation", f"{in_path} is not a sealed env file.", command="secrets unseal")
    cipher = _fernet()
    from cryptography.fernet import InvalidToken

    try:
        plain = cipher.decrypt(lines[1].encode())
    except InvalidToken:
        fail(None, "validation", "wrong key, or the sealed file was altered.", command="secrets unseal")
    if to_stdout:
        if current_output_mode() == "json":
            fail(None, "validation", "--stdout prints secrets and is refused in --output json mode.", command="secrets unseal")
        click.echo(plain.decode("utf-8"), nl=False)
        return
    if not out_path:
        fail(None, "validation", "pass --out PATH or --stdout.", command="secrets unseal")
    Path(out_path).write_bytes(plain)
    os.chmod(out_path, stat.S_IRUSR | stat.S_IWUSR)
    _emit("secrets unseal", {"written": out_path}, f"[OK] Wrote {out_path} (owner-only)")


@secrets.command("status")
@click.option("--env-file", default=".env", show_default=True, type=click.Path(dir_okay=False))
@click.option("--sealed", "sealed_path", default=".env.sealed", show_default=True, type=click.Path(dir_okay=False))
def status(env_file: str, sealed_path: str) -> None:
    """Report whether secrets sit in plaintext (exit 15 when they do)."""
    plain = Path(env_file)
    exposed = sensitive_keys(plain.read_text(encoding="utf-8", errors="replace")) if plain.is_file() else []
    result = {"plaintext_file": str(plain) if exposed else None, "exposed_variables": exposed,
              "sealed_file": str(sealed_path) if Path(sealed_path).is_file() else None}
    if current_output_mode() == "json":
        emit_json(None, "secrets status", data=result)
    elif exposed:
        click.secho(f"[WARN] {env_file} holds {len(exposed)} secret(s) in plaintext: {', '.join(exposed)}. "
                    "Run `av secrets seal --remove-plain`.", fg="yellow")
    else:
        click.secho("[OK] no plaintext secrets found.", fg="green")
    if exposed:
        raise SystemExit(15)
