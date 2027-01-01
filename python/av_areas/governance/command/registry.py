"""av registry: archive a registry and restore it, and the keys that sign and attest commits. Every object is
hashed again on the way, so an archive checks itself; a signature is tamper evidence, not a trust network."""
import json

import click

from av_core.errors import EXIT_VALIDATION

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo

from .. import area, contracts


def ctx_exit(code):
    """Module-local exit helper."""
    raise SystemExit(code)


def _hooks() -> dict:
    """What a long transfer shows in a terminal; in JSON mode an agent gets one clean envelope and nothing else."""
    if current_output_mode() == "json":
        return {}
    return {"progress": lambda items, label: click.progressbar(items, label=label),
            "note": lambda text, color: click.secho(text, fg=color)}


@click.group()
def registry() -> None:
    """Registry-level operations: backup export/restore and commit attestation keys."""


@registry.command()
@click.argument("out_dir")
@click.option("--project", "project_id", default=None, help="Scope to one project.")
@click.option("--resume/--no-resume", default=True, show_default=True,
              help="Skip network I/O for objects/commits/refs a previous run into the "
                   "same OUT_DIR already completed (tracked in OUT_DIR/.export-state.json). "
                   "--no-resume forces a full pass regardless of prior state.")
@click.option("--sign-key", default=None, type=click.Path(dir_okay=False),
              help="ed25519 PEM key that signs manifest.json. Defaults to $AV_AUDIT_SIGNING_KEY_PATH; unsigned when absent.")
def export(out_dir: str, project_id: str | None, resume: bool, sign_key: str | None) -> None:
    """Export commits+refs+runs+objects from the configured registry into OUT_DIR."""
    summary = frame.run(area.EXPORT_ARCHIVE, contracts.ExportArchive(out_dir, project_id, resume, sign_key),
                        repo=ensure_repo, **_hooks())
    if output.finish("registry export", summary):
        return
    failed = summary["objects_failed"]
    click.secho(f"Exported to {summary['dir']}: "
                f"{summary['commits']} commits, {summary['refs']} refs, "
                f"{summary['runs']} runs, {summary['objects_ok']} objects"
                + (f", {failed} FAILED" if failed else ""), fg="green")


@registry.command()
@click.argument("archive_dir")
@click.option("--resume/--no-resume", default=True, show_default=True,
              help="Skip network I/O for objects/commits/refs a previous run against "
                   "this ARCHIVE_DIR already completed successfully (tracked in "
                   "ARCHIVE_DIR/.restore-state.json). --no-resume re-attempts everything — safe "
                   "either way since every write here is already idempotent (409/200 on "
                   "duplicate), just not free.")
@click.option("--allow-unsigned", is_flag=True,
              help="Restore an archive whose manifest.sig is missing or invalid (default: refuse).")
@click.option("--trusted-key", default=None,
              help="Hex ed25519 public key the manifest must be signed by (default: any valid signature).")
def restore(archive_dir: str, resume: bool, allow_unsigned: bool, trusted_key: str | None) -> None:
    """Re-ingest an `av registry export` archive into the configured registry. Ordering
    mirrors the push path (objects → commits → refs), and every object shard is hash-
    re-verified BEFORE upload, so a corrupted archive fails loudly instead of poisoning
    the registry."""
    summary = frame.run(area.RESTORE_ARCHIVE, contracts.RestoreArchive(archive_dir, resume, allow_unsigned, trusted_key),
                        repo=ensure_repo, **_hooks())
    if output.finish("registry restore", summary):
        return
    if summary["failed"]:
        click.secho(f"Restore INCOMPLETE: {summary}", fg="red")
        ctx_exit(EXIT_VALIDATION)
    click.secho(f"Restored: {summary}", fg="green")


@registry.command("keygen")
def keygen() -> None:
    """Generate an ed25519 signing keypair under .av/keys/. Commits are then auto-signed
    at commit time and validated by `av verify <hash>` — tamper evidence, not a trust
    network (SECURITY.md). Requires the [sign] extra."""
    made = frame.run(area.KEYGEN, contracts.Nothing(), repo=ensure_repo)
    if output.finish("registry keygen", made):
        return
    click.secho("ed25519 signing keypair generated.", fg="green")
    click.secho(f"  private: {made['private_key']} (0600)", fg="cyan")
    click.secho(f"  public:  {made['public_key']}", fg="cyan")
    click.secho("Commits are now signed automatically; verify with `av verify <hash>`.",
                fg="cyan")


@registry.group("keys")
def keys_group() -> None:
    """Signing-key management — list, fingerprint, rotate. Tamper evidence, not a PKI:
    none of these bind a key to an identity, they only manage what this repo signs with."""


@keys_group.command("list")
def keys_list() -> None:
    """List every signing key this repo knows about (active + archived from past
    rotations). Tamper evidence, not PKI/identity binding — see `av registry keys --help`."""
    found = frame.run(area.LIST_KEYS, contracts.Nothing(), repo=ensure_repo)
    if output.finish("registry keys list", found):
        return
    if not found["keys"]:
        click.secho("No signing keys — run `av registry keygen` first.", fg="yellow")
        return
    for e in found["keys"]:
        state = "active" if e["active"] else "archived"
        click.echo(f"  [{state}] {e['fingerprint']}  (created {e['created_at']})")


@keys_group.command("fingerprint")
def keys_fingerprint() -> None:
    """Print just this repo's active-key fingerprint (scriptable). Tamper evidence, not
    PKI/identity binding — see `av registry keys --help`."""
    found = frame.run(area.KEY_FINGERPRINT, contracts.Nothing(), repo=ensure_repo)
    if output.finish("registry keys fingerprint", found):
        return
    click.echo(found["fingerprint"])


@keys_group.command("rotate")
@click.option("--yes", "-y", is_flag=True, default=False, help="Skip the confirmation prompt.")
def keys_rotate(yes: bool) -> None:
    """Archive the current signing key and generate a fresh one. Tamper evidence, not
    PKI/identity binding: old commits keep verifying (their signature embeds the old
    public key); the archived private key is never deleted."""
    def confirm(old: str | None) -> bool:
        label = f"key {old}" if old else "the current key"
        return click.confirm(f"Archive {label} and generate a new signing key?", default=False)

    ask = None if yes or current_output_mode() == "json" else confirm
    done = frame.run(area.ROTATE_KEY, contracts.Nothing(), repo=ensure_repo, confirm=ask)
    if done.get("aborted"):
        click.secho("Aborted — nothing rotated.", fg="yellow")
        return
    if output.finish("registry keys rotate", done):
        return
    click.secho(f"Rotated: {done['archived_fingerprint'] or '(none)'} → {done['new_fingerprint']}", fg="green")
    click.secho("Old commits still verify (their signature embeds the old public key); "
                "new commits sign with the new key.", fg="cyan")


@registry.command("export-signature")
@click.argument("commit_hash")
@click.option("--out", "out_path", default=None, type=click.Path(dir_okay=False),
              help="Write to this file instead of stdout.")
def export_signature(commit_hash: str, out_path: str | None) -> None:
    """Export COMMIT_HASH's signature as a standalone record for external audit, verified
    elsewhere with `av registry verify <hash> --signature FILE` with no repo access needed.
    Tamper evidence, not PKI/identity binding: proves the record matches what was signed,
    not who signed it."""
    blob = frame.run(area.EXPORT_SIGNATURE, contracts.ExportSignature(commit_hash, out_path), repo=ensure_repo)
    if out_path:
        if not output.finish("registry export-signature", blob):
            click.secho(f"Wrote signature record to {out_path}", fg="green")
        return
    if output.finish("registry export-signature", blob):
        return
    click.echo(json.dumps(blob, indent=2, sort_keys=True))


@registry.command()
@click.argument("commit_hash")
def attest(commit_hash: str) -> None:
    """Attach an HMAC attestation tag to COMMIT_HASH (key required)."""
    done = frame.run(area.ATTEST, contracts.OneCommit(commit_hash), repo=ensure_repo)
    if output.finish("registry attest", done):
        return
    click.secho(f"Attestation signature {done['signature'][:16]}… recorded via metadata commit.", fg="green")


@registry.command()
@click.argument("commit_hash")
@click.option("--signature", "signature_file", default=None, type=click.Path(exists=True, dir_okay=False),
              help="v1.2.5: verify against a detached signature record (from "
                   "`av registry export-signature`) instead of the commit's own embedded "
                   "signature — for auditing a commit without this repo's config.")
def verify(commit_hash: str, signature_file: str | None) -> None:
    """Verify COMMIT_HASH: an ed25519 commit signature when present, else a legacy HMAC
    attestation tag, else UNSIGNED (exit 0 -- unsigned commits are valid). Tamper evidence,
    not PKI/identity binding — proves the payload wasn't modified, not who signed it. See
    SECURITY.md."""
    notes: list[str] = []
    data = frame.run(area.VERIFY_COMMIT, contracts.VerifyCommit(commit_hash, signature_file), repo=ensure_repo,
                     note=notes.append)
    if output.finish("registry verify", data):
        return
    if data["scheme"] in ("ed25519", "ed25519-detached"):
        _print_signature_check(data, notes)
    elif data.get("reason") == "unsigned":
        click.secho("UNSIGNED — no commit signature and no attestation key here.", fg="yellow")
    else:
        click.secho("VERIFIED" if data["verified"] else "NO MATCHING ATTESTATION",
                    fg="green" if data["verified"] else "red")


def _print_signature_check(data: dict, notes: list[str]) -> None:
    if not data["verified"]:
        click.secho(f"TAMPERED OR INVALID: {data['reason']}", fg="red")
        ctx_exit(EXIT_VALIDATION)
    if data["scheme"] == "ed25519-detached":
        click.secho(f"VERIFIED (detached record, {data['detached_fingerprint']})", fg="green")
        return
    click.secho(f"VERIFIED ({'this repo key' if data['signed_with_this_repos_key'] else 'embedded key'})", fg="green")
    for note in notes:
        click.echo(note)
